# Phase 4 实现计划 — ⑦意愿确认 + ⑧发退保链接

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** 实现退保完结链路：⑦意愿确认（一次确认，原话留存）+ ⑧发退保链接（两段式+幂等+24h TTL+失败登记）

**Architecture:** 两个节点都是纯代码或轻 LLM。⑦确认话术调 Gateway 生成确认提示消息，确认结果同步写入 state。⑧链接生成是 mock 层（两段式 prepare→commit，幂等键 policy_id+业务流水号），3 次全败登记工单。

**Tech Stack:** LangGraph 节点 + Gateway（确认话术生成，task_type 已有）+ mock 链接生成

**Spec:** 架构文档 §2-功能7/8

**Source files base:** `D:\面试\AI应用开发\SurrenderComplianceService\`

---

## Global Constraints

- ⑦一次确认 ≠ 二次施压——确认问法不含诱导性追问（§2-功能7）
- ⑦用户确认原话**同步写入 state**（先写再返回确认成功，第三十五条可回溯）
- ⑧两段式 prepare→commit，幂等键 = policy_id + 业务流水号（§2-功能8）
- ⑧链接 24h TTL，3 次全败 → 登记工单 + 按 SLA 回呼
- ⑧**不代用户提交**——代码层不做 submit 动作（第三十二条）
- 现有 301 测试零破坏，Span 埋点挂 `user.confirm` / `action.send_link`

---

## Review Focus

1. 确认话术是否不含"真的要退吗""建议再想想"等诱导追问——检查 prompt 或固定话术
2. 确认原话留存是否**同步写入**（不是异步 fire-and-forget）
3. 幂等键防重复：同一 policy_no 的同一申请不能生成多张链接
4. 链接生成失败 3 次 → 不重试，登记工单（不写死"SLA 时间"——标注"待与客服确认"）
5. commit 端：真正发送前必须用户做过 confirm


### Task 1: ⑦ 意愿确认节点

**Files:**
- Create: `graph/nodes/confirm.py`
- Test: `tests/test_confirm.py`

**Interfaces:**
- Produces: `async def confirm_node(state) -> dict`
- 行为规格：
  - state 走到 confirm 时，⑥ 合规闸门已通过，notice 已展示
  - 生成确认提示消息（Gateway `notice_generation` 或固定话术？固定话术即可——"以上是退保的全部后果，您确认要办理退保吗？"——不包含诱导追问）
  - 用户回复 → 解析确认/取消
  - 确认 → `user_confirmed=True` + 用户原话存入 `confirm_text` 字段 + span 埋点
  - 取消/犹豫 → `user_confirmed=False` + 记录

- [ ] **Step 1: WTF**——确认产生 user_confirmed=True+confirm_text；取消产生 user_confirmed=False；确认话术不含诱导追问
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: confirm node — one-time confirmation with synchronous recording`

### Task 2: ⑧ 发退保链接节点（mock + 两段式 + 幂等）

**Files:**
- Create: `tools/link_generator.py`（mock 链接生成服务）
- Create: `graph/nodes/send_link.py`
- Test: `tests/test_send_link.py`

**Interfaces:**
- Produces:
  - `class LinkGenerator` — `async def prepare(policy_no, serial_no) -> str`（返回确认单文本），`async def commit(policy_no, serial_no) -> dict`（{link, token, expires_at}），幂等键 `{policy_no}_{serial_no}`
  - `async def send_link_node(state) -> dict` — prepare → 用户确认 → commit；commit 失败重试最多 3 次（仅连接错/429）；全败登记工单（state 标记 `needs_followup=True`）
- span: `action.send_link` + `action.send_link.prepare` / `action.send_link.commit`

- [ ] **Step 1: WTF**——两段式 prepare→confirm→commit；幂等键防重复；3 次全败登记；链接格式含 token+TTL
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: surrender link node — two-phase + idempotent + mock link generator`

### Task 3: LangGraph 织入 + 端到端

**Files:**
- Modify: `graph/builder.py`（织入 confirm + send_link 节点 + done 替代为真结束）
- Modify: `graph/state.py`（如有新增字段：`user_confirmed, confirm_text, link_token, link_url, needs_followup`）
- Test: `tests/test_phase4_e2e.py`

**Interfaces:**
- 端到端：①→②→③→④→⑤→⑥→**⑦确认→⑧发链接**→done
- escalate 从 ⑦⑧ 不可达（确认/链接阶段不触发转人工——除非链接生成 3 次全败→登记工单→done）

- [ ] **Step 1: WTF**——完整链路走通；链接幂等；确认原话留存；全败登记
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: PASS** → **Step 5: Commit** `feat: Phase 4 wiring — confirm + send_link integrated into LangGraph`

---

### 完成定义

- pytest 全绿（301 旧 + 新增）
- 退保主链路 ①→②→③→④→⑤→⑥→⑦→⑧→done 端到端走通
- 链接幂等：同一 policy_no+serial_no 生成同一链接
- 确认原话同步留存；确认话术不含诱导追问
- Span 树新增：`user.confirm` / `action.send_link`