"""SurrenderState — LangGraph 全局状态（退保链路 10 节点共用的会话状态）

设计口径（plan 2026-12-31-phase2 Task 1 / 架构文档 §4.5）：

- 13 字段是**会话事实**，不是节点私有变量：跨轮续接（功能 10）时整包恢复
- ``user_id`` / ``policy_no`` 只能由会话层（API/调度层）注入，任何节点不得
  让模型生成这两个字段——归属校验（功能 2 权限原则）依赖这一点
- ``messages`` 用 ``operator.add`` 追加语义：同一轮里 intent 的追问话术、
  policy_check 的卡片列表、reason_collect 的采集话术互不覆盖
- ``escalation_reason`` 一旦置位，路由层一律转人工（fail-closed，功能 9
  转人工条件写死在代码里，模型无权决定）
- ``offer_options`` 和 ``needs_selection`` 是显式 UI 状态标志：
  - ``offer_options`` = 意图节点低置信度两次不达标 → 显示选项菜单
  - ``needs_selection`` = 保单核验多保单 → 显示卡片选择
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class SurrenderState(TypedDict, total=False):
    """退保链路全局状态。total=False：节点按增量更新返回子集。"""

    session_id: str
    user_id: str
    # 本轮用户输入；多轮里由会话层回填
    user_input: str
    # 意图 13 类：退保/投保/查询保单/查询理赔/查询产品/投诉/闲聊/
    # 黑产/代理退保/犹豫放弃/换产品/其他/转人工
    intent: str
    # 意图置信度 0~1；缺失/非法按 0 处理
    confidence: float
    # 意图节点报告的缺失槽位（如 policy_no）
    missing_slots: list[str]
    # 只能来自会话注入或卡片选择回填，不来自模型
    policy_no: str
    policy_verified: bool
    in_cooling_off: bool
    # 退保原因 5 类：太贵/不需要/换产品/服务不满/其他
    cancel_reason: str
    # 同轮追问计数：≤ 1（同一轮不连问两次）
    followup_count: int
    # 置位即转人工（fail-closed）；值同时是交接包里的卡点描述
    escalation_reason: str
    # 显式 UI 状态：低置信度二次 → 选项菜单
    offer_options: bool
    # 显式 UI 状态：多保单 → 卡片选择
    needs_selection: bool
    # 追加语义：{"role": "assistant", "content": ...} 及卡片消息
    messages: Annotated[list[Any], operator.add]

    # ── Phase 3: ④⑤⑥ 节点产出 ──
    # ④ fact_assembly → 事实组装结果
    facts: dict
    # 险种（policy_check 从保单数据取，默认"通用"；④⑤ 用于检索条件）
    insurance_type: str
    # ⑤ notice_generation → 话术文本 / 引用列表 / must-say 清单
    notice_text: str
    citations: list[str]
    must_say_items: list[str]
    # ⑥ compliance_gate → 合规判定 / 修复次数 / 违规详情
    compliance_pass: bool
    repair_count: int
    violations: list[str]

    # ── Phase 4: ⑦⑧ 节点产出 ──
    # ⑦ confirm → 用户确认结果 / 确认原话（同步写入）
    user_confirmed: bool
    confirm_text: str
    # ⑧ send_link → 退保链接 / 令牌 / 是否需人工跟进
    link_token: str
    link_url: str
    needs_followup: bool
    # ⑧ send_link → prepare 返回的确认单文本（供用户二次确认）
    confirmation_sheet: str

    # ── Phase 5: ⑨⑩ 节点产出 ──
    # ⑨ escalate → 交接包（session_summary / confirmed_facts / completed_steps /
    # block_point / emotion_tag / risk_tags），转人工时交人工坐席
    handoff_package: dict