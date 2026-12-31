# Phase 3 实现计划 — RAG core + ⑤话术检索 + ④事实组装 + ⑥合规闸门

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** 实现退保链路核心三节点：④事实组装（三工具并行 mock）+ ⑤RAG 话术检索+生成（全套 rag/core）+ ⑥合规闸门（must-say/违禁词/语义裁判三层）。外加 RAG 话术数据从 6 条编造到 100 条。

**Architecture:** RAG 走全套 rag/core（embeder + store + retrievers + qa），双路召回融合，Milvus standalone，DashScope embedding。④ 纯代码 mock 工具层。⑥ must-say 检查 + 违禁词 AC 自动机（确定性规则）+ 语义裁判走 Gateway `compliance_judge`（fail-closed）。三个节点串行（④→⑤→⑥），织入 LangGraph。

**Tech Stack:** pymilvus / jieba / rank_bm25 / dashscope（embedding）。Gateway 已有 `notice_generation` + `compliance_judge` task_type。

**Spec:** 架构文档 §2-功能4/5/6 + RAG-REUSE-DECISIONS.md（渐进式，先扁平 rag/ 包）

**Source files base:** `D:\面试\AI应用开发\SurrenderComplianceService\`

---

## Global Constraints

- rag/ 扁平结构（不做 core/adapters 分层——渐进式抽象，第二个知识域出现时再提炼）
- BM25 索引在 retriever 初始化时建一次，**不在每次查询时重建**（RAG-JMU bug 的纠正）
- 阈值判定用**原始 COSINE 分**（Milvus search 返回值），融合归一化分只用于排序
- 空结果 或 原始 COSINE < 0.45 → 走人工模板兜底（`compliance_scripts.json` 的 fallback 条目）
- citation_id 出站校验必须做——生成话术里引用的 citation_id 必须在 compliance_scripts.json 中真实存在
- 语义裁判模型 **不与生成同源**（Gateway 配置已保证：生成=OpenAI，裁判=Anthropic Claude）
- 现有 208 测试零破坏，Span 埋点在每个新节点落地

---

## Review Focus

1. 检索为空 或 top1 原始 COSINE < 0.45 → 走人工模板，**不调 LLM**（省成本 + 防幻觉）
2. 话术生成的 prompt 里数字只能从 ④ 的事实组装结果复制——**禁止模型计算金额**（§2-功能5）
3. 语义裁判超时 → fail-closed（按不合规处理）→ 合规集和红队集验证
4. 违禁词 AC 自动机要做**同音变体**检测（"退保"→"退宝"、"全额退"→"全額退"）
5. ④ 的三个 mock 工具如果某个超时/抛异常 → 节点按降级口径处理（"不给数字"→转人工 / "用兜底清单" / "用标准模板"），**不崩节点**

---

### Task 1: RAG embeder + store（Milvus 读写）

**Files:**
- Create: `rag/__init__.py`
- Create: `rag/embeder.py`
- Create: `rag/store.py`
- Test: `tests/test_rag_store.py`

**Interfaces:**
- Produces:
  - `class EmbeddingClient` — `async def embed(self, texts: list[str]) -> list[list[float]]`（DashScope 封装，批量 embedding）
  - `class VectorStore` — `async def create_collection(name, dim) / upsert(docs, embeddings) / search(query_vector, top_k, filter_expr) -> list[dict]`
- Milvus standalone uri 从 `settings.milvus_host:settings.milvus_port` 读
- collection 名 `compliance_scripts`，schema 含 `{text, citation_id, category, stage, insurance_type, version}`

- [ ] **Step 1: 写失败测试**——embeding 一条文本返回正确维度向量；store 的 upsert + search 往返正确；filter_expr 下推有效
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: rag embeder + vector store (DashScope + Milvus standalone)`

---

### Task 2: RAG retrievers（双路召回融合）

**Files:**
- Create: `rag/retrievers.py`
- Test: `tests/test_rag_retrievers.py`

**Interfaces:**
- Produces:
  - `class HybridRetriever` — `def __init__(self, store, docs: list[dict])`（建 BM25 索引一次）
  - `def retrieve(self, query: str, filter_expr: str, top_k=5) -> list[tuple[dict, float]]`（向量 top-20 + BM25 top-20 → 归一化 0.8/0.2 加权融合 → 去重 → top_k）

- [ ] **Step 1: 写失败测试**——双路召回返回结果；BM25 和向量路各有贡献；融合分排序正确
- [ ] **Step 2: FAIL** → **Step 3: 实现**（从 RAG-JMU retrievers.py 搬融合骨架，改 BM25 初始化位置，修重建 bug）→ **Step 4: 全量 PASS** → **Step 5: Commit** `feat: rag hybrid retriever (vector + BM25 fusion, index built once)`

---

### Task 3: RAG qa（双短路 + citation 校验）+ 话术数据编造

**Files:**
- Create: `rag/qa.py`
- Modify: `data/compliance_scripts.json`（6 条 → 100 条）
- Test: `tests/test_rag_qa.py`

**Interfaces:**
- Produces:
  - `class QAAssembler` — `async def assemble(self, query_ctx, retrieved: list[dict]) -> tuple[str, list[str], list[str]]`（prompt 文本 + 引用的 citation_ids + must-say 覆盖清单）
  - 双短路：`if not retrieved → fallback`；`if top1_score < 0.45 → fallback`
  - 出站校验：生成的 citation_id 必须在 `retrieved` 的 citation_id 集合中——不在的剔除引用
- 话术数据编造：按险种（重疾/医疗/意外/寿险/年金）× 退保阶段（犹豫期/期后）× 审核状态（已审核）各 5-8 条

- [ ] **Step 1: 写失败测试**——空结果短路；低分短路；citation 校验剔除不存在的引用
- [ ] **Step 2: FAIL** → **Step 3: 实现 + 编造数据** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: rag qa assembler + 100 compliance script entries`

---

### Task 4: RAG build（离线索引脚本）

**Files:**
- Create: `rag/build.py`
- Test: `tests/test_rag_build.py`（集成——命令行验证即可）

**Interfaces:**
- Produces:
  - `def build_index(data_path, store, embeder, force=False)`（load JSON → embed → drop old → create → upsert）
  - 防 JMU 坑：在线路径（QAAssembler）不持有 rebuild 方法。重建走独立 CLI `python -m rag.build [--force]`
  - `--force` 才允许覆盖已有 collection；默认拒绝

- [ ] **Step 1: 写失败测试**——build 后 search 可查；不传 force 拒绝覆盖已有 collection
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: rag build script (offline-only, force-gated)`

---

### Task 5: ④ 事实组装节点（mock 工具 + 降级口径）

**Files:**
- Create: `tools/calc_sv.py`（mock）
- Create: `tools/get_docs.py`（mock）
- Create: `tools/policy_terms.py`（mock）
- Create: `graph/nodes/fact_assembly.py`
- Test: `tests/test_fact_assembly.py`

**Interfaces:**
- Produces（三个 mock 工具，每个带失败模拟参数）:
  - `async def calc_surrender_value(policy_id, cancel_type) -> dict` — 返回 `{应退, 已交, 差额, 阶段}`
  - `async def get_required_docs(insurance_type, cancel_type) -> list[str]`
  - `async def policy_terms(product, version) -> str`
- 节点 `fact_assembly_node`：三个并行 `asyncio.gather` → 每个工具失败按降级口径（不给数字/"以核保为准"→转人工 / 兜底清单 / 标准模板）→ 组装 facts dict → 传入 state
- span: `tool.calc_sv` / `tool.get_docs` / `tool.policy_terms`

- [ ] **Step 1: WTF**——三工具正常并行；单个工具失败降级不崩节点；span 埋点产出
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: fact assembly node — three parallel mock tools with degradation`

---

### Task 6: ⑤ RAG 话术检索+生成（接 rag/core → Gateway notice_generation）

**Files:**
- Create: `graph/nodes/notice_generation.py`
- Test: `tests/test_notice_generation.py`

**Interfaces:**
- Consumes: `QAAssembler`（Task 3）+ `VectorStore`（Task 1）+ `HybridRetriever`（Task 2）+ `LLMGateway.generate(task_type="notice_generation")`
- Produces: `async def notice_generation_node(state) -> dict`——检索→双短路→assemble prompt→调 Gateway→citation 校验→返回 `{notice_text, citations, must_say_covered}`
- span: `rag.search` / `rag.rerank` / `llm.generate`

- [ ] **Step 1: WTF**——检索命中正常生成；未命中走模板；citation 校验剔除不存在的引用
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: notice generation node — RAG retrieve + LLM generate + citation check`

---

### Task 7: ⑥ 合规闸门节点（must-say + 违禁词 AC + 语义裁判）

**Files:**
- Create: `compliance/must_say.py`
- Create: `compliance/forbidden_words.py`（含 AC 自动机 + 同音变体）
- Create: `graph/nodes/compliance_gate.py`
- Test: `tests/test_compliance_gate.py`

**Interfaces:**
- Produces:
  - `def check_must_say(text: str, required_items: list[str]) -> list[str]` — 返回缺失的 must-say 项；空列表=通过
  - `class ForbiddenWordFilter` — `def scan(text: str) -> list[tuple[str, int]]`（命中词 + 位置）
  - `async def compliance_gate_node(state) -> dict` — 逐层检查：must-say → 违禁词（命中断裂）→ 语义裁判（调 Gateway `compliance_judge`）→ 阻断/重写最多 2 次 → 仍不过替换安全模板
- 语义裁判 prompt：三分类（合规/擦边/违规）+ 理由 + 命中片段。超时 → fail-closed。
- span: `guard.must_say` / `guard.forbidden` / `guard.semantic`

- [ ] **Step 1: WTF**——must-say 五项全过；违禁词正确命中/变体；语义裁判合规→放行；违规→重写→仍不过→安全模板；裁判超时→fail-closed
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: compliance gate — must-say + forbidden AC + semantic judge (fail-closed)`

---

### Task 8: LangGraph 织入 + 端到端

**Files:**
- Modify: `graph/builder.py`（织入 ④⑤⑥ + escalate + done 的完整接线）
- Modify: `graph/state.py`（如有新增字段：`notice_text, must_say_items, repair_count`）
- Test: `tests/test_phase3_e2e.py`

**Interfaces:**
- 端到端：mock Gateway + mock 工具 → 退保意图 → policy_check → reason_collect → **fact_assembly → notice_generation → compliance_gate** → done
- escalate 从 ④⑤⑥ 均可达

- [ ] **Step 1: WTF**——完整链路走通；④ 工具失败 → 另两个继续 → 降级；⑤ 低分 → 模板；⑥ 违禁词拦截 → 重写 → 通过
- [ ] **Step 2: FAIL** → **Step 3: 实现** → **Step 4: 全量 PASS** → **Step 5: Commit** `feat: Phase 3 wiring — ④⑤⑥ nodes integrated into LangGraph`

---

### 完成定义

- pytest 全绿（208 旧 + 新增）
- rag/build.py 成功索引 100 条话术，`python -m rag.build` 可重复执行
- mock Gateway 下退保主链路 ①→②→③→④→⑤→⑥→done 端到端走通
- Span 树新增：`tool.calc_sv / tool.get_docs / tool.policy_terms / rag.search / rag.rerank / llm.generate / guard.must_say / guard.forbidden / guard.semantic`
- 合规闸门三种路径全通：合规放行 / 违规重写通过 / 重写超限替换模板