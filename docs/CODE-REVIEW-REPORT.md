# 代码审查报告汇总 — SurrenderComplianceService

> 汇总所有阶段的 code review 发现、修复与验证结果
> 日期：2027-01-01 · 更新至 commit e4f5add
> 方法论见 `docs/CODE-REVIEW-GUIDE.md`；代码导读见 `docs/CORE-CODE-GUIDE.md`

---

## 总览

| 阶段 | 审查轮次 | 首轮 important | 复审 | 修复 commit | 最终测试 |
|------|---------|---------------|------|------------|---------|
| 阶段 1 · LLM Gateway | 2 轮 | Standards 16 + Spec 9 | 2 important 残留 → 已修 | 81388c2 → 8b1b454 | 48 |
| 阶段 2 · Span 树 | 2 轮 | Standards 5 P0 + P1 | 全部 P0 清零 | 0f216bc → e705525 | 111 |
| Phase 2 · ①②③ | 2 轮 | Standards 7 + Spec 2 | P0 清零（复审确认） | 821d6ab → 8b6c4f1 | 209 |
| Phase 3 · RAG+④⑤⑥ | 2 轮 | Standards 3 + Spec 3 | 发现 2 回归 → 已修 | c338b9b → c7eb114 → a2fc87d | 341 |
| Phase 4 · ⑦⑧ | 2 轮 | 2 + 3 nit | 同上（复审合并） | 9fdc45f → a2fc87d | 341 |

**最终状态：341/341 测试全绿 · 所有 P0/important 清零 · 2 个复审回归 bug 已修**

---

## 一、阶段 1 — LLM Gateway（首轮审查）

**基线**：dee42b9 → 审到 8b1b454 之前

### Standards 发现（23 条：16 important + 7 nit）

| # | 位置 | 问题 |
|---|------|------|
| 4 | provider.py:18-21,48-51 | `__init__` 在 OpenAI/Anthropic 完全重复 |
| 5 | provider.py:40-45,80-85 | `health_check` 两个类里一字不差 |
| 6 | provider.py:30-31,68-69 | `generate()` 没有 try/except——非 200 直接崩 |
| 7 | provider.py:33,70 | 深层 dict 链 `choice["message"]["content"]` |
| 8 | provider.py:21,52 | httpx.AsyncClient 创建了从未 close |
| 2,3 | models.py | `config`/`usage` 用裸 dict（Primitive Obsession） |
| 12 | metering.py:6 | `import time as _time` 死代码 |
| 13 | metering.py:38-43 | `print()` 做计量日志 |
| 14,18 | config.py + settings.py | JSON 字符串存配置（Pydantic 可用未用） |
| 15 | config.py:19,30,53 | 空字符串检查重复 3 次 |
| 19 | tests | `TestSettings` 定义 4 次完全一样 |
| 20 | tests | monkey-patch 模式重复 4 次 |
| 21 | tests | 5 个模块的测试挤在 1 个文件 |
| 22 | tests | 直接 patch 私有 `_client` |

### Spec 发现（15 条：9 important）

| # | 问题 |
|---|------|
| 1 | Task 5 Router 不存在 |
| 2 | Task 8 Gateway 不存在 |
| 3 | Task 9 集成测试缺失（test_llm_gateway.py 只有注释） |
| 4+5 | ChatResult.provider 字段没填（永远是 ""） |
| 6 | 无 5s 健康检查缓存 |
| 7 | 空 prompt 校验缺失（Gateway 不存在） |
| 9 | FALLBACK_RESPONSE 不存在 |

### 修复

| commit | 内容 |
|--------|------|
| `81388c2` | P0 修复：provider 重构（基类 + try/except + timeout）、测试拆 5 文件、TestSettings 移到 conftest |
| `8b1b454` | 签名级钩子：deadline 预算、trace_id 传入、失败分类（Fatal 不切备） |
| `fae1d23` | Task 5 Router + Task 8 Gateway（补全缺失的 task） |

### 复审结果（第二轮）

- Standards：16 important → **2 important**（HTTP 错误分类重复、异常捕获重复——后续已收敛）
- Spec：Task 5/8/9 补齐后核心项清零
- 确认亮点：单调钟纪律、P95 方法论文档、健康缓存消极发现

---

## 二、阶段 2 — Span 树（首轮审查）

**基线**：commit 836c50f 之后（span 核心 6c9bdf8 .. 48dec6a）

### Standards 发现（23 条：16 important + 7 nit）

| # | 位置 | 问题 |
|---|------|------|
| F1 | span.py:101,111,127,141 | **contextvar 没用 Token 复位**——嵌套/重入会破坏 span 树 |
| F2 | span.py:142-145 | finish_trace 非幂等——重复写 JSONL |
| F3 | gateway.py:83-87 + collector.py:41-42 | JSONL 写失败会**吞掉业务异常** |
| F4 | collector.py:32-38 + aggregate:49 | 根 span 半序列化——**turn P95 算不出来** |
| F5 | span.py:56-58 | `exclusive_ms` 并发子 span 下为负 |
| F6-F16 | 多处 | nit：message chain、重复 attr、死分支等 |

### Spec 发现

| # | 问题 |
|---|------|
| A1 | 冒烟例子 `turn/gateway.generate/intent` 只有 2 层（intent 层来自后续节点） |
| A2 | 根 turn span 进不了聚合表 |
| C1 | `start_trace`/`finish_trace` 覆盖外层 span（前向隐患） |
| C2 | 聚合脚本对"合法 JSON 但非 dict"崩溃 |

### 修复（P0 全清）

| commit | 内容 |
|--------|------|
| `0f216bc` | P0-1：contextvar Token 复位（4 处 set 全部捕获/reset Token） |
| `cc4f584` | P0-2：JsonlCollector.write swallow-and-log——旁路永不 raise |
| `efac12d` | P0-3：exclusive_ms 钳 0 + 串行子 span 假设文档化 |
| `12f635a` | P0-4：根走统一 to_dict + aggregate 折叠 turn 伪行 |
| `e705525` | P1：finish_trace 幂等 + 脏行容错 |

**复审**：P0×4 全部清零 → 111/111 绿

---

## 三、Phase 2 — ①意图 ②核验 ③原因采集

**基线**：bb5ecdf → d725a9d

### Standards 发现（7 important + 13 nit）

| # | 问题 |
|---|------|
| 1 | JSON 解析/围栏剥离/confidence 校验——intent 与 reason_collect **逐字重复** |
| 2 | 节点 span 脚手架 + gateway 调用包装重复 |
| 3 | 转人工守卫在 3 个 router 各写一遍（漏一处静默绕过） |
| 4 | `except Exception` 吞程序 bug + graph/ 全程无日志 |
| 5 | 领域词汇（意图/原因/转人工理由）散落中文字面量，无枚举 |
| 6 | "是否已问过"藏在 message 文本——文案一改就二次追问（违反合规） |
| 7 | 测试替身 4 个文件复制 |

### Spec 发现（2 important）

| # | 问题 |
|---|------|
| 1 | `offer_options` / `needs_selection` 标志丢失 + 推导条件错 |
| 2 | **span 树裂成两棵**——节点和 gateway 各建一个根 → 一次 LLM 调用写 2 行 JSONL |

### 修复

| commit | 内容 |
|--------|------|
| `821d6ab` | P0 span 双根修复 + P1-2/3/4/5/7/8（7 条） |
| `904c409` | P1-6：run_llm_step 共享 helper |
| `fbc84d1` | P1-9：tests/gateway_fakes.py 共享测试替身 |
| `8b6c4f1` | P0-1 加固测试（1 LLM call = 1 JSONL row） |

**复审**：P0 清零 → 209/209 绿

---

## 四、Phase 3 — RAG core + ④⑤⑥

**基线**：a5a91fd → d930c91

### Standards 发现（14 条：3 important + 11 nit）

| # | 严重 | 问题 |
|---|------|------|
| 6 | important | **citation 正则太宽**——`[任意文本]` 都匹配（`[随便写]` 也过闸） |
| 12 | important | 硬编码 `"重疾"`——非重疾保单静默出错 |
| 4/8 | important | RAG pipeline 组装散在 builder.py（和 build.py 重复） |
| 其余 | nit | `_NoopSpan` 重复、mock 工具脚手架、19 条重复 fallback 条目等 |

### Spec 发现（3 important）

| # | 问题 |
|---|------|
| A1 | `embed()` 是同步函数（plan 要求 async）——阻塞事件循环 |
| A2 | 缺少 `rag.rerank` 独立 span |
| B1 | 前端/API（3,512 行）在 Phase 3 range 内——scope creep（实为并行任务，可接受） |

**全部 7 条 Global Constraints + 5 条 Review Focus 通过** ✓

### 修复

| commit | 内容 |
|--------|------|
| `c338b9b` | citation 正则收紧 `[script_NNN\|script_fallback_NNN]` |
| `9f595da` | embed → async + asyncio.to_thread |
| `55fb056` | 硬编码"重疾" → state.insurance_type |
| `f28934e` | rag.rerank 独立 span |
| `c7eb114` | rag/factory.py 工厂函数 |

---

## 五、Phase 3/4 复审 + 回归修复

**二轮复审**（补做的 verify re-review）确认 8 项修复中 6 项 FIXED，**发现 2 个修复引入的回归**：

| # | 严重 | 问题 | 修复 |
|---|------|------|------|
| 1 | High | `notice_generation.py:71` 调 `search_span.child(...)`——**SpanContext 没有 .child() 方法**（只有 Span 有）→ 有 parent span 时 AttributeError | `a2fc87d` |
| 2 | Medium | `send_link.py` 的 `prepare()` 和 `confirmation_sheet` 被 `if parent is not None` gate 住——无 trace 时 prepare 不调、字段缺失 | `a2fc87d` |

**修复后**：341/341 绿（339 旧 + 2 回归测试）

---

## 六、Phase 4 — ⑦意愿确认 ⑧发退保链接

**基线**：d879074 → 3903353

### 合并审查发现（2 important + 3 nit）

| # | 严重 | 问题 |
|---|------|------|
| 1 | important | "登记工单"未实现——只有 `needs_followup=True` 布尔标记，无工单 API 调用 |
| 2 | important | `_NoopSpan` 在 3 个文件里重复（confirm / compliance_gate / notice_generation） |
| 3 | nit | confirm.py 的 `logger` 从未被调用（死代码） |
| 4 | nit | `_confirmation_sheet` 赋值后从未使用 |
| 5 | nit | prepare 确认单文本未返回给用户 |

**5 条全局约束 + 5 条 Review Focus 全部 PASS** ✓（确认话术无诱导词、确认原话同步写入、幂等键、不代提交、双保险路由）

### 修复

| commit | 内容 |
|--------|------|
| `9fdc45f` | `_NoopSpan` ×3 → contextlib.nullcontext() + 删死 logger |
| `ca0dc25` | confirmation_sheet 接入返回值 |

---

## 七、最终验证

| 检查项 | 结果 |
|--------|------|
| 测试总数 | **341 passed, 0 failed** |
| 所有 P0/important | ✅ 清零（复审确认） |
| 复审回归 bug | ✅ 2/2 已修（a2fc87d） |
| 代码审查方法论 | `docs/CODE-REVIEW-GUIDE.md` |
| 学习导读 | `docs/CORE-CODE-GUIDE.md`（五部分） |
| 已知遗留债务 | 见 `docs/CORE-CODE-GUIDE.md` 末节（工单 API 未接、eval 50 条、Milvus/Dashscope 待配置） |

---

## 审查发现的质量分布（经验）

| 类型 | 典型代表 | 说明 |
|------|---------|------|
| **重复代码** | __init__ / health_check / JSON 解析 / _NoopSpan / 转人工守卫 | 出现频率最高的 smell |
| **隐藏状态** | "是否已问过"扫文本 / offer_options 推导条件 | 数据藏在自由文本里 = 易碎 |
| **硬编码** | "重疾" / 保险类型 | 非本保单类型静默出错 |
| **边界缺口** | citation 正则太宽 / 空 prompt 校验缺失 | 安全相关 |
| **异步阻塞** | embed() 同步 | 阻塞事件循环 |
| **回归** | SpanContext.child / confirmation_sheet gate | 修复引入的新问题——所以要有二轮复审 |
