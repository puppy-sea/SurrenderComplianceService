"""成本护栏（BudgetGuard）—— 日累计 LLM 花费超限时不再调用 LLM，直接走兜底。

数据源是 MeteringStore 维护的 Redis 日累计成本 key：cost:daily:{YYYY-MM-DD}
（元，浮点累加，见 llm/metering.py 的 cost_daily_key——写读两边共用一份口径）。

设计原则 fail-open：护栏自身故障（Redis 不可用、读到脏数据等）绝不阻塞业务，
只记 warning 放行。宁可护栏白装，不能挡用户回复。
"""
import logging

from llm.metering import cost_daily_key

logger = logging.getLogger(__name__)

# 触发 warning 的阈值比例（达到即预警，不阻塞）
WARN_THRESHOLD = 0.8


class BudgetExceededError(Exception):
    """当日 LLM 累计成本达到预算上限。由 Gateway 捕获后返回兜底响应。"""


class BudgetGuard:
    """日预算护栏：Gateway.generate() 入口处调用 check()。

    - 累计成本 >= daily_limit_yuan → raise BudgetExceededError
      （Gateway 捕获后不调 LLM，直接返回 FALLBACK_RESPONSE）
    - 累计成本 >= 80% 上限 → warning 日志，不阻塞
    - Redis 不可用 / 未注入 redis 客户端 → warning + 放行（fail-open）
    """

    def __init__(self, redis, daily_limit_yuan: float = 500):
        """Args:
            redis: 已建好的 Redis 客户端（依赖注入，duck-typed，提供 get 即可）；
                None → fail-open。
            daily_limit_yuan: 日预算上限（元）。
        """
        self.redis = redis
        self.daily_limit_yuan = float(daily_limit_yuan)

    def check(self) -> None:
        """检查当日累计成本；超限 raise BudgetExceededError，其余情况一律放行。

        Redis 读失败、key 不存在（今天还没花钱）、读到非数值（脏数据）都是
        "护栏自身故障"，warning + 放行，不抛异常。
        """
        if self.redis is None:
            logger.warning("BudgetGuard: no redis client configured, fail-open")
            return
        try:
            raw = self.redis.get(cost_daily_key())
            # redis-py 不开 decode_responses 时返回 bytes——float() 对 bytes/str 都可用
            spent_yuan = 0.0 if raw is None else float(raw)
        except Exception as exc:
            logger.warning(
                "BudgetGuard: cannot read daily cost, fail-open: %r", exc
            )
            return

        if spent_yuan >= self.daily_limit_yuan:
            raise BudgetExceededError(
                f"daily LLM cost {spent_yuan:.2f} yuan has reached the limit "
                f"{self.daily_limit_yuan:.2f} yuan"
            )
        if spent_yuan >= self.daily_limit_yuan * WARN_THRESHOLD:
            logger.warning(
                "BudgetGuard: daily cost %.2f yuan has reached %.0f%% of limit "
                "%.2f yuan",
                spent_yuan, WARN_THRESHOLD * 100, self.daily_limit_yuan,
            )
