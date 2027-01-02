# Phase 5 实现计划 — ⑨转人工（交接包） + ⑩会话续接

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** 实现最后两个功能节点：⑨转人工（交接包组装）+ ⑩会话续接（三层状态分存）。同时把 `escalate`/`done` 占位替换成真实现。

**Architecture:** ⑨ escalate 节点——纯代码组装交接包（会话摘要 + 已确认事实 + 已完成步骤 + 卡点 + 情绪/风险标签），不调 LLM。⑩ 会话续接——状态快照落盘（当前进程内 JSON 文件 + Redis/MySQL 接口预留），续接时从快照恢复 state。`done` 节点——本轮收口话术。

**Tech Stack:** LangGraph 节点 + 现有 SurrenderState + 本地 JSON 快照（Redis/MySQL 接口预留，不强制连接）

**Spec:** 架构文档 §2-功能9 / §2-功能10 + §2-功能9 交接包清单

**Source files base:** `D:\面试\AI应用开发\SurrenderComplianceService\`

---

## Global Constraints

- ⑨ 转人工**条件写死在代码里**，模型无权决定（现有 graph/edges 已有 escalation_reason 守卫 → escalate 路由）
- ⑨ 交接包必须包含（§2-功能9）：
  1. 会话摘要
  2. 已确认事实（保单号、核验状态、退保类型）
  3. 已完成步骤 + 当前卡点（escalation_reason）
  4. 用户情绪标记（投诉倾向 / 焦虑 / 正常）
  5. 命中过的风险标签（代理退保特征 / 黑产嫌疑）
- ⑩ 会话续接：已确认的保单号、核验状态、退保类型**不丢**（静态事实）；现金价值等时间敏感数据**必须重算**
- ⑩ 三层状态分存：Redis（会话层 30min 滚动）+ Redis Hash（槽位层常驻）+ MySQL（任务层 7 天）——**本期先做本地 JSON 快照 + 接口预留**（无 Redis/MySQL 环境也能跑）
- 现有 341 测试零破坏，span 埋点：`escalate.handoff` / `session.snapshot`

---

## Review Focus

1. 交接包五个部分缺一不可（测试逐项断言）
2. escalation_reason 为空的 escalate 调用 → 交付包仍能组装（用默认值，不崩）
3. 快照恢复：恢复的 state 保留 policy_no / policy_verified / cancel_reason / insurance_type；**不恢复** cash value（时间敏感）
4. 快照不存在 / 损坏 → 返回 None 而不是抛异常
5. `done` 节点不抛异常、返回合理结束状态

---

### Task 1: ⑨ 转人工节点（交接包组装）

**Files:**
- Create: `graph/nodes/escalate.py`
- Modify: `graph/nodes/__init__.py`（导出真 escalate node）
- Test: `tests/test_escalate.py`

**Interfaces:**
- Produces: `async def escalate_node(state: SurrenderState) -> dict`
  - 返回 `{handoff_package: dict, messages: list}`
  - `handoff_package` 结构：
    ```python
    {
      "session_summary": str,          # 会话摘要（从 messages 摘要或简单拼接）
      "confirmed_facts": {             # 已确认事实
          "policy_no": str,
          "policy_verified": bool,
          "cancel_reason": str,
          "insurance_type": str,
      },
      "completed_steps": list[str],    # 已完成步骤（从 state 存在的字段推导）
      "block_point": str,              # 当前卡点 = escalation_reason
      "emotion_tag": str,              # 用户情绪标记：投诉倾向 / 焦虑 / 正常
      "risk_tags": list[str],          # 命中过的风险标签
    }
    ```
- 情绪标记规则（代码层）：intent 为投诉/黑产/代理退保 → "投诉倾向"；否则 "正常"
- 风险标签规则：intent 为代理退保 → ["代理退保特征"]；黑产 → ["黑产嫌疑"]

- [ ] **Step 1: WTF**——五部分都在（逐项断言）；空 escalation_reason 不崩；情绪/风险标签规则正确
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: escalate node — handoff package (5 parts) + emotion/risk tags`

---

### Task 2: ⑩ 会话续接（快照分存）

**Files:**
- Create: `graph/snapshot.py`（会话快照存取）
- Create: `graph/nodes/done.py`（done 节点真实现）
- Modify: `graph/nodes/__init__.py`
- Test: `tests/test_snapshot.py` + `tests/test_done.py`

**Interfaces:**
- Produces:
  - `class SnapshotStore` — `def __init__(self, path: Path | None = None)`（默认 `.superpowers/snapshots/` 或 `data/snapshots/`）
    - `def save(self, session_id: str, state: dict) -> None`——**只存静态事实**（白名单字段）
    - `def load(self, session_id: str) -> dict | None`——不存在/损坏 → None
    - `def clear(self, session_id: str) -> None`
  - 静态事实白名单：`session_id, user_id, policy_no, policy_verified, in_cooling_off, cancel_reason, insurance_type, intent, confidence, followup_count, escalation_reason, user_confirmed, confirm_text`（**不含 facts / notice_text 等时间敏感数据**——恢复后必须重算）
  - `async def done_node(state: SurrenderState) -> dict`——本轮收口：根据 state 是否有 link_url / needs_followup / escalation_reason 生成一句结束话术（固定模板）
- **Redis/MySQL 接口预留**：SnapshotStore 是内存/JSON 实现的协议——文档注释写清楚未来替换为 Redis Hash + MySQL 表的三层分存

- [ ] **Step 1: WTF**——save/load 往返正确；白名单外字段不存；坏文件返回 None；done 话术分支正确
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: session snapshot store (whitelist) + done node`

---

### Task 3: LangGraph 织入 + 端到端

**Files:**
- Modify: `graph/builder.py`（escalate/done 占位 → 真节点）
- Modify: `graph/state.py`（新增 `handoff_package: dict` 字段）
- Test: `tests/test_phase5_e2e.py`

**Interfaces:**
- 端到端：①→②→③→④→⑤→⑥→⑦→⑧→done（成功链路）；任一环节 escalation → escalate（交接包组装）→ END
- escalate 节点会设置 `handoff_package`

- [ ] **Step 1: WTF**——完整链路走到 done；escalation 链路走到 escalate 且 handoff_package 五部分齐全
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: Phase 5 wiring — escalate + done replaced placeholders + e2e`

---

### 完成定义

- pytest 全绿（341 旧 + 新增）
- `graph/builder.py` 中 placeholder_escalate / placeholder_done 不再被用（可保留定义用于 skeleton 测试）
- 端到端：success 链路 + escalation 链路各至少 1 个测试
- 交接包五部分：测试逐项断言
- 快照白名单：时间敏感字段不进快照（facts/notice_text 不存）