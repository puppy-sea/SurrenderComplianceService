"""Phase 5 Task 2: ⑩ 会话续接 — 快照分存（SnapshotStore） TDD

规格（docs/superpowers/plans/2027-01-02-phase5-escalate-resume.md Task 2 /
架构文档 §2-功能10）：
- SnapshotStore(path=None)：本地 JSON 快照（默认 data/snapshots/）；
  未来替换为 Redis Hash + MySQL 三层分存（接口预留）
- save(session_id, state) 只存白名单静态事实：
  session_id, user_id, policy_no, policy_verified, in_cooling_off,
  cancel_reason, insurance_type, intent, confidence, followup_count,
  escalation_reason, user_confirmed, confirm_text
- 不含 facts / notice_text 等时间敏感数据（恢复后必须重算）
- load(session_id)：不存在 / 损坏 → None（不抛异常）
- clear(session_id)：删除快照，不存在不报错
- span: session.snapshot
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from graph.snapshot import STATIC_FACT_FIELDS, SnapshotStore


SAMPLE_STATE = {
    # ── 白名单内（静态事实）──
    "session_id": "sess-1",
    "user_id": "user_001",
    "policy_no": "POL202401001234",
    "policy_verified": True,
    "in_cooling_off": False,
    "cancel_reason": "太贵",
    "insurance_type": "重疾",
    "intent": "退保",
    "confidence": 0.95,
    "followup_count": 1,
    "escalation_reason": "",
    "user_confirmed": True,
    "confirm_text": "我确认退保",
    # ── 白名单外（时间敏感 / 本轮临时）──
    "facts": {"现金价值": "5000", "应退": "5000"},
    "notice_text": "退保后保障终止。",
    "citations": ["条款1"],
    "must_say_items": ["犹豫期"],
    "compliance_pass": True,
    "violations": [],
    "link_token": "tok-123",
    "link_url": "https://example.com/surrender?token=tok-123",
    "confirmation_sheet": "确认单",
    "needs_followup": False,
    "needs_selection": False,
    "offer_options": False,
    "messages": [{"role": "user", "content": "我要退保"}],
    "user_input": "我确认退保",
    "missing_slots": [],
    "repair_count": 0,
}

EXPECTED_WHITELIST = {
    "session_id", "user_id", "policy_no", "policy_verified",
    "in_cooling_off", "cancel_reason", "insurance_type", "intent",
    "confidence", "followup_count", "escalation_reason",
    "user_confirmed", "confirm_text",
}


class TestWhitelist:
    def test_whitelist_constant_is_exact(self):
        """白名单恰好是 spec 列出的 13 个静态事实字段。"""
        assert set(STATIC_FACT_FIELDS) == EXPECTED_WHITELIST
        assert len(STATIC_FACT_FIELDS) == 13

    def test_whitelist_excludes_time_sensitive_fields(self):
        """facts / notice_text 等时间敏感字段不在白名单。"""
        for field in ("facts", "notice_text", "link_url", "link_token",
                      "confirmation_sheet", "messages", "citations"):
            assert field not in STATIC_FACT_FIELDS


class TestSaveLoadRoundtrip:
    def test_save_then_load_roundtrip(self, tmp_path):
        """save → load 往返：白名单静态事实原样恢复。"""
        store = SnapshotStore(tmp_path)
        store.save("sess-1", SAMPLE_STATE)

        loaded = store.load("sess-1")

        assert loaded is not None
        for field in EXPECTED_WHITELIST:
            assert loaded[field] == SAMPLE_STATE[field], f"{field} 未正确恢复"

    def test_save_only_persists_whitelist(self, tmp_path):
        """磁盘上的快照 / load 结果只含白名单字段——时间敏感数据不进快照。"""
        store = SnapshotStore(tmp_path)
        store.save("sess-1", SAMPLE_STATE)

        loaded = store.load("sess-1")
        assert set(loaded) == EXPECTED_WHITELIST

        raw = json.loads((tmp_path / "sess-1.json").read_text(encoding="utf-8"))
        assert set(raw) == EXPECTED_WHITELIST
        assert "facts" not in raw
        assert "notice_text" not in raw
        assert "link_url" not in raw

    def test_save_uses_argument_session_id_when_state_lacks_it(self, tmp_path):
        """state 无 session_id → 快照里补上 save 的 session_id 参数。"""
        store = SnapshotStore(tmp_path)
        store.save("sess-42", {k: v for k, v in SAMPLE_STATE.items() if k != "session_id"})

        loaded = store.load("sess-42")
        assert loaded is not None
        assert loaded["session_id"] == "sess-42"

    def test_missing_fields_are_not_invented(self, tmp_path):
        """state 里没有的白名单字段不写入（不凭空造值）。"""
        store = SnapshotStore(tmp_path)
        store.save("sess-min", {"session_id": "sess-min", "policy_no": "P1"})

        loaded = store.load("sess-min")
        assert loaded == {"session_id": "sess-min", "policy_no": "P1"}

    def test_default_path_is_data_snapshots(self):
        """path=None → 默认快照目录（项目根 data/snapshots），不依赖 .superpowers。"""
        store = SnapshotStore()
        assert store.path.name == "snapshots"
        assert store.path.parent.name == "data"

    def test_default_path_creates_dir_on_save(self, tmp_path, monkeypatch):
        """默认目录不存在时 save 自动创建（测试里用 tmp 目录替换默认路径）。"""
        store = SnapshotStore(tmp_path / "nested" / "snapshots")
        assert not store.path.exists()
        store.save("s1", {"session_id": "s1", "policy_no": "P1"})
        assert store.path.exists()
        assert store.load("s1")["policy_no"] == "P1"

    def test_save_overwrites_previous_snapshot(self, tmp_path):
        """同一 session 再次 save → 覆盖为最新静态事实。"""
        store = SnapshotStore(tmp_path)
        store.save("s1", {"session_id": "s1", "policy_no": "P1", "policy_verified": False})
        store.save("s1", {"session_id": "s1", "policy_no": "P1", "policy_verified": True})

        loaded = store.load("s1")
        assert loaded["policy_verified"] is True

    def test_sessions_are_isolated(self, tmp_path):
        """不同 session 的快照互不串。"""
        store = SnapshotStore(tmp_path)
        store.save("s1", {"session_id": "s1", "policy_no": "P1"})
        store.save("s2", {"session_id": "s2", "policy_no": "P2"})

        assert store.load("s1")["policy_no"] == "P1"
        assert store.load("s2")["policy_no"] == "P2"

    def test_values_serialized_as_json_types(self, tmp_path):
        """恢复后的值 JSON 类型不变（bool/float/int/str 不串类型）。"""
        store = SnapshotStore(tmp_path)
        store.save("s1", SAMPLE_STATE)
        loaded = store.load("s1")

        assert loaded["policy_verified"] is True
        assert loaded["in_cooling_off"] is False
        assert isinstance(loaded["confidence"], float)
        assert isinstance(loaded["followup_count"], int)


class TestLoadFailures:
    def test_load_missing_returns_none(self, tmp_path):
        """快照不存在 → None，不抛异常。"""
        store = SnapshotStore(tmp_path)
        assert store.load("no-such-session") is None

    def test_load_corrupt_json_returns_none(self, tmp_path):
        """损坏的 JSON 文件 → None，不抛异常。"""
        store = SnapshotStore(tmp_path)
        (tmp_path / "bad.json").write_text("{not valid json", encoding="utf-8")

        assert store.load("bad") is None

    def test_load_non_dict_json_returns_none(self, tmp_path):
        """文件内容是 JSON 但不是对象（如列表/字符串）→ None。"""
        store = SnapshotStore(tmp_path)
        (tmp_path / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
        (tmp_path / "str.json").write_text('"hello"', encoding="utf-8")

        assert store.load("list") is None
        assert store.load("str") is None

    def test_load_empty_file_returns_none(self, tmp_path):
        """空文件 → None。"""
        store = SnapshotStore(tmp_path)
        (tmp_path / "empty.json").write_text("", encoding="utf-8")
        assert store.load("empty") is None

    def test_corrupt_snapshot_does_not_affect_other_sessions(self, tmp_path):
        """一个快照损坏不影响其它 session 的恢复。"""
        store = SnapshotStore(tmp_path)
        store.save("good", {"session_id": "good", "policy_no": "P1"})
        (tmp_path / "bad.json").write_text("{{{", encoding="utf-8")

        assert store.load("bad") is None
        assert store.load("good")["policy_no"] == "P1"

    def test_session_id_with_path_separators_is_sanitized(self, tmp_path):
        """session_id 带路径分隔符/.. → 不写到快照目录之外，仍可读回。"""
        store = SnapshotStore(tmp_path / "snapshots")
        store.save("../escape", {"session_id": "../escape", "policy_no": "P1"})

        assert store.load("../escape")["policy_no"] == "P1"
        assert not (tmp_path / "escape.json").exists()
        # 文件只落在快照目录内
        assert list(store.path.iterdir())


class TestClear:
    def test_clear_removes_snapshot(self, tmp_path):
        """clear 后 load 返回 None。"""
        store = SnapshotStore(tmp_path)
        store.save("s1", {"session_id": "s1", "policy_no": "P1"})

        store.clear("s1")

        assert store.load("s1") is None
        assert not (tmp_path / "s1.json").exists()

    def test_clear_missing_is_noop(self, tmp_path):
        """clear 不存在的快照不抛异常。"""
        store = SnapshotStore(tmp_path)
        store.clear("never-saved")


class TestSkeletonModeSnapshot:
    """快照恢复的 state 可直接回填给 LangGraph 下一轮（只含静态事实）。"""

    def test_restored_state_keeps_static_facts_and_drops_cash_value(self, tmp_path):
        """恢复后 policy_no / policy_verified / cancel_reason / insurance_type 不丢；
        现金价值（facts）不恢复——下一轮必须重算。"""
        store = SnapshotStore(tmp_path)
        store.save("sess-9", SAMPLE_STATE)

        restored = store.load("sess-9")

        assert restored["policy_no"] == "POL202401001234"
        assert restored["policy_verified"] is True
        assert restored["cancel_reason"] == "太贵"
        assert restored["insurance_type"] == "重疾"
        assert "facts" not in restored
        assert "notice_text" not in restored


class TestSnapshotSpan:
    def test_save_creates_session_snapshot_span(self, tmp_path):
        """save 在当前 span 下创建 session.snapshot 子 span。"""
        mock_root = MagicMock()
        mock_span = MagicMock()
        mock_root.child.return_value.__enter__.return_value = mock_span

        with patch("graph.snapshot.current_span", return_value=mock_root):
            SnapshotStore(tmp_path).save("s1", {"session_id": "s1", "policy_no": "P1"})

        mock_root.child.assert_any_call("session.snapshot")

    def test_save_without_current_span_still_works(self, tmp_path):
        """无活动 trace → 照常保存。"""
        with patch("graph.snapshot.current_span", return_value=None):
            store = SnapshotStore(tmp_path)
            store.save("s1", {"session_id": "s1", "policy_no": "P1"})
            assert store.load("s1")["policy_no"] == "P1"


class TestSnapshotFilenameCollision:
    """审查修复 #1：session_id 编码不可碰撞（之前 '_' 替换会让不同 id 撞同一文件）。"""

    def test_slash_and_underscore_ids_map_to_different_files(self, tmp_path):
        """'a/b' 与 'a_b' 不能写到同一个快照文件（跨 session 覆盖/泄漏）。"""
        store = SnapshotStore(tmp_path)
        store.save("a/b", {"session_id": "a/b", "policy_no": "P_SLASH"})
        store.save("a_b", {"session_id": "a_b", "policy_no": "P_UNDERSCORE"})

        assert store.load("a/b")["policy_no"] == "P_SLASH"
        assert store.load("a_b")["policy_no"] == "P_UNDERSCORE"

    def test_empty_dot_and_dotdot_ids_are_distinct(self, tmp_path):
        """'' / '.' / '..' 编码后互不相同，且都不逃出目录。"""
        store = SnapshotStore(tmp_path)
        for sid, policy in (("", "P_EMPTY"), (".", "P_DOT"), ("..", "P_DOTDOT")):
            store.save(sid, {"session_id": sid, "policy_no": policy})

        assert store.load("")["policy_no"] == "P_EMPTY"
        assert store.load(".")["policy_no"] == "P_DOT"
        assert store.load("..")["policy_no"] == "P_DOTDOT"
        assert len(list(store.path.iterdir())) == 3

    def test_windows_reserved_name_does_not_collide(self, tmp_path):
        """Windows 保留名（CON）编码后可存取，不会写到保留设备路径。"""
        store = SnapshotStore(tmp_path)
        store.save("CON", {"session_id": "CON", "policy_no": "P_CON"})
        assert store.load("CON")["policy_no"] == "P_CON"

    def test_encoded_filename_stays_inside_store_dir(self, tmp_path):
        """路径穿越 id 仍落在快照目录内（编码 + is_relative_to 双保险）。"""
        store = SnapshotStore(tmp_path / "snapshots")
        store.save("../../etc/passwd", {"session_id": "../../etc/passwd",
                                        "policy_no": "P_TRAV"})
        assert store.load("../../etc/passwd")["policy_no"] == "P_TRAV"
        assert list(store.path.iterdir())
