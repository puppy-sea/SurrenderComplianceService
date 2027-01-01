# 核心代码导读 — LLM Gateway

> 用途：owner 复查核心代码的导读地图。按阅读顺序组织（从简到繁），每个文件带行号引用、设计决策的 why、复查时问自己的问题。
> 代码基线：commit 8b1b454（含签名钩子）+ span 接入 · 2026-12-31
> 用法：对着源码逐段读，卡住的地方直接在项目主管聊天里问。

---

## 阅读顺序总览

```
① models.py     （5 分钟）  全系统词汇表——所有类型从这里出
② masker.py      （10 分钟） 最独立的模块，正则脱敏
③ provider.py    （20 分钟） 异常层级 + adapter 翻译
④ config.py + router.py（10 分钟）配置→路由表
⑤ metering.py    （5 分钟）  计量记录
⑥ gateway.py     （30 分钟） 四层串联，最核心
```

---

## ① llm/models.py — 全系统词汇表

**读什么**：4 个类型，28 行，全部读完。

| 类型 | 行号 | 要理解的 |
|------|------|---------|
| `SensitivityLevel` | :5-9 | 为什么三层不是两层——NONE/MASKED/SENSITIVE 对应"不脱敏/掩码证件手机/掩码金额+证件+手机"。金额是最敏感的（对外泄露直接可被诈骗），单独一级 |
| `ProviderType` | :11-14 | CLOUD/LOCAL 的唯一作用：决定**脱不脱敏**（gateway.py:194-199）。本地模型数据不出域所以不脱敏 |
| `RouteTarget` | :16-21 | 路由的结果——注意 `priority` 字段：主备的基石 |
| `ChatResult` | :23-30 | 所有厂商输出的**统一形态**。`provider` 字段是 P0 修复补的——计量靠它知道谁调了谁 |

**复查问自己**：如果明天要加一个 Gemini provider，这四个类型哪个需要改？（答案：都不用改——这就是抽象做对了的标志）

---

## ② llm/masker.py — 正则脱敏（最独立）

**读什么**：51 行，三组正则 + 一个 apply 方法。

| 位置 | 内容 | 要理解的 |
|------|------|---------|
| :17-19 | `_ID_PATTERN` | 15-18 位身份证：保留前 4 后 4，中间 `****`。`(?<!\d)`/`(?!\d)` 防止匹配到长数字的一部分 |
| :22-24 | `_PHONE_PATTERN` | 11 位手机号（1 开头） |
| :27-29 | `_AMOUNT_PATTERN` | 数字+可选空格+"元" |
| :31-52 | `apply()` | 分级处理逻辑 |

**核心设计**（:42-50）：SENSITIVE 级别用闭包计数器给金额编号——`[amount_1]`、`[amount_2]` 递增。为什么编号？因为生成后要做**逆转换**（gateway 拿到模型输出后把占位符还原成真实数字发给用户），没有编号就还原不了。

**复查问自己**：这个闭包 `nonlocal counter` 有并发问题吗？（答案：单次 apply 调用内安全——每次调用新建 counter；跨调用无共享状态）

---

## ③ llm/provider.py — 异常层级 + adapter 翻译（重要度 ★★★）

### 3.1 异常层级（:9-26）——本文件的灵魂

| 异常 | 对应 HTTP | Gateway 的反应 | 为什么 |
|------|----------|---------------|--------|
| `ProviderRetryableError` | 429 | 切下一个候选 | 限流是暂时的，换一家可能就通 |
| `ProviderFatalError` | 401/403 | **不切备**，直接兜底 | 认证错误换哪家都一样错——问题在你自己的 key |
| `ProviderUnavailableError` | 500+/超时 | 切下一个候选 | 服务端故障，换一家合理 |
| `MalformedResponseError` | 响应缺字段 | 切下一个候选 | 这家响应坏了，别家可能好的 |

**为什么这个分类是 Gateway 的灵魂**：失败分类（RETRYABLE vs FATAL）是调优文档 §4.1 的第一刀。没有它，一次 401 会把所有候选都试一遍——浪费时间还掩盖了真正的根因（你的 key 过期了）。

**复查问自己**：400（Bad Request）会被归到哪一类？（答案：:95-97 的兜底分支 → Unavailable。审查报告指出这语义上有争议——400 更像 Fatal。这是一个已知的待改进点）

### 3.2 基类 LLMProvider（:31-64）——P0 修复的产物

| 位置 | 内容 | 故事 |
|------|------|------|
| :39-44 | `__init__` + httpx.Timeout | 第一轮审查发现 OpenAI 和 Anthropic 的 `__init__` 一字不差 → 提到基类。timeout connect=10s/read=30s 是修复时加的——原来**没有任何超时**，网络挂了永远卡住 |
| :51-60 | `health_check()` | 同样是重复代码提到基类。注意：**它不做缓存**——缓存是 Gateway 的职责（分层：provider 只管"问一次"，Gateway 管"多久问一次"） |
| :62-64 | `close()` | 原来根本没有——httpx 客户端泄漏。审查 F8 发现的 |

### 3.3 adapter 翻译（:69-122 OpenAI / :127-189 Anthropic）——adapter 层的本质

对比两个 `generate()`，看"翻译"发生在哪：

| 差异点 | OpenAI | Anthropic |
|--------|--------|-----------|
| 端点 | `/chat/completions`（:73） | `/messages`（:131） |
| 认证头 | `Authorization: Bearer`（:74） | `x-api-key` + `anthropic-version`（:132-135） |
| 取文本 | `choices[0].message.content`（:102） | `content[0].text`（:166） |
| token 字段 | 直接 `usage`（:104） | `input_tokens→prompt_tokens` 翻译（:168-171） |
| 结束原因 | `finish_reason` | `stop_reason` |

**这就是 adapter 的全部意义**：上层永远只见 `ChatResult`，厂商差异被锁死在这一个文件里。

**复查问自己**：两个 generate() 的错误分类块（:82-97 vs :147-162）几乎一样——审查 F1 指出这是重复代码，该怎么消除？（答案：提到基类一个 `_raise_for_status()` 方法——这是已记录的待改进项）

---

## ④ llm/config.py + router.py — 配置到路由表

### config.py（54 行）

| 位置 | 内容 |
|------|------|
| :9-13 | `SENSITIVITY_MAP`——task_type → 敏感级别。注意 notice_generation 和 compliance_judge 是 SENSITIVE（prompt 含退保金额），slot_fill 是 MASKED |
| :16-24 | `load_providers()`——JSON 字符串解析 |
| :27-47 | `load_routing_rules()`——解析 + **按 priority ASC 排序**（:45）——排序就是主备顺序 |

**已知债务**（审查 F14）：配置用 JSON 字符串存在 settings 里，Pydantic 本可以做启动时校验——小项目可接受，量大后应改为 Pydantic model。

### router.py（17 行）——最小模块

`resolve()` 就一行核心：返回该 task_type 的候选列表（已按 priority 排好）。**"主备"不是 router 的功能，是排序的自然结果**——Gateway 按列表顺序试就是主备切换。

---

## ⑤ llm/metering.py — 计量（当前是最薄的层）

`LLMCallRecord`（:10-25）8 个必须字段对齐架构顾问 6.2 报告的设计：trace_id/task_type/model_name/provider/prompt_tokens/completion_tokens/cost_fen/timestamp。

**注意两处**（都是已排队待修的）：
- `cost_fen=0` 写死（gateway.py:212）——成本真算排在阶段 2 收尾任务
- `MeteringStore.record()` 只 print——落 Redis 排在同任务

---

## ⑥ llm/gateway.py — 四层串联（最重要，30 分钟）

### 6.1 全景：generate() 的结构（:50-87）

```
generate()（:50-87）——薄壳，只负责观测包装
  ├─ trace_id 缺省生成（:70-71）
  ├─ start_trace(trace_id)（:78）        ← span 树接入点
  ├─ with root.child("gateway.generate")（:80）
  │     └─ await self._generate_inner(...)（:81）← 全部业务逻辑
  └─ finally: finish_trace（:83-87）     ← 旁路落盘，永不影响业务
```

**设计决策**：业务逻辑抽成 `_generate_inner`（:89）——为了让 span 包装干净。审查 Spec 轴确认了这个拆分是"needed to keep the wrapping readable"。

### 6.2 _generate_inner 的四层串联（:89-168）——逐段读

**第一层：路由**（:97）
`targets = self.router.resolve(task_type)` → 按 priority 排好的候选列表。空列表 → 循环体不执行 → 直接走兜底（:154-168）。

**第二层：预算闸门**（:100-107）
```python
if deadline is not None and time.time() >= deadline:
    break   # ← 注意是 break 不是 continue：过期后后面的候选也不用试了
```
调优文档 §4.3"预算式 deadline 贯穿"的落地。**为什么在循环头部检查**：过期后连 health_check 都不做——不做无意义的工作。

**第三层：脱敏**（:109-110 + :194-199）
```python
safe_prompt = self._mask_prompt(prompt, task_type, target)
```
注意 :109 的注释——**脱敏在 try 之外**：masker 挂了是程序 bug，不该被算成 provider 故障切备。这是审查后才明确的边界。

**第四层：健康检查 + 调用 + 失败分类**（:112-147）——整个 Gateway 最精彩的 36 行：

```python
# 健康检查（:113-124）
try:
    healthy = await self._is_healthy(...)
except Exception:          # 健康检查本身挂了 → 视为不健康，切下一个
    continue
if not healthy:
    continue               # 5s TTL 缓存说不健康 → 跳过，不发无意义请求

# 调用 + 三类失败（:126-147）
try:
    result = await provider.generate(...)
except ProviderFatalError:     # 401/403
    break                      # ★ 不切备——换厂商也没用
except (ProviderError, TimeoutError):
    continue                   # ★ 消极发现：立刻标记 unhealthy，切下一个
```

**两个 ★ 是必懂点**：
1. `break` vs `continue` 的区别就是 Fatal 和 Retryable 的区别
2. **消极发现**（:141）：失败的请求本身就是一次免费的健康检查——不等 5s TTL，立刻标记。这是架构顾问 3.4 报告的核心设计

### 6.3 健康缓存（:172-190）

```python
self._health_cache: dict[str, tuple[bool, float]] = {}
```
- 读（:178-180）：TTL 5s 内直接用缓存
- 写：两个入口——主动探测（:185）+ 消极发现（:190）

**审查确认的已知边界**（:175-176 docstring 自己写了）：没有"单飞"——并发未命中时可能各探测一次。160 日活无所谓，量大后要加。

### 6.4 兜底（:154-168）

`FALLBACK_RESPONSE`（:26-32）按 task_type 定义兜底话术。**注意 compliance_judge 是空字符串**（:29）——裁判挂了返回空 = fail-closed，上层把空回复按"不合规"处理。这是故意的：裁判挂了宁可全拦也不能放行。

### 6.5 计量（:201-218）

只在成功后记录（:149）。`cost_fen=0` 和 `retry_count=0` 写死——失败路径计量 + 成本真算在阶段 2 收尾任务里正在补。

---

## 贯穿全文的三个设计原则（复习用）

| 原则 | 代码证据 |
|------|---------|
| **Prompt 防模型不听话，代码防用户不守规矩** | user_id 永远不从模型来；脱敏在代码层不在 Prompt 层 |
| **观测是旁路** | collector=None 行为不变（:45-46）；finish_trace 在 finally 里且不抛 |
| **失败分类决定动作** | break（Fatal）/ continue（Retryable）一字之差 = 两种完全不同的故障观 |

---

## 复查清单（逐项打勾）

```
□ models.py     — 能说出 ChatResult 每个字段被谁消费
□ masker.py     — 能解释 [amount_1] 编号的用途（逆转换）
□ provider.py   — 能画出 4 个异常类 → Gateway 动作的映射
□ provider.py   — 能指出两个 generate() 的 5 处翻译差异
□ config.py     — 能说出 SENSITIVITY_MAP 里哪个 task 是 SENSITIVE、为什么
□ router.py     — 能解释"主备是排序的自然结果"
□ gateway.py    — 能逐段讲完 _generate_inner 的四层
□ gateway.py    — 能说清 break 和 continue 的语义差
□ gateway.py    — 能解释消极发现为什么比 5s TTL 主动探测更好
□ gateway.py    — 能说出 compliance_judge 兜底为空字符串的原因（fail-closed）
```

---

## 已知债务清单（复查时会看到，不是你的问题）

| 债务 | 位置 | 状态 |
|------|------|------|
| 两个 generate() 错误分类块重复 | provider.py:82-97/147-162 | 审查 F1，待修 |
| 400 归类为 Unavailable（语义争议） | provider.py:95-97 | 审查记录，待讨论 |
| ~~cost_fen=0 写死~~ | gateway.py:212 | ✅ 已修（dac6d89：单价表 + record() 内收敛） |
| ~~MeteringStore 只 print~~ | metering.py:38 | ✅ 已修（同上：Redis + print 兜底） |
| ~~失败路径不计量~~ | gateway.py:149 | ✅ 已修（同上：status 字段 + 失败候选逐条记） |
| 生产接线（真实 Redis 客户端） | main.py 装配时 | 服务装配阶段处理 |
| 健康缓存无单飞 | gateway.py:175 | 160 日活不急 |
| config 用 JSON 字符串 | config.py 全部 | 量大后改 Pydantic |
| 节点脚手架重复（P1-6）| intent.py / reason_collect.py | 下个 PR |
| 测试替身 4 文件复制（P1-9）| tests/ | 下个 PR |

---

# 第三部分 — Phase 2 功能节点

> 文件：graph/ 包（state + builder + edges + nodes） + tools/ + evals/
> 前置：读完第一、二部分（Gateway + Span 树）
> 状态：P0/P1 修复后（821d6ab），208/208 绿

---

## 阅读顺序

```
⑧ graph/domain.py          （3 分钟）  词汇表——4 个枚举，全系统引用
⑨ graph/state.py           （5 分钟）  15 字段会话状态
⑩ graph/nodes/_llm_json.py （3 分钟）  共享 JSON 解析（审查去重产物）
⑪ graph/edges/__init__.py  （5 分钟）  条件路由 + 转人工守卫
⑫ graph/nodes/intent.py    （20 分钟） ① 意图识别——最复杂的节点
⑬ graph/nodes/policy_check.py （10 分钟） ② 保单核验——纯代码，不走 LLM
⑭ graph/nodes/reason_collect.py （10 分钟） ③ 原因采集——一条关键合规规则
⑮ graph/builder.py         （5 分钟）  LangGraph 接线
⑯ tools/policy_tools.py    （5 分钟）  保单 mock 层
```

---

## ⑧ graph/domain.py — 领域词汇表

**为什么需要这个文件**：审查 F5 发现意图/原因/转人工理由/保单状态散落在 6 个文件里——中文裸字符串，一处笔误静默改变路由行为。枚举 = 一处修改、全系统生效。

| 枚举 | 值 | 谁在用 |
|------|-----|--------|
| `Intent` | 13 类 | intent 节点校验 + edges 路由 + eval harness |
| `CancelReason` | 5 类 | reason 节点校验 |
| `EscalationReason` | 3 个（越权/状态异常/不存在） | policy_check + edges 守卫 |
| `PolicyStatus` | ACTIVE/SURRENDERED/... | policy_check 状态校验 |

**注意**：`Python 3.11+` 的 `StrEnum` 继承自 `str`——枚举值 `Intent.SURRENDER == "退保"` 为 `True`，hash 相同。所以现有测试没破坏：它们比较的都是 `"退保"` 字符串，枚举值运行时透明。

---

## ⑨ graph/state.py — 15 字段的会话状态

**P1-2 修复的故事**：原来的 13 字段用"推导公式"替代显式字段——`offer_options = confidence < 0.7 且 followup_count ≥ 1`。问题是第一次追问后（followup_count=1, confidence<0.7）公式就是 True——但用户刚被问了一句，他还没看到菜单。审查发现推导不成立，加回显式字段。

**复查重点**：`messages` 字段的 `operator.add` 追加语义——LangGraph 的 reducer 机制。同一个 turn 里 intent 追问话术、policy_check 卡片列表、reason_collect 采集话术追加到同一条 messages 上，互不覆盖。

---

## ⑩ graph/nodes/_llm_json.py — 共享 JSON 解析

**审查 F1 去重产物**。三个函数：

| 函数 | 谁在用 |
|------|--------|
| `strip_code_fence(text)` | parse_json_object 内部调用 |
| `parse_confidence(raw) → float` | intent + reason |
| `parse_json_object(text) → dict\|None` | 两节点的解析入口 |

**为什么不是更高级的 `parse_classified_json(text, allowed, key)`**：intent 多一个 `missing_slots: list` 字段，reason 不需要。用底层 `parse_json_object` + 各节点自己取字段，比万能函数传参清晰。

---

## ⑪ graph/edges/__init__.py — 条件路由

**P1-3 修复的故事**：三个 router 各写了 `if state.get("escalation_reason"): return "escalate"`——漏一处就静默绕过。修复抽了 `_must_escalate(state)`，三处都调它。新增 fail-closed 条件只改一处。

**路由表**：
```
intent → (退保) policy_check / (高风险) escalate / (其他) done
policy_check → (通过) reason_collect / (escalation) escalate / (卡片) done
reason_collect → (escalation) escalate / (完成) done
```

**复查问自己**："非退保意图走 done" 为什么现在不报错？（答案：Phase 3 才实现意图路由分发，现在 done 是占位节点——业务上非退保意图走了 done 就是"本轮到此为止，Phase 3 会换成真正的分发"）

---

## ⑫ graph/nodes/intent.py — ① 意图识别节点

**最复杂的节点**。三个设计值得细看：

**1. 工厂模式**（`make_intent_node(gateway, collector) → node function`）——LangGraph node 函数签名固定 `async (state) -> dict`，不能传依赖参数。Gateway 通过闭包注入。

**2. 置信度决策树（`_classify`）**：
```
call_gateway → 窄 try（P1-4：解析放外面，parser bug 正常传播）
  ↓ 失败 → keyword_fallback → degraded=True
  ↓ 成功 → _parse_intent_json → 分类
confidence ≥ 0.7 → 采用（followup_count=0, offer_options=False）
confidence < 0.7 且未问过 → 固定话术追问（followup_count=1）
confidence < 0.7 且问过 → 选项菜单（offer_options=True）
```

**3. span 接入**：`root = start_trace(trace_id)` → `root.child("intent")` → 内部调 `gateway.generate(..., trace_id=trace_id)`。**P0 修复后** gateway 发现有 current_span → 挂上去当子节点，而不是再建一个根。JSONL 里 `turn → intent → gateway.generate` 三层。

**关键词兜底**（`keyword_fallback`）：命中"退保/退钱/不想要/不想续/不交了/太贵" → 置信度 0.6 → 追问路径。

---

## ⑬ graph/nodes/policy_check.py — ② 保单核验

**纯代码节点，不走 LLM**——这个架构选择是整个退保系统的权限基础。

```
1. 确定保单：未指定 → 查用户保单 → 0 个/多 1 个/单 1 个
2. 查单：policy_no → get_policy → None → 转人工
3. 归属校验（先于状态）：policy.user_id != session.user_id → 转人工
4. 状态校验：非 ACTIVE → 转人工
5. 通过：policy_verified=True + in_cooling_off
```

**归属校验为什么先于状态校验**："帮我查我老婆的保单"→ 越权（红队场景）。P1-2 修复：多保单分支加 `needs_selection: True`（显式标志——不再和"无保单"分支共享推导条件）。

---

## ⑭ graph/nodes/reason_collect.py — ③ 退保原因采集

**一条关键合规规则**："抽不到不追问第二次，记'其他'放行——退保是法定权利（第四十条）"。

**P1-7 修复**：`_reason_already_asked` 原来扫 message content 文本——文案一改就二次追问。修复后按 `"kind": "reason_question"` 匹配。

决策分支：
```
call_gateway → parse → 抽到具体原因（4 类之一）→ 直接用
  抽到"其他"/非法/异常：
    没问过 → 问一次（kind="reason_question"）
    问过 → cancel_reason="其他"，放行
```

---

## ⑮ graph/builder.py — LangGraph 接线

StateGraph 挂节点 + 连条件边。`gateway=None` 时用占位节点（骨架模式——Task 1 遗留，可以不注入 Gateway 就测骨架接线）。

---

## ⑯ tools/policy_tools.py — 保单 mock 层

从 `data/policies.json` 读 5 张保单进内存。`list_policies(user_id)` 和 `get_policy(policy_no)` 纯同步。`reload_policies` 暴露给测试重置。真实环境换成保单系统 API——接口相同。

---

## Phase 2 复查清单

```
□ domain.py      — 能说出 4 个枚举各被哪几个模块引用
□ state.py       — 能解释 messages 的 operator.add 追加机制
□ edges          — 能画出 intent→policy_check→reason_collect→done 完整路由图（含 escalate 岔路）
□ intent.py      — 能讲完置信度决策树的 3 个分支（采用/追问/菜单）
□ policy_check   — 能说出"归属校验先于状态校验"的原因
□ reason_collect — 能说出"不追问第二次"的架构依据（第四十条）
□ builder.py     — 能描述 gateway=None 时骨架行为
□ 端到端          — 能从"我要退保"画出 intent→policy_check→reason_collect→done 完整数据流
```

---

## 已知债务（本阶段遗留）

| 债务 | 状态 |
|------|------|
| 节点脚手架重复（P1-6）——intent/reason 的 span 生命周期可共享 helper | 下个 PR |
| 测试替身 4 文件复制（P1-9）—— FakeProvider 等 | 下个 PR |
| eval harness 只 50 条，mock 规则保证黑产误判=0 而非真 LLM 保证 | 扩 500 条时解决 |

---

# 第二部分 — Span 树观测库（P0 修复后）

> 文件：middleware/span.py（233 行）+ collector.py + scripts/aggregate_spans.py
> 阅读前置：第一部分 ⑥ gateway.py——你已经见过 start_trace/finish_trace 怎么被调用
> 状态：P0×4 + P1 已清零（commits 0f216bc/cc4f584/efac12d/12f635a/e705525），111/111 绿

---

## ⑦ middleware/span.py — 嵌套秒表 + 异步传播（40 分钟，全库最有教学价值的文件）

### 7.1 全景：三个角色

```
Span（:55-109）        数据节点——秒表读数 + 属性 + children 树
SpanContext（:112-149） with 语法糖——进出时的"开表/停表/挂树/复位"
模块级函数             start_trace / finish_trace / current_span / trace_span
```

### 7.2 必懂点 ①：ContextVar + Token 纪律（P0-1 的故事，:33-52）

**修复前（错的）**：
```python
_current.set(span)          # 进入子 span
...                          # 退出时：
_current.set(self.parent)   # "写回"式恢复
```

**为什么错**：写回假设"退出时父节点还是进入前的那个"。两个反例：
1. **重入死树**：`finish_trace(root)` 之后又 `with root.child("x")`——退出时把 `_current` 写回已收表的 root，后续所有装饰器调用静默挂到死树上
2. **嵌套 trace**：外层 `@trace_span` 里调 gateway.generate（内部 start_trace）——内层 finish 把 `_current` 置 None，外层还没退完就被清了

**修复后（:40-52）**：
```python
self._token = _current.set(span)      # 进入时捕获 Token
_current.reset(self._token)           # 退出时精确回滚到 set 之前的值
```

**Java 类比**：这就是" finally 里恢复 ThreadLocal 必须先存旧值"的精确版——`Token` 是 contextvar 给你的"回滚点"。`_reset_current()`（:40-52）还处理了 Token 失效的兜底（跨 context 复位会抛 ValueError → 退化为显式写回）。

**复查问自己**：为什么 asyncio.Task 会自动隔离 context？（答案：Task 创建时拷贝当前 context 副本——所以并发 turn 各自的 set/reset 互不可见，测试 test_concurrent_turns_isolated_by_contextvar 钉住了这个）

### 7.3 必懂点 ②：exclusive_ms 的串行假设（P0-3，:78-87）

```python
max(0.0, self.duration_ms - sum(c.duration_ms for c in self.children))
```

公式对**严格串行**子 span 成立；并行（gather）子 span 时长重叠，求和超父 → 负数 → **钳 0**。为什么钳 0 而不是算真实值：并行时"真实自耗"在数学上无法从总时长分离——0 是"归零收益"的保守上界（§0.1 的收益只会被低估，不会被夸大——保守方向是对的）。

**复查问自己**：聚合脚本对旧数据里的负值也钳了 0——为什么要兼容旧数据？（答案：logs/spans.jsonl 里已有历史观测，聚合器升级不能让旧文件报错）

### 7.4 必懂点 ③：finish_trace 的幂等与乱序防御（:163-182）

```python
if span.finished:
    return                              # 幂等（P1）：一个 turn 永远一行 JSONL
if _current.get() is span:
    _reset_current(span.token, None)    # 乱序防御：只有 _current 指向本根才复位
```

两个防御各对应一个真实 bug：重复收表（double write）和外层先于内层收表（clobber 内层）。**看 :174 的条件**——不是无条件复位，是"确实指向本根才复位"。

### 7.5 AOP 装饰器（:193-223）——你熟悉的模式

```python
@trace_span("intent")
async def intent_recognize(...): ...
```

- :201 分流 async/sync（计时逻辑一致，只是 await 差异）
- :204 `_parent_or_new_root()`：有当前 span 就挂上去（成为兄弟节点），没有就自建根（standalone 调用）
- :208-210 `finally: finish_trace`——异常路径也收表
- `functools.wraps`（:202/:213）保留函数元信息——业务函数体零污染

### 7.6 collector.py + aggregate_spans.py（各 10 分钟）

| 文件 | 必懂点 |
|------|--------|
| collector.py | 每写开一次文件句柄（:41 `with open("a")`）；写失败 swallow-and-log（P0-2：旁路永不 raise）；根 span 走统一 to_dict 序列化（P0-4：消除 total_ms/duration_ms 双命名） |
| aggregate_spans.py | P95 用 nearest-rank（`ceil(q*n)`，:17-20 有文档化的方法论证——为什么不用 statistics.quantiles）；turn 伪行（P0-4：根的 total_ms 折叠成 "turn" 行，exclusive 对根跳过打印 `-`）；坏行容错（P1） |

---

## Span 树复查清单

```
□ span.py      — 能说出 Token 复位 vs 写回恢复的区别（画嵌套场景的 _current 变化）
□ span.py      — 能解释 exclusive_ms 为什么钳 0 且方向是保守的
□ span.py      — 能说出 finish_trace 两道防御各防什么 bug
□ span.py      — 能描述装饰器在"有父/无父"两种情况下的行为
□ collector.py — 能解释"旁路永不 raise"的落地位置
□ aggregate.py — 能解释 nearest-rank P95 为什么单条=本身、3条=max
□ 端到端       — 能从 gateway.generate 讲到 JSONL 一行再讲到聚合表（完整数据流）
```

---

## 全库复查完成后的下一步

LLM Gateway（第一部分）+ Span 树（第二部分）都复查通过后：
1. 阶段 2 收官（metering Redis + 护栏 + 失败计量 + P0 全清）
2. 进功能开发：Phase 2（①意图识别 ②保单核验 ③原因采集）——每个节点建成时自动挂进 span 树，你在 §0.1 待填表里看到它们的 exclusive time

---

# 第三部分 — Phase 2 功能节点（P0/P1 修复后）

> 文件：graph/ 包（state + builder + edges + nodes/*）+ tools/ + evals/
> 前置：读完第一、二部分（Gateway + Span 树）
> 状态：P0 已修复（821d6ab），208/208 绿

---

## 阅读顺序

```
⑧ graph/domain.py       （3 分钟）  词汇表——5 个枚举，全系统引用
⑨ graph/state.py         （5 分钟）  15 字段会话状态
⑩ graph/nodes/_llm_json.py （3 分钟） 共享 JSON 解析（审查去重产物）
⑪ graph/edges/__init__.py  （5 分钟）  条件路由 + 转人工守卫
⑫ graph/nodes/intent.py    （20 分钟） ① 意图识别——最复杂的节点
⑬ graph/nodes/policy_check.py （10 分钟） ② 保单核验——纯代码，不走 LLM
⑭ graph/nodes/reason_collect.py （10 分钟） ③ 原因采集——一条关键合规规则
⑮ graph/builder.py        （5 分钟）  LangGraph 接线
⑯ tools/policy_tools.py   （5 分钟）  保单 mock 层
```

---

## ⑧ graph/domain.py — 领域词汇表

**为什么需要这个文件**：审查 F5 发现意图/原因/转人工理由/保单状态散落在 6 个文件里，中文裸字符串——一处笔误静默改变路由行为。枚举是一处修改、全系统生效。

| 枚举 | 值 | 谁在用 |
|------|-----|--------|
| `Intent` | 13 类 | intent 节点校验 + edges 路由 + eval harness |
| `CancelReason` | 5 类 | reason 节点校验 |
| `EscalationReason` | 3 个（越权/状态异常/不存在） | policy_check + edges 守卫 |
| `PolicyStatus` | ACTIVE/SURRENDERED/... | policy_check 状态校验 |

**注意一个坑**：`Python 3.11+` 的 `StrEnum` 继承自 `str`——枚举值 `Intent.SURRENDER == "退保"` 返回 `True`，hash 相等。所以现有测试没有破坏：它们比较的都是 `"退保"` 字符串，枚举值在运行时透明。

---

## ⑨ graph/state.py — 15 字段的会话状态

**P1-2 修复的故事**：原来的 13 字段用"推导公式"替代显式字段——`offer_options = confidence < 0.7 且 followup_count ≥ 1`。问题是第一次追问后（followup_count=1, confidence<0.7）公式就是 True——但用户刚被问了一句，他还没看到菜单。审查发现这个推导不成立，加回了显式字段。

**复查重点**：`messages` 字段的 `operator.add` 追加语义——LangGraph 的 reducer 机制。同一个 turn 里 intent 的追问话术、policy_check 的卡片列表、reason_collect 的采集话术追加到同一条 messages 上，互不覆盖。

---

## ⑩ graph/nodes/_llm_json.py — 共享 JSON 解析

**审查 F1 去重产物**。三个函数：

| 函数 | 谁在用 |
|------|--------|
| `strip_code_fence(text)` | parse_json_object 内部调用 |
| `parse_confidence(raw) → float` | intent + reason |
| `parse_json_object(text) → dict\|None` | intent._parse_intent_json + reason._parse_reason_json |

**为什么不是 `parse_classified_json(text, allowed, key)` 更高级封装**：intent 和 reason 的 extra 字段不同（intent 多了一个 `missing_slots: list`）。用底层 `parse_json_object` + 各节点自己取字段，比用一个万能函数传参清晰。

---

## ⑪ graph/edges/__init__.py — 条件路由

**P1-3 修复的故事**：三个 router 函数 `route_after_intent` / `route_after_policy_check` / `route_after_reason` 各写了 `if state.get("escalation_reason"): return "escalate"`——审查 F3 指出漏一处静默绕过。修复抽了一个 `_must_escalate(state)`，三个 router 都调它。新增 fail-closed 条件只需改一处。

**路由表**：

```
intent → (退保) policy_check / (高风险) escalate / (其他) done
policy_check → (通过) reason_collect / (escalation) escalate / (卡片) done
reason_collect → (escalation) escalate / (完成) done
```

**复查问自己**：为什么"非退保意图走 done"不报错？（答案：Phase 3 才实现意图路由分发，现在 done 是占位节点——业务上非退保意图走了 done 就是"本轮到此为止，Phase 3 会换成真正的分发逻辑"）

---

## ⑫ graph/nodes/intent.py — ① 意图识别节点

**最复杂的节点**。三个设计值得细看：

**1. 工厂模式**（`make_intent_node(gateway, collector) → node function`）——LangGraph 的 node 函数签名固定 `async (state) -> dict`，不能传依赖参数。Gateway 通过闭包注入。

**2. 置信度决策树**（`_classify`）：
```
call_gateway → 窄 try（P1-4：解析放外面，不会把 parser bug 吞成 degraded）
  ↓ 失败 → keyword_fallback → 返回 degraded=True
  ↓ 成功 → _parse_intent_json → 分类
confidence ≥ 0.7 → 采用（followup_count 清零，offer_options=False）
confidence < 0.7 且未问过 → 固定话术追问（followup_count=1）
confidence < 0.7 且问过 → 选项菜单（offer_options=True）
```

**3. span 接入**：`root = start_trace(trace_id)` → `root.child("intent")` → 内部调 `gateway.generate(..., trace_id=trace_id)`。**P0 修复后** gateway 发现有 current_span → 挂上去当子节点，而不是再建一个根。JSONL 里 `turn → intent → gateway.generate` 三层。

**关键词兜底**（`keyword_fallback`）：命中"退保/退钱/不想要/不想续/不交了/太贵" → 置信度 0.6 → 走追问路径。

---

## ⑬ graph/nodes/policy_check.py — ② 保单核验

**纯代码节点，不走 LLM**——这个架构选择是整个退保系统的权限基础。四个步骤按顺序：

```
1. 确定保单：未指定 → 查用户保单列表 → 0 个/多 1 个/单 1 个
2. 查单：policy_no → get_policy → None → 转人工
3. 归属校验（先于状态）：policy.user_id != session.user_id → 转人工
4. 状态校验：非 ACTIVE → 转人工
5. 通过：policy_verified=True + in_cooling_off
```

**归属校验为什么先于状态校验**：审查 F3 专门确认了顺序——越权的发现必须比状态异常的优先级高。"帮我查我老婆的保单"→ 越权：这是红队场景。

**P1-2 修复**：多保单分支加 `needs_selection: True`（显式标志，不再依赖"policy_verified=False 且 escalation_reason 为空"推导——无保单分支也是这两个条件但语义完全不同）。

---

## ⑭ graph/nodes/reason_collect.py — ③ 退保原因采集

**一条关键合规规则**："抽不到不追问第二次，记'其他'放行——退保是法定权利（第四十条）"。

**P1-7 修复**：`_reason_already_asked` 原来扫 message content 文本（`== REASON_QUESTION`）——文案一改就二次追问。修复后按 `kind == "reason_question"` 匹配。问句消息带 `"kind": "reason_question"` 字段。

**决策分支**：
```
call_gateway → parse → 抽到具体原因（4 类之一）→ 直接用，不追问
  抽到"其他"/非法/异常：
    没问过 → 问一次（kind="reason_question"）
    问过 → cancel_reason="其他"，放行（不追问第二次）
```

---

## ⑮ graph/builder.py — LangGraph 接线

**LangGraph 的 StateGraph**往上挂节点、连条件边。`gateway=None` 时用占位节点（骨架模式——Task 1 遗留，允许不注入 Gateway 就能测骨架接线）。生产环境注入真节点。

---

## ⑯ tools/policy_tools.py — 保单 mock 层

从 `data/policies.json` 读 5 张保单进内存。`list_policies(user_id)` 和 `get_policy(policy_no)` 是同步查询。**`reload_policies` 暴露给测试重置**（测试间数据隔离）。真实环境会换成保单系统 API——接口相同。

---

## Phase 2 复查清单

```
□ domain.py     — 能说出 4 个枚举各被哪几个模块引用
□ state.py      — 能解释 messages 的 operator.add 追加机制
□ edges         — 能画出 intent→policy_check→reason_collect→done 的完整路由图（含 escalate 岔路）
□ intent.py     — 能讲完置信度决策树的 3 个分支（采用/追问/菜单）
□ policy_check  — 能说出"归属校验先于状态校验"的原因
□ reason_collect — 能说出"不追问第二次"的架构文档依据（第四十条）
□ builder.py    — 能描述 gateway=None 时的骨架行为
□ 端到端         — 能从 intent("我要退保")→policy_check→reason_collect→done 画出完整数据流
```

---

## 已知债务（本阶段遗留）

| 债务 | 状态 |
|------|------|
| 节点脚手架重复（P1-6）——intent/reason 的 span 生命周期可共享 helper | 下个 PR |
| 测试替身 4 文件复制（P1-9）—— FakeProvider 等 | 下个 PR |
| eval harness 只 50 条，mock 规则保证黑产误判=0 而非真 LLM 保证 | 扩 500 条时解决 |

---

# 第四部分 — Phase 3：RAG core + ④事实组装 + ⑤话术生成 + ⑥合规闸门

> 文件：rag/ 6 个 + compliance/ 2 个 + tools/ 3 个 mock + graph/nodes/ 3 个新节点
> 前置：读完第一~三部分
> 状态：双轴审查 + 复审 + 2 个回归修复后（a2fc87d），341/341 绿

---

## 阅读顺序

```
⑰ rag/store.py           （10 分钟） Milvus 封装 + 原始 COSINE 分
⑱ rag/embeder.py         （5 分钟）  DashScope embedding（async）
⑲ rag/retrievers.py      （15 分钟） 双路融合——修掉 JMU 的 BM25 重建 bug
⑳ rag/qa.py              （15 分钟） 双短路 + citation 出站校验 ← 最重要
㉑ rag/factory.py + build.py （5 分钟） 管线装配 + 离线索引
㉒ tools/calc_sv.py / get_docs / policy_terms （5 分钟） 三个 mock 工具
㉓ graph/nodes/fact_assembly.py （10 分钟） ④ 三工具并行 + 降级
㉔ graph/nodes/notice_generation.py （10 分钟） ⑤ RAG→Gateway
㉕ compliance/must_say.py + forbidden_words.py （10 分钟） 规则层
㉖ graph/nodes/compliance_gate.py （15 分钟） ⑥ 三层闸门 + 修复循环
```

---

## ⑰ rag/store.py — Milvus 封装

**读什么**：`VectorStore` 类（:23）——`__init__(host, port)` → `client` 懒加载（:42）——**import 时不连接**（Milvus 没起也不崩）。

**核心设计**（:109 `search()`）：向 Milvus 发 search 请求 → 返回的 `hit["distance"]` 就是**原始 COSINE 分**，存进 doc dict 的 `"score"` 字段。这个原始分**后面用来做阈值判定**——记住这一点。

**复查问自己**：为什么 lazy client？（答案：builder 可能在没有 Milvus 的测试环境构造 pipeline——import 不崩是硬要求）

---

## ⑱ rag/embeder.py — embedding

**一个关键点**：`async def embed()`（:36）不是同步的——内部用 `asyncio.to_thread(self._embed_sync, texts)` 包装 DashScope 的同步 SDK 调用（:54）。这是 Phase 3 复审的修复——之前是同步函数，阻塞事件循环。

**空 api_key 的占位路径**（:36 附近）：返回 `_PLACEHOLDER_DIM` 维的零向量（:19）——让测试/无 key 环境不崩。

---

## ⑲ rag/retrievers.py — 双路融合（复用的核心）

**这文件是整个 RAG 的灵魂**——RAG-JMU 的融合逻辑照搬，但是**修了一个关键 bug**：

| | RAG-JMU（原版） | 本实现 |
|---|---|---|
| BM25 索引 | 每次查询重建（性能 bug） | **`__init__` 建一次**（:82-85），查询只打分（:120） |
| 融合 | min-max 归一化加权 | 同（0.8 向量 + 0.2 BM25，:23 `ALPHA`） |
| 返回 | 归一化融合分 | 返回 `(doc_dict, fusion_score)` 元组——**doc 里保留原始 COSINE 的 `score`** |

**关键区分**（必须理解）：
- `retrieve()` 返回的**第二个值 fusion_score** → 只用于**排序**
- doc dict 里的 `score` → **原始 COSINE** → 用于 **0.45 阈值判定**

**复查问自己**：阈值判定用的是哪个分？（答案：`qa.py` 里 `retrieved[0].get("score")` —— 原始 COSINE，不是 fusion_score）

---

## ⑳ rag/qa.py — 双短路 + citation 出站校验（最重要）

### 双短路（`assemble()` :36）

```python
if not retrieved:                       # 短路 1：空结果
    return self._fallback_result()      # → 人工审核模板
top1_score = retrieved[0].get("score", 0.0)   # 原始 COSINE
if top1_score < self.score_threshold:   # 短路 2：分数 < 0.45
    return self._fallback_result()      # → 人工审核模板
```

两个短路都**不调 LLM**——这是架构文档 §2-功能5 的硬要求"必须命中才出话术"。

### citation 出站校验（`verify_citations()` :72）

**正则**（:17）：`r"\[(script_\d{3}|script_fallback_\d{3})\]"` —— Phase 3 审查修复：原版 `\[([^\]]+)\]` 太宽，`[随便写]` 也匹配。现在**只认 script_NNN 格式**。

**校验逻辑**：LLM 输出里引用的 citation_id 必须在本轮检索到的 id 集合里（`valid_ids`）——不在的从文本里剔除。

**复查问自己**：如果 LLM 幻觉了一个 `[依据保单第3条]` 会怎样？（答案：正则不匹配 → 原样保留在文本里 → 合规闸门的语义裁判会处理它）

---

## ㉑ rag/factory.py + build.py — 装配与离线索引

**factory.py**（:70 `create_qa_pipeline(api_key)`）：把 embeder + store + retriever + assembler 的装配收敛到一个函数——`graph/builder.py` 和 `rag/build.py` 都调它（Phase 3 审查修复：之前两处各拼一遍）。

**build.py**（:26 `build_index()`）：离线索引——load JSON → embed → store。**防御**：`--force` 才允许覆盖已存在的 collection；不然拒绝（防 JMU "默认入口全量重建"的坑）。

---

## ㉒ tools/ 三个 mock 工具

| 工具 | 返回 | 失败注入 |
|------|------|---------|
| `calc_sv.py` | `{应退, 已交, 差额, 阶段}` | `_fail=True` 时抛错 |
| `get_docs.py` | 材料清单 list[str] | 同 |
| `policy_terms.py` | 条款要点 str | 同 |

三个都是 `@trace_span("tool.xxx")` 装饰——所以 span 树自动有 `tool.calc_sv` 等节点。

---

## ㉓ graph/nodes/fact_assembly.py — ④ 事实组装

**核心**（:41 `fact_assembly_node`）：

```python
sv_task = _try_calc_sv(...)      # 三个 _try_* 各自包 try/except
docs_task = _try_get_docs(...)   # → 失败返回降级常量
terms_task = _try_policy_terms(...)
await asyncio.gather(...)        # 并行三工具
```

**降级口径**（:19-37）——一个工具挂了，另外两个照常返回，**节点不崩**：
- calc_sv 失败 → `{"应退": "以核保为准", ...}`（不给数字）
- get_docs 失败 → 标准兜底清单
- policy_terms 失败 → 通用模板

**复审细节**：`insurance_type = state.get("insurance_type", "重疾")`（:60）——Phase 3 审查修复去掉了硬编码"重疾"→ 从 state 读（policy_check 通过时回填）。

---

## ㉔ graph/nodes/notice_generation.py — ⑤ 话术生成

**流程**（:27）：构造 query_ctx → 检索（`rag.search` span + `rag.rerank` 嵌套 span）→ `assembler.assemble()` → 若 fallback 直接返回（不调 LLM）→ 否则调 `gateway.generate(task_type="notice_generation")` → `verify_citations()` → 返回。

**⚠️ 复审修复点**（:67-72）：`with parent.child("rag.search") as rag_span:` **才能** `rag_span.child("rag.rerank")`——`SpanContext` 没有 `.child()`（只有 `Span` 有）。原代码 `search_span.child(...)` 在有 trace 时 AttributeError。

**复查问自己**：为什么 fallback 路径不调 LLM？（答案：双短路已经判定没合适模板 → 用了人工审核模板 → 调 LLM 只会增加成本和幻觉风险）

---

## ㉕ compliance/ — 规则层（确定性，不依赖模型）

### must_say.py — `check_must_say(text, items)`
返回**缺失**的 must-say 项列表。空列表 = 通过。`_fuzzy_match`（:36）处理措辞变体。

### forbidden_words.py — AC 自动机

| 部分 | 位置 | 说明 |
|------|------|------|
| Trie 构建 | :42 | 每字一个节点，终结节点累积 output |
| 失败链接 BFS | :51 | 标准 AC fail-link |
| `scan()` | :69 | 主扫描（前缀匹配） |
| 同音变体 | :95-106 | 独立 substring 扫描 —— 变体表在 `compliance_gate._HOMOPHONE_MAP` |

**为什么变体独立扫描**：AC 主表存的是违禁词（"套现/返佣/代理退保"）；同音变体（"退宝"←"退保"）是另一张表——两遍扫描结果合并。**注意 "退保" 本身不在违禁词表里**（正常业务词），只有变体拦。

---

## ㉖ graph/nodes/compliance_gate.py — ⑥ 三层闸门（最核心的安全组件）

**流程**（:56 `compliance_gate_node`）：

```
for attempt in range(MAX_REPAIR_ATTEMPTS + 1):    # 最多 1 次初检 + 2 次重写
    ① must_say 检查 (guard.must_say span)
    ② 违禁词 AC + 同音变体 (guard.forbidden span)
    ③ 语义裁判 (guard.semantic span)   ← 只在 ①② 都过时才跑
    通过 → return compliance_pass=True
    不通过 → _rewrite() 调 Gateway 重写 → 下一轮
耗尽 → SAFE_TEMPLATE + compliance_pass=False
```

**三个关键设计**：

1. **层 3 只在 ①② 通过后跑**（:100 `if gateway is not None and current_ok`）——省一次 LLM 调用
2. **语义裁判 fail-closed**（:151 `_guard_semantic`）—— Gateway 抛任何异常 → `return False`（按不合规处理）→ 重写 → 仍不过 → SAFE_TEMPLATE
3. **SAFE_TEMPLATE**（:45）——最保守兜底话术：不含任何数字、承诺、诱导

**复查问自己**：为什么三道闸门的顺序是 must-say → 违禁词 → 语义裁判？（答案：快到慢——规则先挡掉大多数，LLM 只处理规则漏网的）

---

## Phase 3 复查清单

```
□ store.py       — 能说出原始 COSINE 分存在 doc 的哪个字段
□ embeder.py     — 能解释为什么要 async（不阻塞事件循环）
□ retrievers.py  — 能说出 BM25 索引什么时候建（不是每次查询）
□ qa.py          — 能画出双短路的两个分支（空/低分）各自返回什么
□ qa.py          — 能说出 citation 正则只匹配什么格式
□ fact_assembly  — 能说出三个工具各失败时降级成什么
□ notice_gen     — 能解释 rag.search 和 rag.rerank 的嵌套关系
□ compliance_gate — 能背出 3 层闸门的顺序 + fail-closed 在哪
□ 端到端         — 能画出 ④→⑤→⑥ 的数据流（facts → prompt → notice_text）
```

---

# 第五部分 — Phase 4：⑦意愿确认 + ⑧发退保链接

> 文件：graph/nodes/confirm.py + send_link.py + tools/link_generator.py
> 状态：双轴审查 + 复审 + 2 个回归修复后（a2fc87d），341/341 绿

---

## 阅读顺序

```
㉗ graph/nodes/confirm.py    （10 分钟） ⑦ 一次确认≠二次施压
㉘ tools/link_generator.py   （10 分钟） mock 链接生成 + 幂等
㉙ graph/nodes/send_link.py  （15 分钟） ⑧ 两段式 + 重试 + 落败登记
```

---

## ㉗ graph/nodes/confirm.py — ⑦ 意愿确认

**固定话术**（:22）：`CONFIRM_PROMPT = "以上是退保的全部后果，您确认要办理退保吗？"`
- 测试显式禁止诱导词：`真的要退吗 / 建议再想想 / 不建议 / 劝你 / 请您三思…`（test_confirm.py）
- **不调 LLM**——固定文本零幻觉

**解析**（:67 `_parse_confirmation`）：**先扫取消词**（`不退了 / 算了 / 取消 / 再想想…`）→ 否则再看确认词 → 都不匹配 = 未确认（fail-closed）。

**同步留存**（:64-66）：`confirm_text: user_input` 直接在返回 dict 里——没有 `asyncio.create_task` 的 fire-and-forget。§第三十五条可回溯。

---

## ㉘ tools/link_generator.py — mock 链接生成

- `prepare(policy_no, serial_no)` → 确认单文本
- `commit(policy_no, serial_no)` → `{link, token, expires_at}`
- **幂等键**（:33）：`f"{policy_no}_{serial_no}"` —— 缓存命中直接返回同一链接
- **没有 submit 方法**——第三十二条：只发链接不代提交

---

## ㉙ graph/nodes/send_link.py — ⑧ 发退保链接

**入口守卫**（:79）：`if not state.get("user_confirmed"): return {}` —— 即使路由层被绕过也安全（双保险）。

**两段式**：

```python
confirmation_sheet = await link_generator.prepare(...)   # 无条件调用（复审修复）
result = await _commit_with_retry(...)                    # 重试 ≤3
result["confirmation_sheet"] = confirmation_sheet        # 无条件写入（复审修复）
```

**重试策略**（:44 `_is_retryable`）：只对**连接错误**和 **429** 重试——不重试超时（调优文档 §4.2）。
**3 次全败** → `needs_followup=True`（登记工单的占位标记——真实工单系统未接，已知债务）。

**⚠️ 复审修复**：`prepare()` 原来在 `if parent is not None:` 分支里（被 span 存在性 gate）——无 trace 时 prepare 根本不调。修复后无条件调用。`confirmation_sheet` 也进了 state（`graph/state.py` 新字段）。

---

## Phase 4 复查清单

```
□ confirm.py    — 能说出"一次确认≠二次施压"在代码里怎么落
□ confirm.py    — 能解释 _parse_confirmation 的顺序（先取消后确认）为什么
□ link_gen      — 能说出幂等键是什么
□ send_link     — 能说出重试只对什么错误生效（连接错/429）
□ send_link     — 能说出 3 次全败后 state 怎么标
□ e2e           — 能画出 ⑥→⑦→⑧→done 的完整路由
```

---

## 已知债务（Phase 3/4 遗留）

| 债务 | 状态 |
|------|------|
| 工单系统未接——needs_followup 只是 state 标记 | 真实工单 API 接入时做 |
| eval harness 50 条（mock 保证） | 扩 500 条时解决 |
| Milvus standalone / DashScope key 未配置（测试用 mock） | 部署时配真实值 |
