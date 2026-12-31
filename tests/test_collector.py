"""JSONL 收集器 + Gateway 接入 — TDD tests

一个 turn 一行 JSONL；Gateway.generate 全程被 turn → gateway.generate 两层 span
包住，attrs 带 task_type / provider / model / latency_ms。
计划文档：docs/superpowers/plans/2026-12-31-span-tree.md Task 2。
所有 provider 都是 mock（AsyncMock），不做真实网络调用。
"""
import json
import logging
import time
from unittest.mock import AsyncMock

import pytest

from llm.gateway import LLMGateway
from llm.masker import PromptMasker
from llm.metering import MeteringStore
from llm.models import ChatResult, ProviderType, RouteTarget
from llm.provider import ProviderUnavailableError
from llm.router import RuleRouter
from middleware.collector import JsonlCollector
from middleware.span import finish_trace, start_trace


# ─── Test doubles & helpers（参照 tests/test_gateway.py）───


class FakeProvider:
    """Mock provider：health_check / generate 都是 AsyncMock。"""

    def __init__(self, healthy=True, generate_result=None, generate_error=None):
        self.health_check = AsyncMock(return_value=healthy)
        self.generate = AsyncMock(
            return_value=generate_result
            or ChatResult(
                text="ok", model="test-model", provider="test",
                finish_reason="stop", latency_ms=1.0, usage={},
            )
        )
        if generate_error is not None:
            self.generate = AsyncMock(side_effect=generate_error)


def cloud_target(provider_name, model_name="test-model", priority=1):
    return RouteTarget(
        provider_name=provider_name,
        provider_type=ProviderType.CLOUD,
        model_name=model_name,
        priority=priority,
    )


def make_gateway(rules, providers, collector=None) -> LLMGateway:
    router = RuleRouter(rules=rules)
    return LLMGateway(router, PromptMasker(), providers, MeteringStore(),
                      collector=collector)


def read_one_line(path):
    """读 JSONL：恰好一行，返回解析后的 dict。"""
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1, f"expected exactly 1 JSONL line, got {len(lines)}"
    return json.loads(lines[0])


def blocked_path(tmp_path):
    """构造"写不进去"的路径：父路径是个普通文件 → mkdir 失败（模拟磁盘满/权限）。

    collector 的旁路保证（P0-2）：任何 I/O 故障只告警，绝不抛给调用方。
    """
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    return blocker / "spans.jsonl"


# ─── RED 1: 一个 turn 一行 JSONL ───


def test_collector_writes_one_jsonl_line_per_trace(tmp_path):
    """一个 turn 一行 JSONL，能被 json.loads 解析"""
    path = tmp_path / "spans.jsonl"
    root = start_trace("t-collect")
    with root.child("intent"):
        time.sleep(0.005)
    JsonlCollector(path).write(root)
    line = path.read_text(encoding="utf-8").strip().splitlines()[0]
    data = json.loads(line)
    assert data["trace_id"] == "t-collect"
    assert data["children"][0]["name"] == "intent"  # P0-4：子树在 children
    assert "wall_ts" in data
    finish_trace(root)  # 清理：不泄漏全局 contextvar（P0-1 精确复位后泄漏可见）


def test_collector_line_carries_root_error_and_attrs(tmp_path):
    """P0-4：根也走 to_dict——行级带 error/attrs/子树，消除 total_ms 双命名"""
    path = tmp_path / "spans.jsonl"
    root = start_trace("t-row")
    root.attr(intent="claim")
    with root.child("step"):
        pass
    JsonlCollector(path).write(root)
    data = read_one_line(path)
    assert data["name"] == "turn"
    assert data["error"] is False          # 行级 error（旧格式丢根的 error）
    assert data["attrs"] == {"intent": "claim"}  # 行级 attrs（旧格式丢根的 attrs）
    assert data["duration_ms"] > 0         # 统一命名：不再是 total_ms
    assert "total_ms" not in data and "spans" not in data
    assert data["children"][0]["name"] == "step"
    finish_trace(root)  # 清理：不泄漏全局 contextvar


# ─── RED 2: Gateway.generate 产出 span 树 ───


@pytest.mark.asyncio
async def test_gateway_generate_produces_span_tree(tmp_path):
    """Gateway.generate 全程被 turn→gateway 两层 span 包住，attrs 带 provider"""
    expected = ChatResult(
        text="您好，请问有什么可以帮您？", model="gpt-4o", provider="openai",
        finish_reason="stop", latency_ms=12.5, usage={},
    )
    provider = FakeProvider(generate_result=expected)
    path = tmp_path / "spans.jsonl"
    gateway = make_gateway(
        {"intent": [cloud_target("openai", model_name="gpt-4o")]},
        {"openai": provider},
        collector=JsonlCollector(path),
    )

    result = await gateway.generate(prompt="hi", task_type="intent", trace_id="t-gw")

    assert result is expected
    data = read_one_line(path)
    assert data["trace_id"] == "t-gw"
    assert data["name"] == "turn"                       # 根 span：turn
    assert data["duration_ms"] > 0                      # P0-4：统一 duration_ms
    assert data["error"] is False                       # P0-4：行级 error
    assert data["attrs"] == {}                          # P0-4：行级 attrs
    gw = data["children"][0]
    assert gw["name"] == "gateway.generate"             # 第二层：gateway.generate
    assert gw["attrs"]["provider"] == "openai"
    assert gw["attrs"]["task_type"] == "intent"
    assert gw["attrs"]["model"] == "gpt-4o"
    assert "latency_ms" in gw["attrs"]
    assert gw["error"] is False
    assert gw["duration_ms"] > 0


# ─── RED 3: finish_trace(span, out_path) 组合用法 ───


def test_finish_trace_writes_jsonl_line_via_out_path(tmp_path):
    """finish_trace 的 out_path 参数接真实文件路径：与 collector 同一落盘格式"""
    path = tmp_path / "spans.jsonl"
    root = start_trace("t-out")
    with root.child("step"):
        pass
    finish_trace(root, out_path=path)
    data = read_one_line(path)
    assert data["trace_id"] == "t-out"
    assert data["children"][0]["name"] == "step"
    assert data["duration_ms"] >= 0
    assert "wall_ts" in data


# ─── RED 4: collector=None 不落盘（现有测试不受影响）───


@pytest.mark.asyncio
async def test_gateway_without_collector_writes_nothing(tmp_path, monkeypatch):
    """不注入 collector（默认 None）→ generate 照常工作，目录里不出现任何文件"""
    monkeypatch.chdir(tmp_path)
    provider = FakeProvider()
    gateway = make_gateway({"intent": [cloud_target("cloud-fast")]},
                           {"cloud-fast": provider})

    result = await gateway.generate("你好", "intent")

    assert result.text == "ok"
    assert list(tmp_path.iterdir()) == []  # 不落盘


# ─── RED 5: 全部候选失败走兜底 → span 仍落盘，attrs.provider=="fallback" ───


@pytest.mark.asyncio
async def test_gateway_fallback_span_records_fallback_provider(tmp_path):
    """兜底是正常返回（不是异常）：span 落盘、不标 error，attrs.provider=="fallback" """
    provider = FakeProvider(generate_error=ProviderUnavailableError("primary is down"))
    path = tmp_path / "spans.jsonl"
    gateway = make_gateway(
        {"intent": [cloud_target("primary", priority=1)]},
        {"primary": provider},
        collector=JsonlCollector(path),
    )

    result = await gateway.generate("你好", "intent", trace_id="t-fb")

    assert result.provider == "fallback"
    data = read_one_line(path)
    gw = data["children"][0]
    assert gw["name"] == "gateway.generate"
    assert gw["attrs"]["provider"] == "fallback"
    assert gw["attrs"]["task_type"] == "intent"
    assert gw["error"] is False


# ─── RED 6: 程序 bug 异常 → span 仍落盘（error=True），异常不吞 ───


@pytest.mark.asyncio
async def test_gateway_exception_path_still_writes_error_span(tmp_path):
    """非 ProviderError 的异常（程序 bug）照常抛出，但 span 在 finally 里仍落盘，
    且 gateway.generate 标 error=True —— 观测不因异常丢 turn"""
    provider = FakeProvider(generate_error=RuntimeError("program bug"))
    path = tmp_path / "spans.jsonl"
    gateway = make_gateway(
        {"intent": [cloud_target("primary", priority=1)]},
        {"primary": provider},
        collector=JsonlCollector(path),
    )

    with pytest.raises(RuntimeError):
        await gateway.generate("你好", "intent", trace_id="t-err")

    data = read_one_line(path)
    assert data["trace_id"] == "t-err"
    gw = data["children"][0]
    assert gw["name"] == "gateway.generate"
    assert gw["error"] is True


# ─── P0-2: JSONL 写失败不吞业务异常 ───


def test_collector_write_failure_swallowed_and_logged(tmp_path, caplog):
    """写失败（磁盘满/权限/路径冲突）：write 不抛，logger.warning 告警——旁路永不 raise"""
    caplog.set_level(logging.WARNING, logger="middleware.collector")
    path = blocked_path(tmp_path)
    root = start_trace("t-io")
    with root.child("step"):
        pass

    JsonlCollector(path).write(root)  # 旧代码：FileExistsError 直接抛出
    finish_trace(root)  # 清理：不泄漏全局 contextvar

    assert "write failed" in caplog.text
    assert not path.exists()  # 确实没写进去（失败是真实的）


@pytest.mark.asyncio
async def test_gateway_generate_ok_when_jsonl_write_fails(tmp_path, caplog):
    """写失败时 generate 正常返回：观测旁路故障不改变业务行为"""
    caplog.set_level(logging.WARNING, logger="middleware.collector")
    provider = FakeProvider()
    gateway = make_gateway(
        {"intent": [cloud_target("primary", priority=1)]},
        {"primary": provider},
        collector=JsonlCollector(blocked_path(tmp_path)),
    )

    result = await gateway.generate("你好", "intent", trace_id="t-io-ok")

    assert result.text == "ok"  # 旧代码：finally 里 write 抛 FileExistsError
    assert "write failed" in caplog.text


@pytest.mark.asyncio
async def test_gateway_business_exception_survives_jsonl_write_failure(tmp_path, caplog):
    """程序 bug 异常 + 写失败并存：业务异常原样传播，不被旁路 I/O 异常顶替"""
    caplog.set_level(logging.WARNING, logger="middleware.collector")
    provider = FakeProvider(generate_error=RuntimeError("program bug"))
    gateway = make_gateway(
        {"intent": [cloud_target("primary", priority=1)]},
        {"primary": provider},
        collector=JsonlCollector(blocked_path(tmp_path)),
    )

    with pytest.raises(RuntimeError, match="program bug"):
        await gateway.generate("你好", "intent", trace_id="t-io-err")

    assert "write failed" in caplog.text  # 旁路失败有告警，但不改业务结果
