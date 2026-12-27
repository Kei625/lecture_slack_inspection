"""評価の費用の計算（evals/promptfoo/pricing.py と summarize.py）のテスト。API は呼ばない"""
import json
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals" / "promptfoo"
if str(EVALS) not in sys.path:
    sys.path.insert(0, str(EVALS))

import pricing  # noqa: E402
import summarize  # noqa: E402

NOVA_LITE = "apac.amazon.nova-lite-v1:0"


def _call(model=NOVA_LITE, api="chat", tokens_in=1_000_000, out=0, cached=0):
    return {"api": api, "model": model, "in": tokens_in, "cached": cached, "out": out, "sec": 0.1}


@pytest.mark.parametrize("call, expected", [
    (_call(), 0.072),
    (_call(tokens_in=0, out=1_000_000), 0.288),
    (_call(cached=1_000_000), 0.018),
    (_call(model="apac.amazon.nova-micro-v1:0", out=1_000_000), 0.042 + 0.168),
    (_call(model="gpt-6-luna", out=1_000_000), 0.10 + 0.50),
    (_call(model="gpt-6-luna", api="decisions"), 0.10),
])
def test_cost_of_uses_price_of_model(call, expected):
    assert pricing.cost_of([call]) == pytest.approx(expected)


def test_cost_of_sums_calls():
    assert pricing.cost_of([_call(), _call(out=1_000_000)]) == pytest.approx(0.072 + 0.072 + 0.288)


def test_cost_of_is_none_when_any_price_is_unknown():
    """単価の無いモデルを 0 ドルとして数えない"""
    assert pricing.cost_of([_call(), _call(model="unknown-model")]) is None


def test_cost_of_no_calls_is_zero():
    assert pricing.cost_of([]) == 0.0


def _run_summary(tmp_path, monkeypatch, capsys, model):
    def item(pid, violation, calls):
        return {
            "vars": {"id": pid, "scenario_id": pid, "language": "ja", "expected_is_violation": violation,
                     "expected_article": "11-xiii" if violation else ""},
            "response": {"output": {"error": None, "is_violation": violation, "method": "Luna", "latency_sec": 1.0,
                                    "article_id": "11-xiii" if violation else None,
                                    "calls": calls, "cost_usd": 0}},  # 単価を足す前に保存した結果
        }

    path = tmp_path / "results.json"
    path.write_text(json.dumps({"results": {"results": [
        item("W01", True, [_call(model, tokens_in=2000), _call(model, tokens_in=1000)]),
        item("S01", False, [_call(model, tokens_in=1000)]),
    ]}}), encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["summarize.py", str(path)])
    assert summarize.main() == 0
    assert path.read_bytes() == before
    return next(line for line in capsys.readouterr().out.splitlines() if line.startswith("- 費用"))


def test_summary_recomputes_cost_from_saved_tokens(tmp_path, monkeypatch, capsys):
    line = _run_summary(tmp_path, monkeypatch, capsys, NOVA_LITE)
    assert "平均 0.000144 ドル" in line
    assert "警告した投稿 0.000216・警告しない投稿 0.000072" in line


def test_summary_says_price_is_missing_instead_of_zero(tmp_path, monkeypatch, capsys):
    line = _run_summary(tmp_path, monkeypatch, capsys, "unknown-model")
    assert "計算できません" in line and "unknown-model" in line
    assert "0.000000" not in line
