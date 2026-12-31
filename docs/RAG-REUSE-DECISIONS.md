# 功能⑤ RAG 复用决策记录

> 日期：2026-12-31 · 依据：RAG-JMU 分析报告 + owner 决策
> 用途：功能⑤（RAG 话术检索）实现时的决策依据

---

## Owner 决策（6 项）

| # | 议题 | 决策 | 修订（2026-12-31 架构顾问评审后） |
|---|------|------|------|
| 1 | 向量库 | ~~Milvus Lite~~ | **改为 standalone**（settings 已配 19530，JMU store 改 ≈5 行，基础设施统一）——owner 已同意 |
| 2 | Embedding | **DashScope text-embedding-v3**——无数据出境顾虑 | 维持；settings 留切换点（dashscope \| local_bge） |
| 3 | 双路召回 | **保留**——为更大量级预留 | 维持；实现时 filter 下推 + 修 BM25 重建 bug |
| 4 | 四模式搬运 | 见下节 | temperature=0 不照抄——话术生成按架构文档 §4.1 用 **0.7**（owner 已同意）；0 留给意图/裁判 |
| 5 | 复用策略 | **渐进式**（owner 定）：rag/ 扁平包先做功能⑤，知识库真开工时再提炼 core+adapters | 铁律：域概念（过滤维度/metadata/兜底文案）收拢在配置或单一模块，不散进逻辑 |
| 6 | RAG-JMU 仓库 | **并入主项目 rag/ 包**，.env 不带入（已移出 staged） | 复用完成后 JMU 移出主项目目录，保留为面试作品集 |
| 7 | 基础设施栈 | **Milvus（向量）+ MySQL（持久化）+ ES（关键词）**——owner 确认的栈 | ES 启用时机见下 |

## ES 启用时机（架构顾问建议 + owner 确认栈）

- settings 里 `es_index_compliance_scripts` 保留不动
- 功能⑤第一版：BM25 路走**进程内 rank_bm25**（数百条毫秒级），ES 不启用
- 语料上万或需要跨域检索时再启用 ES——启用动作 = 把 retrievers 的 BM25 路从进程内实现换成 ES 查询，接口不变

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

---

## 包结构设计（2026-12-31 补充：core + adapters 分层）

> 背景：owner 未来要搭个人知识库（读书笔记/思考），知识域会持续增加。
> 决策：rag/ 包从第一天按 core（领域无关）+ adapters（领域相关）分层——
> "one adapter = hypothetical seam, two = real"：功能⑤话术库 + 未来知识库是两个真实用例，缝是真实的。

```
rag/
├── core/                        # 领域无关——一次编写处处复用
│   ├── embeder.py               #   EmbeddingClient——provider 可配置（dashscope | local_bge）
│   ├── store.py                 #   VectorStore——Milvus 封装，uri 从 settings 读，upsert/search(expr)
│   ├── retrievers.py            #   HybridRetriever——双路融合（索引建一次），融合分只排序
│   ├── qa.py                    #   QAAssembler——prompt 组装 + 双短路（空/低分，阈值用原始 COSINE）+ 出站校验钩子
│   └── pipeline.py              #   RagPipeline——离线：load→split→embed→store；在线：retrieve→fuse→assemble
├── adapters/                    # 领域相关——每个知识域一个
│   ├── base.py                  #   DomainAdapter 抽象接口（缝的定义）
│   ├── compliance/adapter.py    #   功能⑤话术库：loader(JSON) + 过滤(险种/阶段/版本) + 兜底(模板)
│   └── books/                   #   未来知识库：占位，真开工时实现
└── README.md                    #   模式来源注明：双路融合/空短路/分词停用词 来自练习项目 RAG-JMU
```

### DomainAdapter 接口（缝的 5 个方法）

| 方法 | 语义 | 话术库（功能⑤） | 知识库（未来） |
|------|------|----------------|--------------|
| `load()` | 数据源读取 + metadata 抽取 | compliance_scripts.json | 书籍/笔记文件 |
| `split(docs)` | 切分策略 | 按条目（不切长文） | 按标题章节（MarkdownHeaderTextSplitter） |
| `filter_expr(q_ctx)` | Milvus expr 硬过滤维度 | insurance_type + stage + version | 书名 + 类型(笔记/原文) + 日期 |
| `boost_rules()` | 出处加权 | 无 | 我的笔记 > 书原文 |
| `fallback(q_ctx)` | 未命中/低分兜底 | 人工审核标准模板 | "未找到相关内容" + 建议 |

### 设计原则

1. **core 不 import 任何域**——core 只认识 DomainAdapter 接口
2. **每个域一个 Milvus collection**（compliance_scripts / books_notes），同一实例
3. **阈值判定用向量路原始 COSINE 分**（core 职责），融合分只排序
4. **两个待拍板项不影响此结构**：Milvus Lite vs standalone（store.py 的 uri 来自 settings，两者皆可）；temperature（Gateway 配置，不在 rag 包）
5. **books adapter 不现在实现**——只留占位。真开工时新增 loader + filter 维度，core 一行不动

---

## 待办（实现功能⑤时）

1. 编造扩充话术数据（owner 要求：从 6 条编造到数百条量级）
2. RAG-JMU 代码并入 `rag/` 包（loader/store 重写，retrievers/qa 照搬骨架）
3. .env 的 DashScope/DeepSeek key 合入主项目 .env（不入 git）
4. main() 入口改为供 graph/ 调用的类 + 异步适配（turn deadline 3.5s）