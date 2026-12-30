"""LLM Gateway 路由决策层 — rule-based routing"""

from llm.models import RouteTarget
from llm.config import load_routing_rules


class RuleRouter:
    """基于规则的路由决策器。"""

    def __init__(self, rules: dict[str, list[RouteTarget]] | None = None):
        if rules is not None:
            self._rules = rules
        else:
            self._rules = load_routing_rules()

    def resolve(self, task_type: str) -> list[RouteTarget]:
        """返回该 task_type 的所有 RouteTarget，按 priority ASC 排序。"""
        routes = self._rules.get(task_type, [])
        return sorted(routes, key=lambda r: r.priority)