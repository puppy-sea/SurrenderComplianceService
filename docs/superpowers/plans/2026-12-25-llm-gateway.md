# LLM Gateway Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建 LLM Gateway——系统中所有 LLM 调用的唯一入口，支持四层抽象（路由、脱敏、adapter、主备）

**Architecture:** 纯手写 Gateway，不依赖 LangChain。业务代码只调用 `await gateway.generate(prompt, task_type="notice_generation")`，Gateway 内部负责路由、脱敏、适配不同厂商 API、健康检查+主备切换

**Tech Stack:** Python 3.11+, httpx (async HTTP), Pydantic v2, Redis (健康检查缓存)

**Spec:** 已在对话中获批的设计 v1——四层抽象：① task_type × sensitivity 路由 ② 云端脱敏/本地不脱敏 ③ OpenAI/Anthropic/vLLM adapter 统一输出 ChatResult ④ priority 主备切换 + 健康检查

**Source files base:** `D:\面试\AI应用开发\SurrenderComplianceService\`

---

## Global Constraints

- Python >= 3.11
- 不依赖 LangChain（纯 httpx + Pydantic）
- 只用 pyproject.toml 已有的依赖，不加新包（httpx 是 FastAPI 的传递依赖，已可用）
- 所有 LLM API key 从环境变量读取，不硬编码
- 脱敏规则：本地 provider → 不脱敏，云端 provider → 按 sensitivity_level 掩码金额/证件号/手机号

---

## Review Focus

1. Gateway 收到空 prompt → 应该抛出 `ValueError`，而不是把空 prompt 发给 LLM
2. 三个 provider 全挂 → `gateway.generate()` 应该返回 `FALLBACK_RESPONSE[task_type]` 而不是抛异常
3. 云端 provider 调用时 prompt 含金额 `12350 元` → 脱敏后应变为 `[amount_1] 元`
4. 本地 provider 调用时同样 prompt → 不应脱敏，金额保持原文
5. 健康检查缓存未过期（5s 内）→ 不应再发 HTTP 请求检查
6. provider 收到 HTTP 429 → 应返回 `RETRYABLE` 错误标记，由上层 Gateway 决定重试策略
7. provider 收到 HTTP 401/403 → 不应重试，应抛 `FatalProviderError`
8. provider 收到 HTTP 500+ 或连接超时 → 应返回 `ProviderUnavailableError`
9. provider 收到空 choices/content 数组 → 不应 IndexError，应抛 `MalformedResponseError`
10. httpx.AsyncClient 必须设 timeout（连接 10s + 读取 30s）
11. concurrent 调用 provider 时，同一个 AsyncClient 实例必须安全（httpx 已保证，spec 要写明确）
12. `generate()` 的 latency_ms 必须覆盖从发请求到完整响应的 wall-clock 时间，不含重试

---

### Task 1: Pydantic Data Models

**Files:**
- Create: `llm/models.py`

**Interfaces:**
- Produces:
  - `class SensitivityLevel(str, Enum)` — NONE, MASKED, SENSITIVE
  - `class ProviderType(str, Enum)` — CLOUD, LOCAL
  - `@dataclass class ChatResult` — text: str, usage: dict, model: str, provider: str, finish_reason: str, latency_ms: float
  - `@dataclass class RouteTarget` — provider_name: str, provider_type: ProviderType, model_name: str, config: dict, priority: int

- [ ] **Step 1: 在 `llm/models.py` 中创建上述 4 个类型**

```python
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

class SensitivityLevel(str, Enum):
    NONE = "none"
    MASKED = "masked"
    SENSITIVE = "sensitive"

class ProviderType(str, Enum):
    CLOUD = "cloud"
    LOCAL = "local"

@dataclass
class RouteTarget:
    provider_name: str
    provider_type: ProviderType
    model_name: str
    config: dict = field(default_factory=dict)
    priority: int = 1

@dataclass
class ChatResult:
    text: str
    usage: dict = field(default_factory=dict)
    model: str = ""
    provider: str = ""
    finish_reason: str = ""
    latency_ms: float = 0.0
    retry_count: int = 0
```

- [ ] **Step 2: 运行 Python 验证导入**

```bash
cd "D:/面试/AI应用开发/SurrenderComplianceService" && python -c "from llm.models import SensitivityLevel, ProviderType, RouteTarget, ChatResult; r = RouteTarget('test', ProviderType.CLOUD, 'gpt-4o'); print(r); c = ChatResult('hello'); print(c)"
```

- [ ] **Step 3: Commit**

```bash
git add llm/models.py llm/__init__.py
git commit -m "add LLM Gateway data models — SensitivityLevel, ProviderType, RouteTarget, ChatResult"
```

---

### Task 2: Provider Adapter Interface + OpenAI Adapter

**Files:**
- Create: `llm/provider.py`

**Interfaces:**
- Consumes: `ChatResult` from Task 1, `RouteTarget` from Task 1
- Produces:
  - `class LLMProvider(ABC)` — `async generate(prompt: str, model: str, **kwargs) -> ChatResult`, `async health_check() -> bool`
  - `class OpenAIProvider(LLMProvider)` — 用 httpx 调 OpenAI chat completions API

- [ ] **Step 1: 写出抽象 `LLMProvider` 和 `OpenAIProvider`**

关键：`generate()` 必须处理 `finish_reason`、`usage`（prompt_tokens + completion_tokens）、`latency_ms`

- [ ] **Step 2: 写一个脚本来验证**

```bash
python -c "
import asyncio
from llm.provider import OpenAIProvider
p = OpenAIProvider(api_key='test', base_url='https://api.openai.com/v1')
print(p)
print('Provider created ok')
"
```

- [ ] **Step 3: Commit**

---

### Task 3: Anthropic Adapter

**Files:**
- Modify: `llm/provider.py`

**Interfaces:**
- Produces: `class AnthropicProvider(LLMProvider)` — 调 Anthropic Messages API

- [ ] **Step 1: 添加 `AnthropicProvider`**

Anthropic Messages API 和 OpenAI Chat Completions API 格式不同——需要 adapter 做翻译

- [ ] **Step 2: 验证**

```bash
python -c "from llm.provider import AnthropicProvider; p = AnthropicProvider(api_key='test'); print('OK')"
```

- [ ] **Step 3: Commit**

---

### Task 4: Prompt Masker (脱敏层)

**Files:**
- Create: `llm/masker.py`

**Interfaces:**
- Consumes: `SensitivityLevel` from Task 1
- Produces:
  - `class PromptMasker` — `apply(prompt: str, level: SensitivityLevel) -> str`
  - 脱敏规则：SENSITIVE → 金额替换为 `[amount_N]`，证件号掩码 `1101****1234`；MASKED → 只掩码证件号和手机号；NONE → 原样返回

- [ ] **Step 1: 实现 `PromptMasker`**

金额匹配用正则：`\d+\.?\d*\s*元`  
证件号匹配：`\d{15,18}`  

- [ ] **Step 2: 写测试验证**

```bash
python -c "
from llm.masker import PromptMasker
from llm.models import SensitivityLevel
m = PromptMasker()
assert '12350 元' not in m.apply('应退 12350 元', SensitivityLevel.SENSITIVE)
assert '[amount' in m.apply('应退 12350 元', SensitivityLevel.SENSITIVE)
print('Masker tests passed')
"
```

- [ ] **Step 3: Commit**

---

### Task 5: Router (路由决策层)

**Files:**
- Create: `llm/router.py`

**Interfaces:**
- Consumes: `RouteTarget`, `SensitivityLevel`, `ProviderType` from Task 1
- Produces:
  - `class RuleRouter` — `resolve(task_type: str) -> list[RouteTarget]`（按 priority 排序）

- [ ] **Step 1: 实现 `RuleRouter`**

从配置字典加载路由规则，`resolve()` 返回该 task_type 的所有路由（按 priority ASC）

- [ ] **Step 2: 验证**

```bash
python -c "
from llm.router import RuleRouter
from llm.config import load_routing_rules
r = RuleRouter(load_routing_rules())
targets = r.resolve('intent')
assert len(targets) == 1
assert targets[0].provider_name == 'openai'
print('Router OK')
"
```

- [ ] **Step 3: Commit**

---

### Task 6: Config Loader

**Files:**
- Create: `llm/config.py`
- Modify: `settings.py`

**Interfaces:**
- Produces:
  - `def load_providers() -> dict[str, dict]` — 从 settings 读取 providers 配置
  - `def load_routing_rules() -> dict[str, list]` — 从 settings 读取 routing 配置
  - `def get_sensitive_tasks() -> list[str]`
  - `SENSITIVITY_MAP: dict[str, SensitivityLevel]` — task_type → sensitivity

- [ ] **Step 1: 扩展 `settings.py` 加 providers 和 routing 字段**

```python
providers: str = "[]"  # JSON 字符串
routing: str = "{}"    # JSON 字符串
sensitive_tasks: str = "[]"
```

- [ ] **Step 2: 实现 `llm/config.py`**

- [ ] **Step 3: 验证**

```bash
python -c "from llm.config import load_providers, load_routing_rules; print(load_routing_rules()); print('Config OK')"
```

- [ ] **Step 4: Commit**

---

### Task 7: Metering (计量层)

**Files:**
- Create: `llm/metering.py`

**Interfaces:**
- Consumes: `ChatResult` from Task 1
- Produces:
  - `@dataclass class LLMCallRecord` — 8 个必须字段：trace_id, task_type, model_name, provider, prompt_tokens, completion_tokens, cost_fen, timestamp
  - `class MeteringStore` — `record(call: LLMCallRecord) -> None`（当前版本 print 到 stdout 即可，不落 Redis）

- [ ] **Step 1: 实现计量记录**

```python
@dataclass
class LLMCallRecord:
    trace_id: str
    task_type: str
    model_name: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    cost_fen: int  # 分
    timestamp: float
    retry_count: int = 0
    latency_ms: float = 0.0
    finish_reason: str = ""
```

- [ ] **Step 2: 验证记录创建**

```bash
python -c "from llm.metering import LLMCallRecord; import time; r = LLMCallRecord('trace_1','intent','gpt-4o','openai',100,50,1,int(time.time())); print(r)"
```

- [ ] **Step 3: Commit**

---

### Task 8: LLM Gateway (主入口 + 主备切换)

**Files:**
- Create: `llm/gateway.py`
- Modify: `llm/__init__.py` (导出 gateway)

**Interfaces:**
- Consumes: all previous tasks
- Produces:
  - `class LLMGateway` — `async generate(prompt: str, task_type: str) -> ChatResult`
  - `FALLBACK_RESPONSE: dict[str, str]` — 所有 provider 全挂时的兜底文本

- [ ] **Step 1: 实现 `LLMGateway`**

四层串联：
1. `router.resolve(task_type)` → 拿到 priority 排序的 targets
2. 按 priority 遍历，对每个 target：`health_check()` → `masker.apply()` → `provider.generate()`
3. 成功 → 记 metering → 返回
4. 失败 → 下一个 priority。全挂 → 返回 FALLBACK_RESPONSE

- [ ] **Step 2: 验证端到端（不调真实 API）**

```bash
python -c "
import asyncio
from llm.gateway import LLMGateway, FALLBACK_RESPONSE
# 所有 provider 都不可用时，应返回兜底响应
print('Fallback for notice_generation:', FALLBACK_RESPONSE.get('notice_generation', 'N/A'))
print('Gateway import OK')
"
```

- [ ] **Step 3: Commit**

---

### Task 9: Integration Test + Wiring

**Files:**
- Create: `tests/test_llm_gateway.py`

- [ ] **Step 1: 写集成测试**

Mock httpx 响应，测试：
- `gateway.generate("hi", "intent")` → provider 收到 `"hi"`，返回 mock 的 ChatResult
- NONE sensitivity 不触发脱敏
- 主 provider 不可用时自动切备
- 全挂时返回 FALLBACK_RESPONSE
- 空 prompt 抛 ValueError

- [ ] **Step 2: 跑测试**

```bash
pytest tests/test_llm_gateway.py -v
```

- [ ] **Step 3: Commit**