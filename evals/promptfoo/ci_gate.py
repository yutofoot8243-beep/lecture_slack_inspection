"""CI の評価の合否 (任意要件 O-5)。promptfoo の結果の JSON から、取りこぼし・誤検知・判定の失敗を数え、基準と比べる。

    python ci_gate.py output/ci_unseen.json --min-recall 0.90 --min-precision 0.90 --max-failures 0 --label 未知の投稿

結果は Markdown の表で標準出力 (と、あれば $GITHUB_STEP_SUMMARY) に書く。基準を下回ったら終了コード 1。
--repeat で複数回測った結果は、全回をまとめて数える。投稿の本文は書かない (id だけ)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter


def count(results: list[dict]) -> dict:
    c = Counter()
    wrong = Counter()
    for r in results:
        v = r.get("vars") or {}
        out = (r.get("response") or {}).get("output") or {}
        expected = bool(v.get("expected_is_violation"))
        if not isinstance(out, dict) or not out or out.get("error"):
            # 判定の失敗 (例外・応答の形の誤り。r["error"] は promptfoo が不正解にも付けるので見ない)。違反の投稿なら取りこぼしにも数える (運営に通知はされるが、警告は出ない)
            c["failures"] += 1
            c["fn" if expected else "tn"] += 1
            wrong[v.get("id", "?")] += 1
            continue
        got = bool(out.get("is_violation"))
        if expected and got:
            c["tp"] += 1
        elif expected:
            c["fn"] += 1
            wrong[v.get("id", "?")] += 1
        elif got:
            c["fp"] += 1
            wrong[v.get("id", "?")] += 1
        else:
            c["tn"] += 1
    tp, fn, fp = c["tp"], c["fn"], c["fp"]
    return {
        "n": sum(c[k] for k in ("tp", "fn", "fp", "tn")),
        "tp": tp, "fn": fn, "fp": fp, "failures": c["failures"],
        "recall": tp / (tp + fn) if tp + fn else 1.0,
        "precision": tp / (tp + fp) if tp + fp else 1.0,
        "wrong": wrong,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("result")
    ap.add_argument("--label", default="")
    ap.add_argument("--min-recall", type=float, default=0.0)
    ap.add_argument("--min-precision", type=float, default=0.0)
    ap.add_argument("--max-failures", type=int, default=0)
    a = ap.parse_args(argv)

    with open(a.result, encoding="utf-8") as f:
        data = json.load(f)
    results = (data.get("results") or {}).get("results") or []
    if not results:
        print(f"結果が空です: {a.result}", file=sys.stderr)
        return 1
    s = count(results)

    checks = [
        ("再現率", f"{s['recall']:.3f}", f">= {a.min_recall:.2f}", s["recall"] >= a.min_recall),
        ("適合率", f"{s['precision']:.3f}", f">= {a.min_precision:.2f}", s["precision"] >= a.min_precision),
        ("判定の失敗", str(s["failures"]), f"<= {a.max_failures}", s["failures"] <= a.max_failures),
    ]
    ok = all(c[3] for c in checks)
    lines = [
        f"### {a.label or a.result}: {'合格' if ok else '不合格'}",
        "",
        f"判定 {s['n']} 件（取りこぼし {s['fn']}・誤検知 {s['fp']}・判定の失敗 {s['failures']}）",
        "",
        "| 指標 | 値 | 基準 | |",
        "|---|---|---|---|",
    ]
    lines += [f"| {name} | {val} | {th} | {'○' if p else '×'} |" for name, val, th, p in checks]
    if s["wrong"]:
        lines += ["", "間違えた投稿（id: 回数）: " + "、".join(f"{k}: {v}" for k, v in sorted(s["wrong"].items()))]
    text = "\n".join(lines) + "\n"
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
