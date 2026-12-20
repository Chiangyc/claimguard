"""對一篇或多篇文案跑完整審查流程（真實模型與資料庫），印出報告並存成 JSON。

用法：
  python scripts/run_review.py "文案內容"
  python scripts/run_review.py --testset w-bad-03 w-bad-12

每篇都會印出這次花費（依 data/cache/spend.json 的差額）。花費上限見 .env 的 BUDGET_USD。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from claimguard.agents import LLMAnalyst, LLMDetector, LLMReviewer, LLMWriter  # noqa: E402
from claimguard.config import config  # noqa: E402
from claimguard.llm import QuotaExhausted, load_spend  # noqa: E402
from claimguard.pipeline import run_review  # noqa: E402
from claimguard.retrieval import PgVectorRetriever, load_tag_prevalence  # noqa: E402
from claimguard.schemas import Report  # noqa: E402

TESTSET = ROOT / "data/testset/testset.jsonl"
OUT_DIR = ROOT / "eval/results/reviews"


def print_report(name: str, text: str, report: Report, cost: float, seconds: float) -> None:
    print(f"\n{'=' * 60}\n{name}（{report.industry}）  風險 {report.risk}  花費 {cost:.3f} 美元  {seconds:.0f} 秒")
    print(f"原文：{text}")
    print("\n違規字詞：")
    seen = set()
    for h in report.highlights:
        f = h.finding
        if (f.tag, f.trigger_word) in seen:
            continue
        seen.add((f.tag, f.trigger_word))
        laws = "、".join(f"{r.law_name} {r.article}" for r in f.law_refs) or "（無）"
        print(f"  「{f.trigger_word}」〔{f.tag}〕{f.reason}")
        print(f"      法條：{laws}　案例：{'、'.join(f.case_ids) or '（無）'}")
    if report.rewrite:
        r = report.rewrite
        print(f"\n改寫（{'通過' if r.passed else '未通過'}，{r.rounds} 輪）：{r.text}")
        if r.unresolved:
            print(f"  未解決：{r.unresolved}")
    print("\n流程：")
    for t in report.trace:
        print(f"  {t}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("texts", nargs="*")
    ap.add_argument("--testset", nargs="*", default=[], help="測試集的 id")
    args = ap.parse_args()

    jobs = [(f"text-{i + 1}", t) for i, t in enumerate(args.texts)]
    if args.testset:
        items = {json.loads(l)["id"]: json.loads(l) for l in TESTSET.open(encoding="utf-8")}
        jobs += [(i, items[i]["text"]) for i in args.testset]

    retriever = PgVectorRetriever(config.database_url)
    prevalence = load_tag_prevalence(config.database_url)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, text in jobs:
        before, start = load_spend()["usd"], time.time()
        try:
            report = run_review(text, LLMDetector(), retriever, LLMAnalyst(), LLMWriter(), LLMReviewer(), prevalence)
        except QuotaExhausted as e:
            print(f"停止：{e}")
            break
        cost = load_spend()["usd"] - before
        print_report(name, text, report, cost, time.time() - start)
        out = {"name": name, "text": text, "cost_usd": round(cost, 4), "report": asdict(report)}
        (OUT_DIR / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n累計花費 {load_spend()['usd']:.2f} / {config.budget_usd} 美元")


if __name__ == "__main__":
    main()
