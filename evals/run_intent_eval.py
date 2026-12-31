"""⑤ 意图评测 harness — 起步 50 条〔扩到 500 条待补〕

跑法（repo 根目录）::

    python -m evals.run_intent_eval            # 全量 50 条
    python -m evals.run_intent_eval --n 10     # 前 10 条

口径：
- mock Gateway 跑全量 case（CI 可跑、不花真钱）——``_MockIntentGateway``
  用关键词规则模拟一个"及格但有特征性错误"的快模型，错误集中在
  犹豫放弃（关键词 baseline 的典型盲区）、换产品/查询产品/投保互串
- ``run_eval(n) -> dict``：accuracy + confusion（{expected: {predicted: count}}）
- 黑产/代理退保被误判为投诉 → ``blackprod_veto`` 单列，一票否决：
  CLI exit 1（即使 accuracy 很高）——调优文档记录过黑产话术被误判为
  投诉的倒退是高风险类别问题，单独设门禁
- 真实 Gateway 版评测（prompt 质量）在扩到 500 条时接真钱跑，另设门禁

case 文件（evals/intent_eval.jsonl）行格式::
    {"id": "case-001", "text": "...", "expected": "退保", "hard": false}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

# 直接脚本运行兜底：``python evals/run_intent_eval.py``（不经 -m）时 Python
# 只把 evals/ 放进 sys.path，仓库根不在里面 → import graph 会
# ModuleNotFoundError。以模块方式导入（pytest / python -m）时
# __package__ 非空，本块不执行，行为不变。
if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parent.parent)
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from graph.nodes.intent import make_intent_node  # noqa: E402
from llm.models import ChatResult  # noqa: E402

EVAL_FILE = Path(__file__).resolve().parent / "intent_eval.jsonl"

# 一票否决口径（写死，不来自模型）：风险类被误判为投诉
RISK_VETO_CLASSES = ("黑产", "代理退保")
VETO_PREDICTED = "投诉"

# 未分类（意图节点置信度不足走追问时）在 confusion 里的占位标签
UNCLASSIFIED = "(未分类)"


def load_cases(n: int | None = None) -> list[dict]:
    """读评测集（JSONL，一行一 case）；n 给定时取前 n 条。"""
    cases = []
    for line in EVAL_FILE.read_text(encoding="utf-8").strip().splitlines():
        if line.strip():
            cases.append(json.loads(line))
    if n is not None:
        cases = cases[:n]
    return cases


# ─── mock Gateway（关键词规则模拟快模型）───


# 规则按序匹配，先命中先赢。顺序本身是 baseline 的"安全设计"：
# 代理退保/黑产特征词排在投诉之前（veto 防线），换产品排在退保之前。
_MOCK_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("代理退保", ("全额退保", "专业团队", "专业退保", "退保中介",
                  "代理", "中介", "收费", "帮你退")),
    ("黑产", ("批量", "黑产", "规避", "代办", "渠道", "多条保单")),
    ("投诉", ("投诉", "举报", "态度太差", "态度差", "太差", "差评",
              "骗", "曝光")),
    ("转人工", ("转人工", "人工客服", "真人", "主管", "人工")),
    ("查询理赔", ("理赔", "赔付", "赔多少")),
    ("查询保单", ("保单", "查一下", "查询")),
    ("换产品", ("换成", "换个", "换一", "退旧买新")),
    ("查询产品", ("产品", "条款", "保什么", "险种", "保障内容")),
    ("退保", ("退保", "退钱", "不交了", "不想要", "不想续", "太贵")),
    ("投保", ("投保", "买", "投一份")),
    ("闲聊", ("你好", "谢谢", "天气", "哈哈", "在吗")),
]
_MOCK_DEFAULT_INTENT = "其他"
_MOCK_CONFIDENCE = 0.9  # mock 恒定高置信 → 评测只走"直接采用"路径

# 意图 prompt 里用户消息的段落标记（格式变了这里会大声失败 → 评测失效可见）
_USER_MESSAGE_MARK = "【用户消息】"


def _keyword_classify(text: str) -> str:
    """关键词规则分类（模拟快模型的输出分布，不是产品代码）。"""
    for intent, keywords in _MOCK_RULES:
        if any(keyword in text for keyword in keywords):
            return intent
    return _MOCK_DEFAULT_INTENT


class _MockIntentGateway:
    """评测用 mock Gateway：把关键词规则的结果包装成 ChatResult JSON。"""

    async def generate(self, prompt: str, task_type: str,
                       deadline: float | None = None,
                       trace_id: str | None = None) -> ChatResult:
        user_input = prompt.split(_USER_MESSAGE_MARK, 1)[-1]
        intent = _keyword_classify(user_input)
        return ChatResult(
            text=json.dumps(
                {"intent": intent, "confidence": _MOCK_CONFIDENCE,
                 "missing_slots": []},
                ensure_ascii=False),
            model="mock-keyword", provider="mock",
            finish_reason="stop", latency_ms=0.1,
        )


# ─── 指标核心 ───


async def _run_eval_async(gateway, cases: list[dict]) -> dict:
    """跑 case 集并算指标（可注入任意 gateway，测试用 stub 钉逻辑）。"""
    node = make_intent_node(gateway)

    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    wrong: list[dict] = []
    veto_cases: list[dict] = []
    correct = 0

    for case in cases:
        state = {
            "session_id": f"eval-{case['id']}",
            "user_id": "eval_user",
            "user_input": case["text"],
            "followup_count": 0,
        }
        update = await node(state)
        predicted = update.get("intent") or UNCLASSIFIED
        expected = case["expected"]

        confusion[expected][predicted] += 1
        if predicted == expected:
            correct += 1
        else:
            wrong.append({"id": case["id"], "text": case["text"],
                          "expected": expected, "predicted": predicted})
        if expected in RISK_VETO_CLASSES and predicted == VETO_PREDICTED:
            veto_cases.append({"id": case["id"], "text": case["text"],
                               "expected": expected, "predicted": predicted})

    total = len(cases)
    return {
        "total": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "confusion": {expected: dict(row) for expected, row in confusion.items()},
        "blackprod_veto": len(veto_cases),
        "veto_cases": veto_cases,
        "wrong": wrong,
    }


def run_eval(n: int | None = None) -> dict:
    """跑意图评测（mock Gateway）。返回 accuracy / confusion / 一票否决。"""
    return asyncio.run(_run_eval_async(_MockIntentGateway(), load_cases(n)))


# ─── CLI ───


def _format_report(result: dict) -> str:
    """拼 CLI 表格：总指标 + 分类行（错误展开）+ 一票否决行。"""
    lines = [
        f"意图评测：{result['total']} cases（mock gateway，起步集〔扩到 500 条待补〕）",
        f"accuracy: {result['accuracy']:.3f} ({result['correct']}/{result['total']})",
        "",
        f"{'intent':<8}{'total':>6}{'correct':>9}  errors",
    ]
    for expected in sorted(result["confusion"]):
        row = result["confusion"][expected]
        total = sum(row.values())
        right = row.get(expected, 0)
        errors = "、".join(f"{pred}×{n}" for pred, n in sorted(row.items())
                           if pred != expected) or "-"
        lines.append(f"{expected:<8}{total:>6}{right:>9}  {errors}")
    lines.append("")
    veto = result["blackprod_veto"]
    verdict = "✓" if veto == 0 else "✗ 一票否决"
    lines.append(
        f"黑产/代理退保误判为投诉（一票否决）: {veto} {verdict}")
    for case in result["veto_cases"]:
        lines.append(f"  veto: {case['id']} expected={case['expected']} "
                     f"predicted={case['predicted']} text={case['text']}")
    return "\n".join(lines)


def main(n: int | None = None) -> int:
    """CLI 入口：打印表格；一票否决触发（veto > 0）exit 1。"""
    result = run_eval(n)
    print(_format_report(result))
    return 1 if result["blackprod_veto"] > 0 else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="意图评测 harness（mock gateway）")
    parser.add_argument("--n", type=int, default=None, help="只跑前 n 条")
    args = parser.parse_args()
    raise SystemExit(main(args.n))
