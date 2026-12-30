"""Router — TDD tests"""
import pytest
from llm.models import RouteTarget, ProviderType
from llm.router import RuleRouter


# ─── Test data ───

SAMPLE_RULES: dict[str, list[RouteTarget]] = {
    "intent": [
        RouteTarget(
            provider_name="openai-gpt4o",
            provider_type=ProviderType.CLOUD,
            model_name="gpt-4o",
            priority=1,
        ),
        RouteTarget(
            provider_name="local-llama",
            provider_type=ProviderType.LOCAL,
            model_name="llama3",
            priority=2,
        ),
    ],
    "slot_fill": [
        RouteTarget(
            provider_name="openai-gpt4o-mini",
            provider_type=ProviderType.CLOUD,
            model_name="gpt-4o-mini",
            priority=1,
        ),
    ],
}


# ─── RED 1: resolve 已知 task_type 返回正确的 RouteTarget 列表 ───


def test_resolve_known_task_type_returns_route_targets():
    """resolve('intent') 返回该 task_type 对应的 RouteTarget 列表"""
    router = RuleRouter(rules=SAMPLE_RULES)
    result = router.resolve("intent")
    assert isinstance(result, list)
    assert len(result) == 2
    assert all(isinstance(r, RouteTarget) for r in result)
    assert result[0].provider_name == "openai-gpt4o"
    assert result[1].provider_name == "local-llama"


def test_resolve_single_route_task_type():
    """resolve('slot_fill') 返回单个 RouteTarget 的列表"""
    router = RuleRouter(rules=SAMPLE_RULES)
    result = router.resolve("slot_fill")
    assert len(result) == 1
    assert result[0].provider_name == "openai-gpt4o-mini"


# ─── RED 2: resolve 未知 task_type 返回空列表 ───


def test_resolve_unknown_task_type_returns_empty_list():
    """resolve('unknown_task') 返回空列表 []"""
    router = RuleRouter(rules=SAMPLE_RULES)
    result = router.resolve("unknown_task")
    assert isinstance(result, list)
    assert len(result) == 0


def test_resolve_empty_rules_returns_empty_list():
    """空 rules 时 resolve 任何 task_type 都返回空列表"""
    router = RuleRouter(rules={})
    result = router.resolve("intent")
    assert result == []


# ─── RED 3: 返回的列表按 priority ASC 排序 ───


def test_routes_sorted_by_priority_asc():
    """返回的列表按 priority ASC 排序，priority=1 在前"""
    rules: dict[str, list[RouteTarget]] = {
        "notice_generation": [
            RouteTarget(
                provider_name="backup-provider",
                provider_type=ProviderType.LOCAL,
                model_name="backup-model",
                priority=3,
            ),
            RouteTarget(
                provider_name="primary-provider",
                provider_type=ProviderType.CLOUD,
                model_name="primary-model",
                priority=1,
            ),
            RouteTarget(
                provider_name="secondary-provider",
                provider_type=ProviderType.CLOUD,
                model_name="secondary-model",
                priority=2,
            ),
        ],
    }
    router = RuleRouter(rules=rules)
    result = router.resolve("notice_generation")
    priorities = [r.priority for r in result]
    assert priorities == sorted(priorities), f"expected sorted priorities, got {priorities}"
    assert priorities == [1, 2, 3]
    assert result[0].provider_name == "primary-provider"
    assert result[2].provider_name == "backup-provider"


# ─── RED 4: 默认构造函数自动调用 load_routing_rules() ───


def test_default_constructor_calls_load_routing_rules():
    """无参构造时自动调用 load_routing_rules() 加载规则"""
    import json
    import llm.config as config_mod
    from tests.conftest import TestSettings

    original = config_mod.settings
    config_mod.settings = TestSettings(
        routing=json.dumps({
            "intent": [
                {"provider_name": "test-provider", "provider_type": "cloud",
                 "model_name": "test-model", "priority": 1},
            ]
        })
    )
    try:
        router = RuleRouter()
        result = router.resolve("intent")
        assert len(result) == 1
        assert result[0].provider_name == "test-provider"
        assert result[0].provider_type == ProviderType.CLOUD
        assert result[0].model_name == "test-model"
    finally:
        config_mod.settings = original