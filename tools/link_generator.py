"""link_generator — Mock link generation service (two-phase + idempotent).

Design (plan §2-功能8):
- Two-phase: prepare (confirmation sheet) → commit (link generation)
- Idempotency key = {policy_no}_{serial_no} — same inputs → same link
- Link contains random token + 24h TTL
- No submit action in this layer (per §第三十二条)
"""
from __future__ import annotations

import hashlib
import time
import uuid


class LinkGenerator:
    """Mock link generator for surrender confirmation links.

    Two-phase protocol:
    1. prepare(policy_no, serial_no) → confirmation sheet text
    2. commit(policy_no, serial_no) → {link, token, expires_at}

    Idempotent: same policy_no + serial_no always produces the same link.
    This is a mock — in production this would call the real surrender system.
    """

    def __init__(self):
        # In-memory idempotency cache: key → (token, link, expires_at)
        self._cache: dict[str, tuple[str, str, float]] = {}

    def _idempotency_key(self, policy_no: str, serial_no: str) -> str:
        """Build the idempotency key."""
        return f"{policy_no}_{serial_no}"

    def _generate_token(self, policy_no: str, serial_no: str) -> str:
        """Generate a deterministic but unique token from policy + serial."""
        seed = f"{policy_no}:{serial_no}:{uuid.uuid4().hex[:8]}"
        return hashlib.sha256(seed.encode()).hexdigest()[:32]

    async def prepare(self, policy_no: str, serial_no: str) -> str:
        """Phase 1: Generate a confirmation sheet for the user.

        Args:
            policy_no: Policy number.
            serial_no: Business serial number for this surrender request.

        Returns:
            Confirmation sheet text with policy and serial info.
        """
        return (
            f"退保确认单\n"
            f"──────────────────\n"
            f"保单号：{policy_no}\n"
            f"业务流水号：{serial_no}\n"
            f"──────────────────\n"
            f"请您确认以上信息无误后，点击下方链接完成退保办理。"
        )

    async def commit(self, policy_no: str, serial_no: str) -> dict:
        """Phase 2: Generate (or retrieve) the surrender link.

        Idempotent: same (policy_no, serial_no) returns the same link.

        Args:
            policy_no: Policy number.
            serial_no: Business serial number.

        Returns:
            dict with:
                - link: Full URL with token
                - token: The generated token
                - expires_at: Unix timestamp when the link expires (now + 24h)
        """
        key = self._idempotency_key(policy_no, serial_no)

        if key in self._cache:
            token, link, expires_at = self._cache[key]
            # If the cached link hasn't expired, return it
            if time.time() < expires_at:
                return {"link": link, "token": token, "expires_at": expires_at}

        token = self._generate_token(policy_no, serial_no)
        link = f"https://surrender.example.com/confirm?token={token}"
        expires_at = time.time() + 86400  # 24h TTL

        self._cache[key] = (token, link, expires_at)
        return {"link": link, "token": token, "expires_at": expires_at}