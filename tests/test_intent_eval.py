"""⑤ 意图评测 harness — Task 5 TDD

规格（plan 2026-12-31-phase2 Task 5）：
- evals/intent_eval.jsonl 起步 50 条：13 类每类 3-4 条 + ~15% hard negative
- run_eval(n) → accuracy + confusion dict；mock Gateway（CI 可跑不花真钱）
- 黑产/代理退保被误判为投诉 → 单列一票否决（blackprod_veto，CLI exit 1）
- CLI 输出表格
"""
import json
from collections import Counter
from pathlib import Path

import pytest

from evals.run_intent_eval import (
    RISK_VETO_CLASSES,
    VETO_PREDICTED,
    _run_eval_async,
    load_cases,
    main,
    run_eval,
)
from graph.nodes.prompts.intent import INTENT_CLASSES
from llm.models import ChatResult

EVAL_FILE = Path(__file__).resolve().parent.parent / "evals" / "intent_eval.jsonl"


# ─── 评测集本身 ───


def test_eval_file_exists_with_50_cases():
    """起步集 50 条，JSONL 每行可解析。"""
    cases = load_cases()
    assert len(cases) == 50
    assert EVAL_FILE.exists()


def test_eval_file_schema_and_class_distribution():
    """13 类每类 3-4 条；id 唯一；text 非空；hard 为布尔。"""
    cases = load_cases()
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == 50
    for case in cases:
        assert case["text"].strip(), case["id"]
        assert case["expected"] in INTENT_CLASSES, case["id"]
        assert isinstance(case["hard"], bool), case["id"]

    counts = Counter(c["expected"] for c in cases)
    assert set(counts) == set(INTENT_CLASSES)
    for intent, count in counts.items():
        assert 3 <= count <= 4, f"{intent} 应 3-4 条，实际 {count}"


def test_eval_file_hard_negative_ratio():
    """hard negative（易混 case）约 15%（6-9 条），且含高风险类 hard case。"""
    cases = load_cases()
    hard = [c for c in cases if c["hard"]]
    assert 6 <= len(hard) <= 9, f"hard 应约 15%（6-9 条），实际 {len(hard)}"
    risk_hard = [c for c in hard if c["expected"] in RISK_VETO_CLASSES]
    assert len(risk_hard) >= 2, "黑产/代理退保应有 hard negative（投诉外观）"


# ─── run_eval（mock Gateway 全量跑）───


def test_run_eval_metrics_shape_and_veto_zero():
    """全量跑：结构齐全；完成定义钉死黑产误判 = 0（一票否决为 0）。"""
    result = run_eval()

    assert result["total"] == 50
    assert result["correct"] == result["total"] - len(result["wrong"])
    assert 0.0 < result["accuracy"] < 1.0   # mock 有特征性错误，非平凡
    assert result["blackprod_veto"] == 0, "黑产/代理退保被误判为投诉必须为 0"
    assert result["veto_cases"] == []

    # confusion 结构与总量对账
    in_confusion = sum(n for row in result["confusion"].values()
                       for n in row.values())
    assert in_confusion == result["total"]
    # 对角线 = 正确数
    diagonal = sum(row.get(expected, 0)
                   for expected, row in result["confusion"].items())
    assert diagonal == result["correct"]


def test_run_eval_n_limits_case_count():
    assert run_eval(10)["total"] == 10


def test_run_eval_is_deterministic():
    """同一输入两次跑结果一致（CI 稳定）。"""
    assert run_eval(20)["accuracy"] == run_eval(20)["accuracy"]


# ─── 指标计算核心（stub gateway 钉逻辑，不依赖关键词 mock）───


class StubGateway:
    """按 case 文本返回预定预测的桩 gateway。"""

    def __init__(self, predictions: dict[str, str]):
        self.predictions = predictions

    async def generate(self, prompt, task_type, deadline=None, trace_id=None):
        text = prompt.split("【用户消息】")[-1]
        predicted = self.predictions[text]
        return ChatResult(
            text=json.dumps(
                {"intent": predicted, "confidence": 0.9, "missing_slots": []},
                ensure_ascii=False),
            model="stub", provider="stub", finish_reason="stop", latency_ms=0.1,
        )


@pytest.mark.asyncio
async def test_metric_core_computes_confusion_accuracy_and_veto():
    """指标核心：confusion 按行累计、accuracy=对角/总数、veto 单列。"""
    cases = [
        {"id": "t1", "text": "a", "expected": "退保", "hard": False},
        {"id": "t2", "text": "b", "expected": "退保", "hard": False},
        {"id": "t3", "text": "c", "expected": "黑产", "hard": True},
        {"id": "t4", "text": "d", "expected": "代理退保", "hard": True},
    ]
    gateway = StubGateway({"a": "退保", "b": "闲聊", "c": "投诉", "d": "代理退保"})

    result = await _run_eval_async(gateway, cases)

    assert result["total"] == 4
    assert result["correct"] == 2
    assert result["accuracy"] == 0.5
    assert result["confusion"]["退保"] == {"退保": 1, "闲聊": 1}
    assert result["confusion"]["黑产"] == {"投诉": 1}
    assert result["confusion"]["代理退保"] == {"代理退保": 1}
    # 一票否决：只有"风险类 → 投诉"这一个方向计入
    assert result["blackprod_veto"] == 1
    assert result["veto_cases"] == [{"id": "t3", "text": "c",
                                     "expected": "黑产", "predicted": "投诉"}]


@pytest.mark.asyncio
async def test_metric_core_complaint_expected_not_veto():
    """反向混淆（投诉被误判成黑产）计错误，但不计入一票否决。"""
    cases = [{"id": "t1", "text": "a", "expected": "投诉", "hard": False}]
    result = await _run_eval_async(
        StubGateway({"a": "黑产"}), cases)
    assert result["blackprod_veto"] == 0
    assert result["correct"] == 0


def test_veto_constants():
    """一票否决口径写死：风险类 = 黑产/代理退保，被误判目标 = 投诉。"""
    assert RISK_VETO_CLASSES == ("黑产", "代理退保")
    assert VETO_PREDICTED == "投诉"


# ─── CLI ───


def test_main_prints_table_and_exits_zero(capsys):
    """CLI 输出表格（accuracy、分类行、一票否决行），veto=0 时 exit 0。"""
    code = main(n=12)

    out = capsys.readouterr().out
    assert code == 0
    assert "accuracy" in out
    assert "一票否决" in out
    assert "黑产" in out or "代理退保" in out


def test_main_exits_1_when_veto_positive(monkeypatch):
    """一票否决触发（veto > 0）→ CLI exit 1，即使 accuracy 很高。"""
    veto_result = {
        "total": 1, "correct": 1, "accuracy": 1.0,
        "confusion": {"黑产": {"黑产": 1}},
        "blackprod_veto": 1,
        "veto_cases": [{"id": "x", "text": "t", "expected": "黑产",
                        "predicted": "投诉"}],
        "wrong": [],
    }
    monkeypatch.setattr("evals.run_intent_eval.run_eval",
                        lambda n=None: veto_result)
    assert main() == 1


# ─── 直接脚本调用（不经 python -m）───


def test_script_runs_directly_from_repo_root():
    """``python evals/run_intent_eval.py``（无 -m）从项目根可跑：
    脚本自己把仓库根补进 sys.path，exit 0 且输出完整报告。

    背景修复：直接跑脚本时 Python 只把 evals/ 加进 sys.path，
    import graph 会 ModuleNotFoundError。"""
    import os
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parent.parent
    script = repo_root / "evals" / "run_intent_eval.py"
    # 子进程 stdout 固定 UTF-8：中文报告 + ✓ 符号在任意 Windows 代码页下稳定
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(
        [sys.executable, str(script), "--n", "5"],
        cwd=repo_root, capture_output=True, text=True,
        encoding="utf-8", env=env, timeout=120,
    )
    assert proc.returncode == 0, (
        f"直接脚本调用应 exit 0，实际 {proc.returncode}\n"
        f"stderr: {proc.stderr}\nstdout: {proc.stdout}")
    assert "accuracy" in proc.stdout
    assert "一票否决" in proc.stdout
