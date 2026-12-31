"""LLM 输出 JSON 的共享解析 — intent / reason_collect 节点去重（审查 #1）"""
from __future__ import annotations

import json
import re

# 模型把 JSON 包进 `"\`json ... `\`"` 围栏（真实模型常见），剥掉再解析
_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def strip_code_fence(text: str) -> str:
    """剥掉 `\`\`\`json ... `\`\`\`` 围栏（若存在）。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        return _CODE_FENCE_RE.sub("", stripped).strip()
    return stripped


def parse_confidence(raw) -> float:
    """置信度缺失 / 非法（非数字 / bool / 越界）→ 0.0。"""
    if (not isinstance(raw, (int, float)) or isinstance(raw, bool)
            or not 0 <= raw <= 1):
        return 0.0
    return float(raw)


def parse_json_object(text: str) -> dict | None:
    """解析模型输出 → dict。非 JSON / 非 dict → None。"""
    try:
        raw = json.loads(strip_code_fence(text))
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    return raw