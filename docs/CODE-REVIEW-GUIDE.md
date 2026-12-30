# 代码审查完整指南

> 基于 SurrenderComplianceService 实战经验  
> 目标：你能独立完成一次完整的 AI 代码审查，并写出支撑审查的 spec  
> 日期：2026-12-30

---

## 一、审查流程总览

```
┌─────────────────────────────────────────────────────────────┐
│ 第 1 步：准备工作                                            │
│   ├─ git init + 初始 commit（审查基线）                       │
│   ├─ 写 spec 文件（design doc / plan）                       │
│   └─ 确认代码规范清单（项目自己的 或 Fowler 12 条）            │
├─────────────────────────────────────────────────────────────┤
│ 第 2 步：触发审查                                            │
│   ├─ 在 Claude Code 中：/mattpocock-skills:code-review       │
│   └─ 指定基线：/mattpocock-skills:code-review dee42b9        │
├─────────────────────────────────────────────────────────────┤
│ 第 3 步：AI 自动执行（你不需要操作）                           │
│   ├─ Standards Agent：读 diff → 对照代码规范 → 逐条报告        │
│   └─ Spec Agent：读 spec → 对照代码 → "遗漏/多余/写错"         │
├─────────────────────────────────────────────────────────────┤
│ 第 4 步：你判报告                                            │
│   ├─ 哪些必须修（P0）→ 修完再合并                             │
│   ├─ 哪些建议修（P1）→ 下个 PR 修                            │
│   └─ 哪些可以放（P2）→ 记下来，不阻塞                         │
├─────────────────────────────────────────────────────────────┤
│ 第 5 步：修 → 再审                                           │
│   ├─ 修 P0 问题 → 新 commit                                  │
│   └─ 重新跑审查，确认 P0 清除                                 │
└─────────────────────────────────────────────────────────────┘
```

### 每步你需要做什么

| 步骤 | 你做什么 | AI 做什么 |
|------|---------|---------|
| 1. 准备 | 写 spec、初始化 git、确认规范清单 | 无 |
| 2. 触发 | 敲一行命令，指定 commit hash | 无 |
| 3. 执行 | 等着 | 并行开两个 Agent，读代码、对照清单、写报告 |
| 4. 判报告 | 读报告，标 P0/P1/P2 | 无 |
| 5. 修+再审 | 修 P0，新 commit，再敲一次审查命令 | 重新审查新 diff |

---

## 二、Spec 文件编写指南

### 2.1 什么是 spec

Spec 是一份"什么叫做完"的合同。AI 拿着它逐条核对代码——**spec 里写了什么，AI 就查什么。spec 里没写的，AI 不会帮你发现。**

### 2.2 Spec 必须覆盖的 8 个维度

| # | 维度 | 写什么 | 不写会漏什么 |
|---|------|--------|------------|
| 1 | **接口签名** | 函数名、参数类型、返回类型、依赖关系 | 签名不对——最基础的错误 |
| 2 | **正常行为** | 给定合法输入 → 预期输出是什么 | 逻辑实现错了 |
| 3 | **异常行为** | 每种非法输入/错误码 → 预期异常类型或降级动作 | **最常见的生产事故来源** |
| 4 | **边界条件** | 空值、零值、极大值、Unicode、超长输入 | 边缘 case 崩了 |
| 5 | **性能约束** | 超时上限、延迟预算、重试次数、缓存 TTL | 能跑但慢了 10 倍 |
| 6 | **副作用** | 哪些操作有外部影响、幂等性要求、回滚策略 | 重复发链接、确认记录丢了 |
| 7 | **状态约束** | 哪些操作有顺序依赖、哪些不能并发 | 并发下数据错乱 |
| 8 | **安全约束** | 哪些数据不能进日志、API key 存储方式、脱敏规则 | 敏感数据泄露 |

### 2.3 每个维度的写法示例

#### 维度 1：接口签名

```markdown
**函数**: `async def generate(self, prompt: str, model: str) -> ChatResult`
**依赖**: ChatResult 从 `llm.models` 导入
```

#### 维度 2：正常行为

```markdown
给定 prompt="你好", model="gpt-4o" 
→ 返回 ChatResult(text="...回复...", model="gpt-4o", finish_reason="stop", latency_ms>0)
```

#### 维度 3：异常行为（最容易被漏掉）

```markdown
- HTTP 429 (Rate Limit)   → 返回 RETRYABLE 标记，不抛异常
- HTTP 401/403 (Auth)     → 抛出 FatalProviderError，不重试
- HTTP 500+ (Server Err)  → 返回 ProviderUnavailableError
- 响应 JSON 解析失败       → 抛出 MalformedResponseError
- 响应 choices/content 为空 → 抛出 MalformedResponseError（不是 IndexError）
- 网络连接超时              → 返回 ProviderUnavailableError
- 读取超时                  → 返回 ProviderUnavailableError
```

#### 维度 4：边界条件

```markdown
- 空字符串 prompt → 抛出 ValueError
- prompt 只含空格 → 按正常处理或抛出 ValueError
- prompt 长度 > 模型 context window → 截断或抛出
- model 参数为空字符串 → 抛出 ValueError
```

#### 维度 5：性能约束

```markdown
- httpx 连接超时: 10s
- httpx 读取超时: 30s
- health_check 结果缓存: 5s TTL
- generate() latency_ms: 从发请求到完整响应的 wall-clock 时间
```

#### 维度 6：副作用

```markdown
- MeteringStore.record(): 幂等否？每条 LLMCallRecord 独立，重复调用无害
- provider 本身无副作用——只读 HTTP 调用
```

#### 维度 7：状态约束

```markdown
- OpenAIProvider 和 AnthropicProvider 各自持有独立的 httpx.AsyncClient
- 同一个 provider 实例的 generate() 可以被并发调用（httpx 保证）
- health_check() 可以和 generate() 并发调用
```

#### 维度 8：安全约束

```markdown
- api_key 从环境变量读取，不硬编码
- api_key 不出现在日志/print/metering 输出中
- 脱敏级别 SENSITIVE 时，prompt 中的金额必须替换为占位符
```

### 2.4 写 spec 的自检清单

写完后逐条过：

```
□ 每个函数——签名写了吗？
□ 每个输入——非法值的行为写了吗？
□ 每个 HTTP 状态码——各自怎么处理写了吗？
□ 每个超时——设了多少写了吗？
□ 每个副作用——幂等性写了吗？
□ 每个并发——安全吗？
□ 每个 sensitive 字段——进不进日志写了吗？
□ 每行"必须"的东西——是可验证的吗？（"代码应该优雅" 不可验证，不算）
```

---

## 三、代码规范清单

### 3.1 你用的是什么

`mattpocock-skills:code-review` 的 Standards 轴自动附带 **Fowler 12 条代码坏味**（来自《重构》第 3 章）。这是所有项目的基线。

如果你的项目有自己的 `CODING_STANDARDS.md` 或 `CONTRIBUTING.md`，Agent 会自动找到并叠加使用。

### 3.2 Fowler 12 条完整清单

| # | 坏味 | 一句话判断 | 怎么修 |
|---|------|----------|--------|
| 1 | **Mysterious Name** | 名字说不清它做什么 | 改名 |
| 2 | **Duplicated Code** | 同一段逻辑出现两次 | 抽公共函数/方法 |
| 3 | **Long Method** | 方法太长 | 拆小方法 |
| 4 | **Long Parameter List** | 参数超过 3-4 个 | 打包成对象 |
| 5 | **Divergent Change** | 一个文件因为不同原因被改 | 按职责拆文件 |
| 6 | **Shotgun Surgery** | 一个改动要改很多文件 | 把常一起改的放一起 |
| 7 | **Feature Envy** | 方法频繁访问另一个对象的数据 | 把方法搬到那个对象上 |
| 8 | **Data Clumps** | 同一组字段总是结伴出现 | 打包成一个类型 |
| 9 | **Primitive Obsession** | 用 string/int/dict 代替专用类型 | 建一个小类型 |
| 10 | **Repeated Switches** | 同一个 switch/if 链出现多次 | 用多态替代 |
| 11 | **Message Chains** | `a.b().c().d()` 链式调用 | 隐藏中间步骤 |
| 12 | **Speculative Generality** | 为"未来可能需要"加的抽象 | 删掉，等真需要时再加 |

### 3.3 如果你的项目想加自己的规范

在项目根目录新建 `CODING_STANDARDS.md`：

```markdown
# Coding Standards

## Python
- 所有异步函数用 `async def`，不用 `asyncio.coroutine`
- 禁止 `except Exception: pass`
- 日志用 `logging` 模块，不用 `print()`
- 超过 3 个相同入参 → 用 dataclass 封装

## 测试
- 测试文件按模块分：`test_provider.py`、`test_masker.py`
- 不 patch 私有属性（`_client`）
```

Agent 会先读这份文件，再在自己审查时引用。

---

## 四、实际操作：用你的项目走一遍

### 第 1 步：准备好 git 基线

```bash
cd "D:\面试\AI应用开发\SurrenderComplianceService"
git log --oneline          # 记下当前最新 commit hash
# 输出: dee42b9 initial commit: ...
```

### 第 2 步：触发审查

在 Claude Code 中：

```
/mattpocock-skills:code-review dee42b9
```

AI 会自动：
1. `git diff dee42b9..HEAD` 拿到变更
2. 找到 `docs/superpowers/plans/2026-12-25-llm-gateway.md` 作为 spec
3. 找到 Fowler 12 条作为规范清单
4. 并行开两个 Agent
5. 2-5 分钟后输出报告

### 第 3 步：判报告

输出类似：

```
## Standards — 23 条发现
  important x 16, nit x 7

## Spec — 15 条发现
  important x 9, nit x 6
```

你的工作不是修 38 条——是标优先级：

| 优先级 | 什么样的 | 例子 |
|--------|---------|------|
| P0 现在就修 | 会导致生产故障或逻辑错误 | `ChatResult.provider` 没填、没有 try/except、httpx 没关 |
| P1 下个 PR 修 | 代码质量问题但不影响功能 | 重复代码、测试拆文件 |
| P2 记下来 | 有道理但现在不值得 | 空 `__init__.py`、`import time as _time` |

### 第 4 步：修 P0 → 新 commit → 再审

```bash
git add -A && git commit -m "fix: P0 review findings"
/mattpocock-skills:code-review dee42b9     # 重新审查
```

---

## 五、审查之外的测试（你问的 HTTP/压力测试）

code-review 只查代码质量和需求对齐，**不查性能和真实网络行为**。这两个需要另外的工具：

### 集成测试（真实 HTTP 调用）

```python
# tests/test_integration.py
@pytest.mark.integration  # 标记为集成测试，CI 中可选跑
@pytest.mark.asyncio
async def test_openai_generate_real():
    """需要真实 API key——CI 中用 secret"""
    import os
    p = OpenAIProvider(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url="https://api.openai.com/v1"
    )
    result = await p.generate(prompt="Hello", model="gpt-4o-mini")
    assert len(result.text) > 0
    assert result.finish_reason == "stop"
```

### 压力测试

```bash
# 先启动服务
uvicorn main:app --host 0.0.0.0 --port 8000

# oha 压测
oha -n 200 -c 50 http://localhost:8000/api/v1/health
```

### 和 code-review 的关系

```
code-review      → 查代码逻辑（写得对不对、好不好）
集成测试         → 查真实环境行为（API 真的能调通吗）
压力测试         → 查容量边界（多少并发会崩）
```

三者互补，不是替代。code-review 最快最便宜（2 分钟，0 成本），但测不出"API 真的返回 429 时你的重试逻辑生效了吗"。

---

## 六、一句话总结

> **审查质量 = Spec 的覆盖度 × 规范清单的准确度。Spec 漏了一道异常路径 = 审查永远发现不了那个 bug。写 spec 时花在"异常行为"上的每一分钟，都是上线后省下的每一小时。**