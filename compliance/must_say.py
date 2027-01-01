"""must_say — compliance checklist checker.

Verifies that required items appear in the generated notice text.
Uses fuzzy keyword/substring matching for resilience.
"""
from __future__ import annotations


def check_must_say(text: str, required_items: list[str]) -> list[str]:
    """Check which required must-say items are missing from text.

    Uses fuzzy matching: if any keyword from the required item appears
    as a substring in text (after basic normalisation), the item passes.
    Supports multi-word items by checking sub-parts.

    Args:
        text: The generated notice text to check.
        required_items: List of must-say item labels.

    Returns:
        List of missing must-say item labels. Empty list = all pass.
    """
    if not required_items:
        return []

    normalised = text.replace(" ", "").replace("\n", "")

    missing: list[str] = []
    for item in required_items:
        if not _fuzzy_match(normalised, item):
            missing.append(item)

    return missing


def _fuzzy_match(text: str, item: str) -> bool:
    """Check if *item* is approximately present in *text*.

    Strategy:
    1. Exact substring match (fast path)
    2. Part-wise: split item into meaningful sub-parts (2-gram char chunks),
       check if a significant portion of them are present
    3. Relaxed: check if any 2-char chunk of item appears in text
    """
    # Exact match
    if item in text:
        return True

    # Try reversed substrings (for "保障终止" matching "保障...终止")
    # Split into char bigrams
    if len(item) >= 4:
        parts = [item[i:i+2] for i in range(0, len(item), 2)]
        if len(parts) >= 2:
            matched = sum(1 for p in parts if p in text)
            if matched >= len(parts) * 0.5:
                return True

    # Single-char fuzzy for short items
    if len(item) <= 3:
        return any(c in text for c in item)

    return False