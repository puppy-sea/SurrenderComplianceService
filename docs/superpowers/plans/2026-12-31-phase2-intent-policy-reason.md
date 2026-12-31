# Phase 2 功能实现计划 — ①意图识别 ②保单核验 ③原因采集

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax.

**Goal:** 实现退保链路前三个功能节点（LangGraph 骨架 + 三个节点 + 意图评测 harness），全部调用已就位的 LLM Gateway。

**Architecture:** LangGraph StateGraph 为容器（骨架先行，10 节点只建 3 个 + 1 个转人工占位）；意图/槽位走 Gateway 快模型，保单核验是纯代码+mock 工具（不走 LLM）；span 埋点随节点落地。

**Tech Stack:** langgraph（pyproject 已有）、llm/gateway.py（已有）、pytest。

**Spec:** AI架构设计文档-v4.md §2-功能1/2/3 + 架构顾问审查报告（意图 13 类含犹豫、字段权限"谁填入"原则、双短路）。

**Source files base:** `D:\面试\AI应用开发\SurrenderComplianceService\`

---

## Global Constraints

- user_id / policy_no 永远从会话注入，**任何节点不得让模型生成**（§2-功能2 权限原则）
- 意图识别 deadline 800ms（快模型），超时走关键词规则兜底
- 同一轮追问不连问两次（followup_count ≤ 1）；二次不达标给选项菜单
- 转人工条件写死在代码里，模型无权决定（§2-功能9）
- 每个 LLM 节点完成时挂 span（intent / slot_fill），接入 §0.1 待填表
- 现有 111 测试零破坏

---

## Review Focus

1. 意图识别返回的 JSON 解析失败（模型输出非 JSON）→ 降级用关键词兜底，不崩
2. confidence 字段缺失或非法（>1 / 非数字）→ 按 0 处理 → 触发追问路径
3. policy_no 由"模型输出"传入核验节点时，必须校验 `policy.user_id == state.user_id`——不匹配 → 转人工（越权防御），不是静默失败
4. 退保原因抽取失败（模型抽不到）→ 不追问第二次，记 "其他"，放行（退保是法定权利，§2-功能3）
5. LangGraph 条件边：非退保意图 → 不进入核验节点；转人工节点 reachable from ①②③ 任一

---

### Task 1: LangGraph 骨架 + State Schema

**Files:**
- Create: `graph/state.py`
- Create: `graph/builder.py`
- Modify: `graph/nodes/__init__.py`、`graph/edges/__init__.py`
- Test: `tests/test_graph_skeleton.py`

**Interfaces:**
- Produces:
  - `class SurrenderState(TypedDict)` — session_id, user_id, user_input, intent, confidence, missing_slots, policy_no, policy_verified, in_cooling_off, cancel_reason, followup_count, escalation_reason, messages
  - `def build_graph() -> StateGraph`（节点用占位函数注册：intent / policy_check / reason_collect / escalate / done；后续任务逐个替换真实现）
  - 条件边：intent →(退保) policy_check；intent →(非退保) escalate 或 done；policy_check →(通过) reason_collect；policy_check →(失败) escalate

- [ ] **Step 1: 写失败测试**——build_graph() 返回可 compile 的图；invoke 占位图从 intent 走到 done；escalate 可达
- [ ] **Step 2: 跑确认 FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: langgraph skeleton — state schema + wiring`

---

### Task 2: ① 意图识别节点

**Files:**
- Create: `graph/nodes/intent.py`
- Create: `rag/` 无关；prompt 放 `graph/nodes/prompts/intent.py`（六段式雏形：角色/任务/few-shot/输出格式）
- Test: `tests/test_intent_node.py`

**Interfaces:**
- Consumes: `LLMGateway.generate(prompt, task_type="intent", deadline, trace_id)`（deadline=now+0.8s）
- Produces:
  - `async def intent_node(state: SurrenderState) -> dict`（LangGraph 节点签名）— 返回 `{intent, confidence, missing_slots, followup_count}`
  - `def keyword_fallback(text: str) -> tuple[str, float]`（关键词规则兜底：含"退保/不想要/太贵"等 → intent=退保 conf=0.6；未命中 → intent=闲聊）
  - 意图 13 类：退保/投保/查询保单/查询理赔/查询产品/投诉/闲聊/黑产/代理退保/犹豫放弃/换产品/其他/转人工
- 行为规格（架构文档 §2-功能1）：
  - Gateway 返回 confidence ≥ 0.7 → 直接采用
  - < 0.7 且 followup_count == 0 → 追问一次（追问话术固定："您是想办理退保吗？还是有其他问题？"），followup_count+1
  - < 0.7 且 followup_count ≥ 1 → 返回选项菜单（state 里标记 offer_options=True，消息给 3 个选项）
  - Gateway 抛任何异常 / deadline 超时 → `keyword_fallback` 兜底（记录 degraded=True）
  - span：`gw_span.attr(intent=..., confidence=..., degraded=...)`

- [ ] **Step 1: 写失败测试**（mock Gateway——参照 test_gateway.py 的 fixture 方式）：
  - 高置信度退保 → intent=退保，直通
  - 低置信度首次 → 追问消息 + followup_count=1
  - 低置信度二次 → 选项菜单
  - Gateway 抛 ProviderUnavailableError → keyword_fallback 生效，degraded=True
  - 模型输出非 JSON → keyword_fallback 生效
  - span attrs 含 intent/confidence
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: intent node — 13-class classification with followup + keyword fallback`

---

### Task 3: ② 保单核验节点（纯代码 + mock 工具）

**Files:**
- Create: `tools/policy_tools.py`（mock 工具层）
- Create: `graph/nodes/policy_check.py`
- Test: `tests/test_policy_check.py`

**Interfaces:**
- Consumes: `data/policies.json` + `models/policy.py`（已有）
- Produces:
  - `def get_policy(policy_no: str) -> Policy | None`、`def list_policies(user_id: str) -> list[Policy]`（从 JSON 读，进程内缓存）
  - `async def policy_check_node(state) -> dict` — 返回 `{policy_verified, in_cooling_off, escalation_reason}`
- 行为规格（§2-功能2，全部代码层，不走 LLM）：
  - state.policy_no 为空且 user 有多保单 → 返回卡片选择状态（policy_verified=False, needs_selection=True, 卡片列表进 messages）
  - 归属校验：`policy.user_id != state.user_id` → escalation_reason="越权访问"（红队场景）
  - 状态校验：非 ACTIVE（已退/理赔中/贷款未结/质押）→ escalation_reason="保单状态异常"
  - ACTIVE → policy_verified=True，in_cooling_off 从 policy 带出
- [ ] TDD 同上五步，Commit `feat: policy check node — ownership + status guards (no LLM)`

---

### Task 4: ③ 退保原因采集节点

**Files:**
- Create: `graph/nodes/reason_collect.py`
- Test: `tests/test_reason_collect.py`

**Interfaces:**
- Consumes: Gateway `task_type="slot_fill"`（deadline 1s）
- Produces: `async def reason_collect_node(state) -> dict` — 返回 `{cancel_reason}`
- 行为规格（§2-功能3）：
  - 5 类：太贵/不需要/换产品/服务不满/其他
  - 用户消息里能抽出 → 直接用；抽不出 → 问一句（固定话术："方便说一下为什么想退吗？"）
  - 问过一次仍抽不到 → cancel_reason="其他"，**不追问第二次**（法定权利）
  - span：slot_fill span 挂 attrs
- [ ] TDD 五步，Commit `feat: reason collect node — 5-class extraction, single followup max`

---

### Task 5: 意图评测 harness（T3 起步版）

**Files:**
- Create: `evals/intent_eval.jsonl`（起步 50 条：每类 3-4 条 + 15% hard negative，标注〔扩到 500 条待补〕）
- Create: `evals/run_intent_eval.py`
- Test: `tests/test_intent_eval.py`

**Interfaces:**
- Produces: `def run_eval(n: int | None = None) -> dict`（accuracy + confusion dict）；CLI 输出表格
- 行为：mock Gateway 跑全量 case（CI 可跑、不花真钱）；黑产/代理退保被误判为投诉的 case 单列（一票否决项）
- [ ] TDD 五步，Commit `feat: intent eval harness — starter 50-case set, confusion + blackprod veto`

---

### 完成定义

- pytest 全绿（111 旧 + 新增）；三个节点挂进 build_graph 并可端到端 invoke（mock Gateway）
- §0.1 span 树出现 intent / slot_fill 节点
- 意图评测 harness 可跑，黑产误判 = 0
- 已知不做：真实保单 API（mock）、Redis checkpoint（MemorySaver 先用）、话术生成（功能⑤ Phase 3 做）