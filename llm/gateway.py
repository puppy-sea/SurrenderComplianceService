"""LLM Gateway 主入口 — 四层串联：路由 → 脱敏 → adapter → 主备切换

业务代码只依赖这一个入口：``await gateway.generate(prompt, task_type="intent")``。
provider 侧的故障（ProviderError 及超时）不会向外抛异常：要么切到下一个候选，
要么返回兜底响应；非 ProviderError 的异常属于程序 bug，照常抛出。
"""

import logging
import time
import uuid

from llm.budget import BudgetExceededError, BudgetGuard
from llm.config import SENSITIVITY_MAP
from llm.masker import PromptMasker
from llm.metering import LLMCallRecord, MeteringStore
from llm.models import ChatResult, ProviderType, RouteTarget, SensitivityLevel
from llm.provider import (
    LLMProvider,
    MalformedResponseError,
    ProviderError,
    ProviderFatalError,
    ProviderRetryableError,
    ProviderUnavailableError,
)
from llm.router import RuleRouter
from middleware.collector import JsonlCollector
from middleware.span import Span, current_span, finish_trace, start_trace

logger = logging.getLogger(__name__)

# 健康检查结果的缓存时长（秒）。到期后才会真正再调一次 provider.health_check()
HEALTH_CHECK_TTL_SECONDS = 5.0

FALLBACK_RESPONSE: dict[str, str] = {
    "intent": "您好，请问有什么可以帮您？",
    "notice_generation": "关于您的退保事宜，客服人员将在工作时间内联系您，为您详细说明。",
    "compliance_judge": "",  # 裁判挂了 → fail-closed，上层按"不合规"处理
    "slot_fill": "请提供更多信息，以便我们为您处理。",
    "summary": "",
}


def _failure_status(exc: BaseException) -> str:
    """provider 侧异常 → 计量记录的 status。

    ProviderRetryableError → "retryable"；ProviderFatalError → "fatal"；
    MalformedResponseError → "malformed"；
    ProviderUnavailableError / TimeoutError → "unavailable"；
    其余（理论到不了这里）→ "failed"。
    """
    if isinstance(exc, ProviderRetryableError):
        return "retryable"
    if isinstance(exc, ProviderFatalError):
        return "fatal"
    if isinstance(exc, MalformedResponseError):
        return "malformed"
    if isinstance(exc, (ProviderUnavailableError, TimeoutError)):
        return "unavailable"
    return "failed"


class LLMGateway:
    """LLM Gateway 主入口：系统中所有 LLM 调用的唯一入口。"""

    def __init__(self, router: RuleRouter, masker: PromptMasker,
                 providers: dict[str, LLMProvider], metering_store: MeteringStore,
                 collector: JsonlCollector | None = None,
                 budget_guard: BudgetGuard | None = None):
        self.router = router
        self.masker = masker
        self.providers = providers
        self.metering_store = metering_store
        # span 观测：None 时不落盘（观测是旁路，不改变 generate 的行为）
        self.collector = collector
        # 成本护栏：None 时不检查（护栏是旁路，默认关闭不改变现有行为）
        self.budget_guard = budget_guard
        # {provider_name: (is_healthy, 写入时的 time.time())}
        self._health_cache: dict[str, tuple[bool, float]] = {}

    async def generate(self, prompt: str, task_type: str,
                       deadline: float | None = None,
                       trace_id: str | None = None) -> ChatResult:
        """按 task_type 路由并调用 LLM，返回统一的 ChatResult。

        1. 空 prompt → 抛 ValueError（不把空 prompt 发给 LLM）
        2. 成本护栏（budget_guard 非 None 时）：日累计超预算 → 不调 LLM 直接返回兜底；
           护栏自身故障（Redis 挂了等）fail-open 放行
        3. router.resolve(task_type) → 按 priority ASC 的候选列表；为空则直接走兜底
        4. 逐个候选：预算式 deadline 检查 → 健康检查（5s TTL 缓存）→ 脱敏 → provider.generate()
           - 健康检查失败/抛异常 → 跳过该候选（记一条 status="unavailable" 的计量）
           - ProviderFatalError（401/403）→ 标记 unhealthy，不切备，直接返回兜底
           - 其他 ProviderError（429/5xx/超时/畸形响应）→ 标记 unhealthy，切下一个候选
           - 非 ProviderError 的异常 → 程序 bug，照常抛出
           - 每个失败候选都记一条计量（tokens=0/cost=0，status 按异常类型映射）
           - 成功 → 记 metering → 返回
        5. 候选全部不可用 / deadline 已过期 → 返回 provider="fallback" 的兜底结果，不抛异常

        Args:
            deadline: 绝对时间戳（time.time() 口径）；None 表示不限预算。
                      每个候选调用前检查，过期则不再尝试后续候选，直接返回兜底。
            trace_id: 调用链追踪 ID；None 时自动生成 uuid4().hex。
        """
        if trace_id is None:
            trace_id = uuid.uuid4().hex

        # span 接入（观测库第一个使用者）：有外层 span（功能节点自建的 turn 根）
        # 就挂上去当子节点；没有才自建根（单独调用场景，测试兼容）。
        # 两层 span：turn（根）→ gateway.generate。
        parent = current_span()
        own_root = parent is None
        root = start_trace(trace_id) if own_root else parent
        try:
            with root.child("gateway.generate") as gw_span:
                return await self._generate_inner(prompt, task_type, deadline,
                                                  trace_id, gw_span)
        finally:
            if own_root:
                finish_trace(
                    root,
                    out_path=self.collector.path if self.collector is not None else None,
                )
            # 挂在外部根上时：根属于节点（节点负责 finish_trace），这里只停 gw_span

    async def _generate_inner(self, prompt: str, task_type: str,
                              deadline: float | None, trace_id: str,
                              gw_span: Span) -> ChatResult:
        """generate 的主体逻辑，被 turn → gateway.generate 两层 span 包住。"""
        if not prompt or not prompt.strip():
            raise ValueError("prompt must not be empty")

        start = time.perf_counter()

        # 成本护栏（入口检查）：超预算就不调 LLM，直接返回兜底。
        # 护栏自身故障 fail-open——只能挡住"真超预算"，不能挡住业务。
        if self.budget_guard is not None:
            try:
                self.budget_guard.check()
            except BudgetExceededError as exc:
                logger.warning(
                    "LLM Gateway: daily budget exceeded (task=%r), "
                    "returning fallback: %s",
                    task_type, exc,
                )
                return self._fallback_result(task_type, start, gw_span)
            except Exception as exc:
                logger.warning(
                    "LLM Gateway: budget check failed, continuing (fail-open): %r",
                    exc,
                )

        targets = self.router.resolve(task_type)

        # attempt 是 0 起的候选序号，也即"本次成功前已失败的候选数"→ retry_count
        for attempt, target in enumerate(targets):
            # 预算式 deadline：过期后不再尝试任何候选（也不做 health_check）
            if deadline is not None and time.time() >= deadline:
                logger.warning(
                    "LLM Gateway: deadline exceeded before calling provider %r "
                    "(task=%r), returning fallback",
                    target.provider_name, task_type,
                )
                break

            # 脱敏放在 try 之外：masker 出错不该被算成 provider 故障
            safe_prompt = self._mask_prompt(prompt, task_type, target)

            # 健康检查抛异常时保持原行为：标记 unhealthy 并切下一个候选
            try:
                healthy = await self._is_healthy(target.provider_name)
            except Exception as exc:
                self._mark_unhealthy(target.provider_name)
                logger.warning(
                    "LLM Gateway: health_check for provider %r (task=%r) raised, "
                    "trying next route target: %r",
                    target.provider_name, task_type, exc,
                )
                self._record_failure(target, task_type, trace_id,
                                     status="unavailable", retry_count=attempt)
                continue
            if not healthy:
                self._record_failure(target, task_type, trace_id,
                                     status="unavailable", retry_count=attempt)
                continue

            attempt_started = time.perf_counter()
            try:
                result = await self.providers[target.provider_name].generate(
                    safe_prompt, target.model_name
                )
            except ProviderFatalError as exc:
                # 401/403：认证/权限类错误，切备也无意义 → 标记 unhealthy，不切备
                self._mark_unhealthy(target.provider_name)
                logger.error(
                    "LLM Gateway: provider %r (model=%r, task=%r) fatal error, "
                    "not failing over: %r",
                    target.provider_name, target.model_name, task_type, exc,
                )
                self._record_failure(
                    target, task_type, trace_id, exc, retry_count=attempt,
                    latency_ms=(time.perf_counter() - attempt_started) * 1000,
                )
                break
            except (ProviderError, TimeoutError) as exc:
                # 消极发现：可重试/不可用/畸形响应 → 立刻标记 unhealthy，5s 内不再试探
                self._mark_unhealthy(target.provider_name)
                logger.warning(
                    "LLM Gateway: provider %r (model=%r, task=%r) failed, "
                    "trying next route target: %r",
                    target.provider_name, target.model_name, task_type, exc,
                )
                self._record_failure(
                    target, task_type, trace_id, exc, retry_count=attempt,
                    latency_ms=(time.perf_counter() - attempt_started) * 1000,
                )
                continue

            self._record(result, task_type, trace_id, retry_count=attempt)
            gw_span.attr(task_type=task_type, provider=result.provider,
                         model=result.model, latency_ms=result.latency_ms)
            return result

        logger.warning(
            "LLM Gateway: no route target available for task=%r (%d candidate(s)), "
            "returning fallback response",
            task_type, len(targets),
        )
        return self._fallback_result(task_type, start, gw_span)

    def _fallback_result(self, task_type: str, start: float,
                         gw_span: Span) -> ChatResult:
        """构造兜底 ChatResult（provider="fallback"），并给 span 挂上 attrs。"""
        fallback = ChatResult(
            text=FALLBACK_RESPONSE.get(task_type, ""),
            model="",
            provider="fallback",
            finish_reason="fallback",
            latency_ms=(time.perf_counter() - start) * 1000,
        )
        gw_span.attr(task_type=task_type, provider=fallback.provider,
                     model=fallback.model, latency_ms=fallback.latency_ms)
        return fallback

    # ─── 健康检查缓存（带消极发现） ───

    async def _is_healthy(self, provider_name: str) -> bool:
        """健康检查，结果缓存 HEALTH_CHECK_TTL_SECONDS 秒。

        缓存是进程内的普通 dict，没有"单飞"：缓存未命中时，同一 provider 的并发请求
        可能各做一次 health_check()，之后 TTL 内共用这一份结果。
        """
        cached = self._health_cache.get(provider_name)
        if cached is not None and (time.time() - cached[1]) < HEALTH_CHECK_TTL_SECONDS:
            return cached[0]

        healthy = bool(await self.providers[provider_name].health_check())
        if not healthy:
            logger.warning("LLM Gateway: health check failed for provider %r", provider_name)
        self._health_cache[provider_name] = (healthy, time.time())
        return healthy

    def _mark_unhealthy(self, provider_name: str) -> None:
        """消极发现：generate() 失败时立刻标记 unhealthy（不用等 TTL 过期）。"""
        self._health_cache[provider_name] = (False, time.time())

    # ─── 脱敏 / 计量 ───

    def _mask_prompt(self, prompt: str, task_type: str, target: RouteTarget) -> str:
        """脱敏层：本地 provider 数据不出域，保持原文；云端按 task_type 的敏感级别脱敏。"""
        if target.provider_type == ProviderType.LOCAL:
            return prompt
        sensitivity = SENSITIVITY_MAP.get(task_type, SensitivityLevel.NONE)
        return self.masker.apply(prompt, sensitivity)

    def _record(self, result: ChatResult, task_type: str, trace_id: str,
                retry_count: int = 0) -> None:
        """计量层：记录一次成功调用的 token 用量和耗时。

        cost_fen 传 0——真实成本由 MeteringStore.record() 按 MODEL_PRICES
        单价表重算覆盖（成本口径单点收敛在 metering，不在 gateway）。
        retry_count 是本次成功之前失败的候选数（主备切换的中间失败）。
        """
        usage = result.usage or {}
        self.metering_store.record(
            LLMCallRecord(
                trace_id=trace_id,
                task_type=task_type,
                model_name=result.model,
                provider=result.provider,
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
                cost_fen=0,  # 由 MeteringStore.record() 按单价表重算
                timestamp=time.time(),
                retry_count=retry_count,
                latency_ms=result.latency_ms,
                finish_reason=result.finish_reason,
            )
        )

    def _record_failure(self, target: RouteTarget, task_type: str, trace_id: str,
                        exc: BaseException | None = None,
                        status: str | None = None,
                        retry_count: int = 0,
                        latency_ms: float = 0.0) -> None:
        """计量层：记录一个失败候选（主备切换的中间失败也要计量）。

        失败没花 token：prompt_tokens / completion_tokens / cost_fen 都是 0。
        status 二选一传入：health_check 失败显式传 "unavailable"；
        provider.generate 的异常传 exc（由 _failure_status 映射）。
        latency_ms 只在有真实 LLM 调用尝试时测（health_check 失败记 0）。
        """
        if status is None:
            assert exc is not None, "exc 与 status 至少给一个"
            status = _failure_status(exc)
        self.metering_store.record(
            LLMCallRecord(
                trace_id=trace_id,
                task_type=task_type,
                model_name=target.model_name,
                provider=target.provider_name,
                prompt_tokens=0,
                completion_tokens=0,
                cost_fen=0,  # 失败没花钱；record() 按单价表重算后同样是 0
                timestamp=time.time(),
                retry_count=retry_count,
                latency_ms=latency_ms,
                finish_reason="",
                status=status,
            )
        )
