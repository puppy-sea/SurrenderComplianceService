"""Config Loader — TDD tests"""
import pytest
import json
from tests.conftest import TestSettings
from llm.config import load_providers, load_routing_rules, get_sensitive_tasks, SENSITIVITY_MAP
from llm.models import SensitivityLevel, RouteTarget, ProviderType


# ─── RED 1: load_providers() 解析 settings.providers JSON ───

def test_load_providers_parses_json():
    """load_providers() 从 settings.providers 解析 JSON，返回 dict"""
    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        providers=json.dumps({"openai-gpt4o": {"type": "cloud", "model": "gpt-4o"}})
    )
    try:
        result = load_providers()
        assert isinstance(result, dict)
        assert "openai-gpt4o" in result
        assert result["openai-gpt4o"]["type"] == "cloud"
        assert result["openai-gpt4o"]["model"] == "gpt-4o"
    finally:
        config_mod.settings = original


# ─── RED 2: load_routing_rules() 解析并按 priority ASC 排序 ───

def test_load_routing_rules_parses_and_sorts_by_priority():
    """load_routing_rules() 解析 settings.routing JSON，返回按 priority ASC 排序的 RouteTarget 列表"""
    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        routing=json.dumps({
            "notice_generation": [
                {"provider_name": "local-llama", "provider_type": "local", "model_name": "llama3", "priority": 2},
                {"provider_name": "openai-gpt4o", "provider_type": "cloud", "model_name": "gpt-4o", "priority": 1},
            ]
        })
    )
    try:
        result = load_routing_rules()
        assert "notice_generation" in result
        routes = result["notice_generation"]
        assert len(routes) == 2
        assert all(isinstance(r, RouteTarget) for r in routes)
        # 按 priority ASC 排序，priority=1 在前
        assert routes[0].priority == 1
        assert routes[1].priority == 2
        assert routes[0].provider_name == "openai-gpt4o"
        assert routes[1].provider_name == "local-llama"
    finally:
        config_mod.settings = original


# ─── RED 3: get_sensitive_tasks() 解析 settings.sensitive_tasks JSON ───

def test_get_sensitive_tasks_parses_json():
    """get_sensitive_tasks() 解析 settings.sensitive_tasks JSON，返回 task_type 列表"""
    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        sensitive_tasks=json.dumps(["notice_generation", "compliance_judge"])
    )
    try:
        result = get_sensitive_tasks()
        assert isinstance(result, list)
        assert "notice_generation" in result
        assert "compliance_judge" in result
        assert len(result) == 2
    finally:
        config_mod.settings = original


# ─── RED 4: SENSITIVITY_MAP 含正确的映射 ───

def test_sensitivity_map_has_correct_mappings():
    """SENSITIVITY_MAP 应为 task_type → SensitivityLevel 的映射"""
    assert isinstance(SENSITIVITY_MAP, dict)
    assert SENSITIVITY_MAP["notice_generation"] == SensitivityLevel.SENSITIVE
    assert SENSITIVITY_MAP["compliance_judge"] == SensitivityLevel.SENSITIVE
    assert SENSITIVITY_MAP["slot_fill"] == SensitivityLevel.MASKED


# ─── RED 5: 空 JSON 不报错 ───

def test_empty_json_does_not_error():
    """空 JSON '[]' 或 '{}' 不报错，返回空"""
    import llm.config as config_mod
    original = config_mod.settings
    config_mod.settings = TestSettings(
        providers="[]",
        routing="{}",
        sensitive_tasks="[]",
    )
    try:
        assert load_providers() == {}
        assert load_routing_rules() == {}
        assert get_sensitive_tasks() == []
    finally:
        config_mod.settings = original