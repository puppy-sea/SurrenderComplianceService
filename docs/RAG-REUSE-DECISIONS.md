# 功能⑤ RAG 复用决策记录

> 日期：2026-12-31 · 依据：RAG-JMU 分析报告 + owner 决策
> 用途：功能⑤（RAG 话术检索）实现时的决策依据

---

## Owner 决策（6 项）

| # | 议题 | 决策 |
|---|------|------|
| 1 | 向量库 | **Milvus Lite**（本地文件）——数百条话术够用，不做 standalone |
| 2 | Embedding | **DashScope text-embedding-v3**——无数据出境顾虑 |
| 3 | 双路召回 | **保留**——为更大量级预留，不算过度设计 |
| 4 | 四模式搬运 | 见下节 |
| 5 | 复用策略 | 待定 |
| 6 | RAG-JMU 仓库 | **并入主项目 rag/ 包**，.env 不带入（已移出 staged） |

---

## #4 四个模式的搬运方案

### 1. 双路召回融合 —— 搬骨架，修一个隐患

- 搬：`retrievers.py` 的融合逻辑（min-max 归一化 → 0.8×向量 + 0.2×BM25 → 按 source+chunk_index 去重 → top-5）
- 修：BM25 索引**初始化建一次**（RAG-JMU 每次检索重建全语料分词——性能隐患，必须改）
- 适配：metadata 从 `doc_id/doc_name/section/clause` 换成 `{script_id, category, stage, insurance_type, version}`

### 2. 空短路 + 阈值分支 —— 搬模式，加一条分支

- 搬：检索为空 → 短路返回，不调 LLM（qa.py:61 模式）
- 新增：**分数 < 0.45 → 走人工审核标准模板**（架构文档 §2-功能5 硬要求）
- ⚠️ 阈值语义：**阈值判定用向量路的原始 COSINE 分**（Milvus search 原样返回），融合归一化分只用于排序。两套分数不要混——否则 0.45 判定完全失真

### 3. temperature=0 —— 复用思路，参数走 Gateway

- 话术生成 = large_model 档，调用走 `llm/gateway.py`（temperature 参数 Gateway 转发）
- 不直接 import DeepSeek SDK

### 4. citation_id 出站校验 —— 新做（RAG-JMU 没有的）

- 生成的话术里引用的 citation_id 必须在 `compliance_scripts.json` 中真实存在
- 校验失败 → 剔除该引用或整条替换为模板
- 这是架构文档 §2-功能5 的出站硬约束

---

## 数据源映射

| RAG-JMU | 主项目功能⑤ |
|---------|------------|
| `data/policies/*.md`（8 份 HR 制度） | `data/compliance_scripts.json`（6 条话术起步，schema: id/category/stage/insurance_type/keywords/content/citation/version） |
| metadata: doc_id/doc_name/section/clause | metadata: script_id/category/stage/insurance_type/version |
| 硬过滤：无 | 硬过滤：insurance_type + stage + version（Milvus expr filter） |

## 待办（实现功能⑤时）

1. 编造扩充话术数据（owner 要求：从 6 条编造到数百条量级）
2. RAG-JMU 代码并入 `rag/` 包（loader/store 重写，retrievers/qa 照搬骨架）
3. .env 的 DashScope/DeepSeek key 合入主项目 .env（不入 git）
4. main() 入口改为供 graph/ 调用的类 + 异步适配（turn deadline 3.5s）