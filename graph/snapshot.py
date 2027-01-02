"""会话快照存取 — ⑩ 会话续接的"静态事实"层（功能 10）

规格（架构文档 §2-功能10 / plan 2027-01-02-phase5-escalate-resume Task 2）：
- 用户隔天回来接着办：已确认的保单号、核验状态、退保原因/类型、意图、确认结果
  这些**静态事实**不能丢；现金价值 / 告知话术 / 链接等**时间敏感数据**必须重算，
  所以**不进快照**（白名单只放静态事实，fail-closed —— 新字段默认不持久化）
- ``SnapshotStore(path=None)``：本地 JSON 快照，一 session 一文件
  （默认 ``data/snapshots/<session_id>.json``），无 Redis/MySQL 环境也能跑
- ``save`` 只存 ``STATIC_FACT_FIELDS`` 白名单字段（state 里没有的字段不凭空造值）
- ``load`` 不存在 / 损坏 / 非 JSON 对象 → ``None``（不抛异常）
- ``clear`` 删除快照，不存在不报错

三层状态分存（接口预留，替换实现时保持本类三个方法的签名不变）：
- 会话层（Redis，30min 滚动 TTL）：本轮对话 messages / 话题栈 —— 本期不进快照
- 槽位层（Redis Hash，常驻）：**本类当前承担的静态事实**（policy_no /
  policy_verified / cancel_reason / insurance_type / intent / ...）
- 任务层（MySQL，7 天可恢复）：办理进度（completed_steps / escalation_reason /
  confirm_text / link_token）—— 本期与槽位层同存一份，换 MySQL 时按字段拆分

换存储时只需替换 ``SnapshotStore`` 的读写实现（save/load/clear 对外契约不变），
调用方（会话层 API）不需要改。span：``session.snapshot``（仅写路径埋点）。
"""
from __future__ import annotations

import json
import os
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import quote

from middleware.span import current_span

# 静态事实白名单（只存这些；facts / notice_text / link_* / messages 等时间敏感
# 或本轮临时数据一律不持久化，恢复后必须重算）
STATIC_FACT_FIELDS: tuple[str, ...] = (
    "session_id",
    "user_id",
    "policy_no",
    "policy_verified",
    "in_cooling_off",
    "cancel_reason",
    "insurance_type",
    "intent",
    "confidence",
    "followup_count",
    "escalation_reason",
    "user_confirmed",
    "confirm_text",
)

# 默认快照目录：项目根 data/snapshots/
DEFAULT_SNAPSHOT_DIR: Path = Path(__file__).resolve().parent.parent / "data" / "snapshots"

# Windows 文件名非法字符 + 路径分隔符
# （改为 urllib.parse.quote 编码，不再做"替换"——替换会让 "a/b" 和 "a_b"
#  撞到同一个文件，跨 session 覆盖/读取快照。编码是一一对应的，可逆）
# Windows 保留设备名（带扩展名也仍是保留名，如 CON.json 会写到设备）
_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _snapshot_filename(session_id: str) -> str:
    """session_id → 安全的快照文件名（一一对应编码，不可碰撞）。

    ``quote(session_id, safe="")`` 把 ``/`` ``\\`` ``:`` ``*`` ``?`` ``"``
    ``<`` ``>`` ``|`` 等全部转成 %XX，既不能逃出快照目录，也不会让
    "a/b" 与 "a_b" 映射到同一个文件。空串也有唯一编码（""）。
    Windows 保留设备名（CON 等）加 ``_`` 前缀避开设备路径。
    """
    encoded = quote(str(session_id or ""), safe="")
    if encoded.upper() in _WINDOWS_RESERVED_NAMES:
        encoded = f"_{encoded}"
    return f"{encoded}.json"


class SnapshotStore:
    """本地 JSON 快照存取（Redis Hash + MySQL 三层分存的本地替身）。

    Args:
        path: 快照目录；None 用默认 ``data/snapshots/``。
    """

    def __init__(self, path: Path | None = None):
        self.path: Path = Path(path) if path is not None else DEFAULT_SNAPSHOT_DIR

    def _file(self, session_id: str) -> Path:
        target = self.path / _snapshot_filename(session_id)
        # defense-in-depth：即便 _snapshot_filename 将来被改错，也绝不允许
        # 写/读到快照目录之外
        if not target.resolve().is_relative_to(self.path.resolve()):
            raise ValueError(f"snapshot path escapes store directory: {target}")
        return target

    def save(self, session_id: str, state: dict) -> None:
        """把 state 中的白名单静态事实写入快照（覆盖旧快照）。

        只取 ``STATIC_FACT_FIELDS`` 里 state 实际存在的字段；原子写
        （先写临时文件再 os.replace），避免半个文件被读到。
        """
        parent = current_span()
        span_ctx = parent.child("session.snapshot") if parent is not None else nullcontext()

        with span_ctx as span:
            payload = {
                field: state[field]
                for field in STATIC_FACT_FIELDS
                if isinstance(state, dict) and field in state
            }
            # session_id 以调用参数为准（state 缺省时补上，保证可 load 回来）
            payload["session_id"] = session_id

            self.path.mkdir(parents=True, exist_ok=True)
            target = self._file(session_id)
            tmp = target.with_name(target.name + f".tmp.{os.getpid()}")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, target)

            if span is not None:
                span.attr(session_id=session_id,
                          field_count=len(payload),
                          byte_size=target.stat().st_size)

    def load(self, session_id: str) -> dict | None:
        """读快照；文件不存在 / 无法解析 / 不是 JSON 对象 → None。"""
        target = self._file(session_id)
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        return raw

    def clear(self, session_id: str) -> None:
        """删除快照；不存在不报错。"""
        target = self._file(session_id)
        try:
            target.unlink()
        except FileNotFoundError:
            return
        except OSError:
            return
