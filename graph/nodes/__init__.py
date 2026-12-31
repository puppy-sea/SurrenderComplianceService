"""图节点注册表 — Task 1 骨架阶段全部是占位函数

后续任务逐个替换为真实现（替换时删除对应占位并从这里 re-export）：
- Task 2: intent → graph/nodes/intent.py 的 intent_node
- Task 3: policy_check → graph/nodes/policy_check.py 的 policy_check_node
- Task 4: reason_collect → graph/nodes/reason_collect.py 的 reason_collect_node

escalate / done 的真实现属于 Phase 3（话术生成 / 交接包组装），本阶段保持占位。
占位函数签名与真实现一致（async，收 SurrenderState 返回增量 dict），
保证 builder 接线在替换前后不变。
"""
from __future__ import annotations

from graph.state import SurrenderState


async def placeholder_intent(state: SurrenderState) -> dict:
    """占位：不分类、不打 LLM。Task 2 换成 intent_node。"""
    return {}


async def placeholder_policy_check(state: SurrenderState) -> dict:
    """占位：不校验归属/状态。Task 3 换成 policy_check_node。"""
    return {}


async def placeholder_reason_collect(state: SurrenderState) -> dict:
    """占位：不采集原因。Task 4 换成 reason_collect_node。"""
    return {}


async def placeholder_escalate(state: SurrenderState) -> dict:
    """占位：不组装交接包。Phase 3 实现。"""
    return {}


async def placeholder_done(state: SurrenderState) -> dict:
    """占位：本轮收口。Phase 3 实现完成话术。"""
    return {}
