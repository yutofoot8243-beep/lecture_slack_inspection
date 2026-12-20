"""evals/promptfoo/ci_gate.py（CI の評価の合否）のテスト。架空の小さな結果で確かめる"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals" / "promptfoo"))

from ci_gate import count, main  # noqa: E402


def _r(id_, expected, output, error=None):
    r = {"vars": {"id": id_, "expected_is_violation": expected}, "response": {"output": output}}
    if error:
        r["error"] = error  # promptfoo は不正解の判定にも error を付ける
    return r


RESULTS = [
    _r("W1", True, {"is_violation": True}),
    _r("W2", True, {"is_violation": False}, error="Detection failed"),  # 取りこぼし
    _r("W3", True, {"is_violation": False, "error": "LLM判定エラー: x"}),  # 判定の失敗
    _r("S1", False, {"is_violation": True}, error="Detection failed"),  # 誤検知
    _r("S2", False, {"is_violation": False}),
]


def test_count():
    s = count(RESULTS)
    assert (s["tp"], s["fn"], s["fp"], s["failures"], s["n"]) == (1, 2, 1, 1, 5)
    assert s["recall"] == 1 / 3
    assert s["precision"] == 0.5
    assert dict(s["wrong"]) == {"W2": 1, "W3": 1, "S1": 1}


def _write(tmp_path, results):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"results": {"results": results}}), encoding="utf-8")
    return str(p)


def test_gate_pass_and_fail(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _write(tmp_path, RESULTS)

    assert main([path, "--min-recall", "0.3", "--min-precision", "0.5", "--max-failures", "1"]) == 0
    assert main([path, "--min-recall", "0.5"]) == 1          # 再現率が足りない (判定の失敗も 1 > 0)
    assert "不合格" in summary.read_text(encoding="utf-8")
    assert "Detection failed" not in capsys.readouterr().out  # 投稿の本文や promptfoo の理由は書かない


def test_gate_empty_result_fails(tmp_path):
    assert main([_write(tmp_path, [])]) == 1
