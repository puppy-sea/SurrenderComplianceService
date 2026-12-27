"""Task 7: Metering 计量层 — LLM Gateway 的计量层

记录每次 LLM 调用的成本和 token 用量。当前版本 print 到 stdout，不落 Redis。
"""
from dataclasses import dataclass
import time as _time


@dataclass
class LLMCallRecord:
    """单次 LLM 调用的完整计量记录。

    所有成本和用量使用整数存储，避免浮点精度问题（cost 用"分"）。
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


class MeteringStore:
    """计量存储。当前版本仅将记录 print 到 stdout，不落 Redis。"""

    def record(self, call: LLMCallRecord) -> None:
        """记录一次 LLM 调用。

        Args:
            call: 一次 LLM 调用的完整计量记录。
        """
        # 当前版本 print 到 stdout，后续可接入 Redis / 数据库
        print(
            f"[METERING] trace={call.trace_id} task={call.task_type} "
            f"model={call.model_name} provider={call.provider} "
            f"prompt_tokens={call.prompt_tokens} completion_tokens={call.completion_tokens} "
            f"cost_fen={call.cost_fen} latency_ms={call.latency_ms:.1f} "
            f"retry={call.retry_count} finish={call.finish_reason}"
        )