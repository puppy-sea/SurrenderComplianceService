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