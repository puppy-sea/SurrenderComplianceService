"""Task 7: Metering 计量层 — LLM Gateway 的计量层

记录每次 LLM 调用的成本和 token 用量（成功与失败都记）。Redis 客户端可用时
落 Redis：日累计成本（cost:daily:{YYYY-MM-DD}）、按 task_type 计数
（metering:{YYYY-MM-DD}）、原始记录明细（metering:records:{YYYY-MM-DD}，一行一条
JSON），全部 key TTL 35 天（月度对账够用）。Redis 不可用时退化为 print。
"""
from dataclasses import asdict, dataclass
import json
import logging
import time as _time

logger = logging.getLogger(__name__)

# ─── 单价表 ───

# 折算口径（写死在注释里，改价要连注释一起改）：
#   汇率按 1 美元 = 7.2 元人民币（折算基准，非实时汇率）。
#   gpt-4o 是 OpenAI 官方定价：输入 1.25 美元/百万 token、输出 2.50 美元/百万 token
#     → 输入 1.25 × 7.2 = 9.0 元/百万，输出 2.5 × 7.2 = 18.0 元/百万
#   gpt-4o-mini 按官方价折算的参考占位值〔待确认〕：0.15 / 0.60 美元/百万 × 7.2
#   claude-haiku-5-5 无公开对应定价，纯占位值〔待实测〕——上线前用真实账单校准。
MODEL_PRICES: dict[str, dict[str, float]] = {
    "gpt-4o": {
        # OpenAI 官方价折算：1.25 美元/百万输入 × 7.2 汇率 = 9.0 元/百万
        "input_yuan_per_mtok": 9.0,
        # 2.50 美元/百万输出 × 7.2 汇率 = 18.0 元/百万
        "output_yuan_per_mtok": 18.0,
    },
    "gpt-4o-mini": {
        # 占位值〔待确认〕：0.15 美元/百万输入 × 7.2 = 1.08 元/百万
        "input_yuan_per_mtok": 1.08,
        # 占位值〔待确认〕：0.60 美元/百万输出 × 7.2 = 4.32 元/百万
        "output_yuan_per_mtok": 4.32,
    },
    "claude-haiku-5-5": {
        # 占位值〔待实测〕
        "input_yuan_per_mtok": 3.5,
        # 占位值〔待实测〕
        "output_yuan_per_mtok": 17.5,
    },
}

# 所有计量 key 的 TTL：35 天（月度对账够用）
METERING_TTL_SECONDS = 35 * 24 * 3600


@dataclass
class LLMCallRecord:
    """单次 LLM 调用的完整计量记录。

    所有成本和用量使用整数存储，避免浮点精度问题（cost 用"分"）。
    status 标记本次调用的结局："success"（默认）/"retryable"/"fatal"/
    "unavailable"/"malformed"/"failed"——主备切换中失败的候选也计量，
    此时 tokens 和 cost 为 0（没花 token，只留下失败痕迹）。
    """
    trace_id: str          # 链路追踪 ID
    task_type: str         # intent / notice_generation / compliance_judge / ...
    model_name: str        # gpt-4o / claude-haiku-5-5 / ...
    provider: str          # openai / anthropic / vllm_local
    prompt_tokens: int     # 输入 token 数
    completion_tokens: int # 输出 token 数
    cost_fen: int          # 成本（分），避免浮点精度问题
    timestamp: float       # time.time()
    retry_count: int = 0
    latency_ms: float = 0.0
    finish_reason: str = ""
    status: str = "success"


def today_str() -> str:
    """本地日期 YYYY-MM-DD（Redis 日 key 的一部分）。"""
    return _time.strftime("%Y-%m-%d")


def cost_daily_key(day: str | None = None) -> str:
    """日累计成本的 Redis key：cost:daily:{YYYY-MM-DD}。

    写入方是 MeteringStore（INCRBYFLOAT，单位元），读取方是 BudgetGuard（GET）——
    key 口径在这里单点维护，两边不会对不上。
    """
    return f"cost:daily:{day or today_str()}"


def compute_cost_fen(model_name: str, prompt_tokens: int,
                     completion_tokens: int) -> int:
    """按 MODEL_PRICES 单价表计算成本，返回整数分。

    cost_fen = round(prompt_tokens × input_yuan_per_mtok / 1e6 × 100)
             + round(completion_tokens × output_yuan_per_mtok / 1e6 × 100)

    单价表缺失的模型 → 0 分 + warning：宁可少计，不可错计。
    """
    prices = MODEL_PRICES.get(model_name)
    if prices is None:
        logger.warning(
            "Metering: model %r not in MODEL_PRICES, cost_fen recorded as 0",
            model_name,
        )
        return 0
    input_fen = round(prompt_tokens * prices["input_yuan_per_mtok"] / 1e6 * 100)
    output_fen = round(completion_tokens * prices["output_yuan_per_mtok"] / 1e6 * 100)
    return int(input_fen) + int(output_fen)


class MeteringStore:
    """计量存储：Redis 可用时落 Redis，否则（或 Redis 写失败时）print 到 stdout。

    - 日累计成本（元）：INCRBYFLOAT cost:daily:{YYYY-MM-DD} {cost_fen/100}
    - 按 task_type 计数：HINCRBY metering:{YYYY-MM-DD} {task_type} 1
    - 原始记录明细：RPUSH metering:records:{YYYY-MM-DD}（LLMCallRecord 字段的 JSON）

    计量是旁路，不能挡用户回复：Redis 写失败 → warning 日志 + print 兜底，
    不抛异常不阻塞（计量可以丢，业务不能停）。
    """

    def __init__(self, redis=None):
        """Args:
            redis: 已建好的 Redis 客户端（依赖注入，duck-typed——只要提供
                incrbyfloat / hincrby / rpush / expire）；None → 纯 print 模式。
        """
        self.redis = redis

    def record(self, call: LLMCallRecord) -> None:
        """记录一次 LLM 调用（成功或失败）。

        cost_fen 在这里按 MODEL_PRICES 单价表重算并覆盖 call.cost_fen：
        调用方（gateway）不负责算钱、传 0 即可，成本口径单点收敛在 metering，
        避免两处算法不一致。
        """
        call.cost_fen = compute_cost_fen(
            call.model_name, call.prompt_tokens, call.completion_tokens
        )
        if self.redis is not None:
            try:
                self._write_to_redis(call)
                return
            except Exception as exc:
                logger.warning(
                    "Metering: redis write failed, falling back to print "
                    "(trace=%s): %r",
                    call.trace_id, exc,
                )
        self._print(call)

    # ─── Redis 落盘 ───

    def _write_to_redis(self, call: LLMCallRecord) -> None:
        """三个 key 的写入 + TTL。抛出的任何异常由 record() 兜底。"""
        day = today_str()
        cost_key = cost_daily_key(day)
        counts_key = f"metering:{day}"
        records_key = f"metering:records:{day}"

        # 日累计成本（元）——BudgetGuard 读这个 key 做预算判断
        self.redis.incrbyfloat(cost_key, call.cost_fen / 100)
        # 按 task_type 计数
        self.redis.hincrby(counts_key, call.task_type, 1)
        # 原始记录明细：一行一条 JSON，月度对账用
        self.redis.rpush(records_key, json.dumps(asdict(call)))

        for key in (cost_key, counts_key, records_key):
            self.redis.expire(key, METERING_TTL_SECONDS)

    def _print(self, call: LLMCallRecord) -> None:
        """print 兜底（redis 为 None 或 Redis 写失败时）。"""
        print(
            f"[METERING] trace={call.trace_id} task={call.task_type} "
            f"model={call.model_name} provider={call.provider} "
            f"prompt_tokens={call.prompt_tokens} completion_tokens={call.completion_tokens} "
            f"cost_fen={call.cost_fen} latency_ms={call.latency_ms:.1f} "
            f"retry={call.retry_count} finish={call.finish_reason} "
            f"status={call.status}"
        )
