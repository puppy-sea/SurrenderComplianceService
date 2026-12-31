"""保单 mock 工具层 — data/policies.json 的进程内缓存读取（Task 3）

真实保单 API 是已知不做项（Phase 3+ 接核心系统），本模块是核验节点
唯一的数据源。接口形状按真实工具设计：

- ``get_policy(policy_no)`` / ``list_policies(user_id)``：同步、快（无 LLM）
- 进程内缓存：首次访问读一次 JSON，之后全部命中内存（测试钉同实例）
- ``reload_policies(path=None)``：换数据源/清缓存，测试与运维用；
  无参调用回到默认的 ``data/policies.json``

安全口径（§2-功能2）：本层**只按传入 key 查询**，不做归属判断——
归属校验是 policy_check 节点的职责（工具层不知道"当前会话是谁"），
user_id 永远来自会话注入，不由模型生成。
"""
from __future__ import annotations

import json
from pathlib import Path

from models.policy import Policy

# 仓库根目录（tools/ 的上一级）下的默认数据文件
DEFAULT_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "policies.json"

# 进程内缓存（模块级单例；reload_policies 重建）
_by_policy_no: dict[str, Policy] = {}
_by_user: dict[str, list[Policy]] = {}


def _load(path: Path) -> None:
    """读 JSON → 构建 policy_no / user_id 两个索引（清空旧缓存）。"""
    global _by_policy_no, _by_user
    rows = json.loads(path.read_text(encoding="utf-8"))
    _by_policy_no = {}
    _by_user = {}
    for row in rows:
        policy = Policy(**row)
        _by_policy_no[policy.policy_no] = policy
        _by_user.setdefault(policy.user_id, []).append(policy)


def reload_policies(path: Path | None = None) -> None:
    """重建缓存。path=None 用默认 data/policies.json。"""
    _load(path if path is not None else DEFAULT_DATA_PATH)


def _ensure_loaded() -> None:
    if not _by_policy_no:
        reload_policies()


def get_policy(policy_no: str) -> Policy | None:
    """按保单号查单条；查无返回 None（不存在≠异常，由节点决定语义）。"""
    _ensure_loaded()
    return _by_policy_no.get(policy_no)


def list_policies(user_id: str) -> list[Policy]:
    """按用户列名下全部保单（状态不过滤——筛不筛是核验节点的决定）。"""
    _ensure_loaded()
    return list(_by_user.get(user_id, []))
