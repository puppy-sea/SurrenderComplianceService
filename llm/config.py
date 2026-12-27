"""LLM Gateway 配置加载层 — 从 settings 解析 provider/routing/sensitivity 配置"""

import json

from llm.models import SensitivityLevel, ProviderType, RouteTarget
from settings import settings

# ── task_type → SensitivityLevel ──
SENSITIVITY_MAP: dict[str, SensitivityLevel] = {
    "notice_generation": SensitivityLevel.SENSITIVE,
    "compliance_judge": SensitivityLevel.SENSITIVE,
    "slot_fill": SensitivityLevel.MASKED,
}


def load_providers() -> dict:
    """从 settings.providers 解析 JSON，返回 provider 定义 dict"""
    raw = settings.providers
    if not raw or raw.strip() == "":
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        return {}
    return data


def load_routing_rules() -> dict[str, list[RouteTarget]]:
    """从 settings.routing 解析 JSON，每个 task_type 返回按 priority ASC 排序的 RouteTarget 列表"""
    raw = settings.routing
    if not raw or raw.strip() == "":
        return {}
    data = json.loads(raw)
    result: dict[str, list[RouteTarget]] = {}
    for task_type, routes in data.items():
        parsed = [
            RouteTarget(
                provider_name=r["provider_name"],
                provider_type=ProviderType(r["provider_type"]),
                model_name=r["model_name"],
                config=r.get("config", {}),
                priority=r.get("priority", 1),
            )
            for r in routes
        ]
        parsed.sort(key=lambda rt: rt.priority)
        result[task_type] = parsed
    return result


def get_sensitive_tasks() -> list[str]:
    """从 settings.sensitive_tasks 解析 JSON，返回敏感 task_type 列表"""
    raw = settings.sensitive_tasks
    if not raw or raw.strip() == "":
        return []
    return json.loads(raw)