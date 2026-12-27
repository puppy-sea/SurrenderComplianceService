# SurrenderComplianceService 执行路线图

> 基于架构设计文档 v4，10 个功能点按依赖关系分 5 批推进
> 日期：2026-12-27

---

## 整体架构

```
                     ┌──────────────────┐
                     │   LLM Gateway    │  ← Phase 1（在做）
                     │   基础设施层      │
                     └──────┬───────────┘
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
   ┌────▼────┐      ┌──────▼──────┐      ┌─────▼─────┐
   │ ① 意图  │      │ ⑨ 转人工    │      │ ⑩ 会话    │
   │   识别  │      │   (横切)    │      │   续接    │
   └────┬────┘      └─────────────┘      └───────────┘
        │
   ┌────▼────┐
   │ ② 保单  │──────┐
   │   核验  │      │ 并行
   └────┬────┘  ┌───▼───────┐
        │       │ ③ 原因    │
        │       │   采集    │
        │       └───┬───────┘
   ┌────▼────┐      │
   │ ④ 事实  │◄─────┘
   │   组装  │ (calc_sv ∥ get_docs ∥ policy_terms)
   └────┬────┘
        │
   ┌────▼────┐
   │ ⑤ RAG   │
   │ 检索+生成│
   └────┬────┘
        │
   ┌────▼────┐
   │ ⑥ 合规  │
   │   闸门  │ (must-say → 违禁词 → 语义裁判)
   └────┬────┘
        │
   ┌────▼────┐
   │ ⑦ 意愿  │
   │   确认  │
   └────┬────┘
        │
   ┌────▼────┐
   │ ⑧ 发    │
   │   链接  │ (两段式 + 幂等)
   └─────────┘
```

---

## 五批推进计划

### Phase 1: 基础设施 ⏳

| # | 模块 | 文件名 | 说明 | 状态 |
|---|------|--------|------|------|
| — | LLM Gateway | `llm/gateway.py` 等 8 个文件 | 四层抽象：路由/脱敏/adapter/主备 | ⏳ 9 个 task，4 个 worker 在跑 |

**依赖**: 无（最底层）

---

### Phase 2: 入口 + 身份核验

| # | 功能点 | 核心逻辑 | 依赖 LLM task_type |
|---|--------|---------|-------------------|
| ① | **意图识别** | 12 类意图分类 → 置信度 < 0.7 追问 → 超时 800ms 关键词兜底 → 非退保路由 | `intent` (快模型) |
| ② | **保单核验** | user_id 系统注入 → 多保单卡片选择 → 身份核验失败转人工 → 犹豫期判定 | `slot_fill` (快模型) |
| ③ | **退保原因采集** | 结构化抽取 5 类 → 没说问一句不追问 | `slot_fill` (快模型) |

**②③ 可以并行**（不互相依赖）

**依赖**: Phase 1（LLM Gateway）

---

### Phase 3: 核心告知链路

| # | 功能点 | 核心逻辑 | 依赖 LLM task_type |
|---|--------|---------|-------------------|
| ④ | **事实组装** | calc_sv ∥ get_docs ∥ policy_terms 三工具并行 → 每个有降级口径 | `notice_generation` (大模型) |
| ⑤ | **RAG 检索 + 话术生成** | 改写→召回→重排 → 阈值 0.45 → 未命中走模板 → 大模型 3s | `notice_generation` |
| ⑥ | **合规闸门** | must-say 5项 → 违禁词 AC 自动机 → 语义裁判(fail-closed) → 重写最多 2 次 → 替换安全模板 | `compliance_judge` (独立模型) |

**④⑤⑥ 必须串行**：事实组装 → 生成话术 → 检查话术

**依赖**: Phase 2（②③）

---

### Phase 4: 完结链路

| # | 功能点 | 核心逻辑 |
|---|--------|---------|
| ⑦ | **意愿确认** | 一次确认 ≠ 二次施压。原话留存（同步写入） |
| ⑧ | **发退保链接** | 两段式 prepare→commit → 幂等键 → 24h TTL → 3 次全败登记工单 |

**依赖**: Phase 3（⑥）

---

### Phase 5: 横切能力

| # | 功能点 | 核心逻辑 | 可并行？ |
|---|--------|---------|---------|
| ⑨ | **转人工** | 7 种写死条件 → 交接包（摘要+事实+情绪+风险标签） | ✅ 可和 Phase 2 同步启动 |
| ⑩ | **会话续接** | Redis 30min 滚动 + 关键事实常驻 + MySQL 7 天快照 | ✅ 可和 Phase 2 同步启动 |

---

## LangGraph 状态机节点

所有 10 个功能由 LangGraph `StateGraph` 编排：

```python
# 伪代码
from langgraph.graph import StateGraph

graph = StateGraph(SurrenderState)

# 10 个功能对应 10 个节点
graph.add_node("intent", intent_node)           # ①
graph.add_node("policy_check", policy_node)     # ②
graph.add_node("reason_collect", reason_node)   # ③
graph.add_node("fact_assembly", fact_node)      # ④
graph.add_node("rag_generate", rag_node)        # ⑤
graph.add_node("compliance_gate", gate_node)    # ⑥
graph.add_node("confirm", confirm_node)         # ⑦
graph.add_node("send_link", link_node)          # ⑧
graph.add_node("escalate", escalate_node)       # ⑨
graph.add_node("resume", resume_node)           # ⑩

# 状态机路由
graph.set_entry_point("intent")
graph.add_edge("intent", "policy_check")
graph.add_conditional_edges("policy_check", route_policy, {
    "ok": "reason_collect",
    "fail": "escalate"
})
# ... 等等
```

---

## 每批完成后的验证

| Phase | 验证方式 |
|-------|---------|
| Phase 1 | `pytest tests/test_llm_gateway.py` 全绿 + 手动调一次真实 API |
| Phase 2 | 输入"我要退保" → 系统识别意图 → 核验保单 → 采集原因 |
| Phase 3 | 输入完整流程 → 生成告知话术 → 合规闸门通过 → 推送给"用户" |
| Phase 4 | 确认退保 → 收到链接 → 链接可打开且幂等 |
| Phase 5 | 中途关掉 → 重开 → 续接；触发转人工 → 交接包完整 |

---

## 备注

- 每个功能点按 **TDD → 实现 → review** 流程
- 已完成的功能点立刻派测试工程师写对应的评测用例（对齐文档 §4.6 七个评测集）
- 第 ④⑤⑥ 步的合规闸门是整个系统最关键的三个节点，不能跳过 review