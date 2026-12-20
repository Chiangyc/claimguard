"""只評估①偵測（含標籤檢查關卡），用來在接上其他代理之前先量出標籤準確度。

每筆都走 pipeline 的 _detect_with_gate（與正式流程相同：不合格會帶錯誤回饋重試，最多 3 次）。
預測逐筆寫入 eval/results/detector-<模型>.jsonl，中斷或額度用完後重跑會從上次停下的地方繼續；
已完成的部分會即時算出指標，寫入 detector-<模型>-summary.json。

指標：
  - 標籤 micro Precision / Recall / F1：全部、保留案例、自撰違規文案分開算
  - 合規文案誤報率：30 筆合規文案中，被標上任何標籤的比例
  - 產業正確率、觸發詞召回（同標籤下互為子字串即算命中）
  - 標籤檢查一次通過率、重試用盡被刪減的比例
  - 每個標籤的 P / R / F1

執行：
  python eval/eval_detector.py                 # 跑完剩下的全部
  python eval/eval_detector.py --limit 5       # 只再跑 5 筆（免費額度一天 20 次請求）
  python eval/eval_detector.py --model gemini-3.5-flash-lite
  python eval/eval_detector.py --summary-only  # 不呼叫 API，只用已有的預測重算指標
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eval.metrics import per_tag_prf, rate, tag_prf, trigger_recall  # noqa: E402

TESTSET = ROOT / "data" / "testset" / "testset.jsonl"
DEVSET = ROOT / "data" / "testset" / "devset.jsonl"
RESULTS = ROOT / "eval" / "results"


# ---------- 純函式（有測試） ----------

def group_of(item: dict) -> str:
    if item["source"] == "holdout":
        return "holdout"
    return "written_bad" if item["tags"] else "written_ok"


def predict_one(item: dict, detector, settings) -> dict:
    """對一筆文案跑偵測與標籤檢查關卡，回傳可寫入結果檔的紀錄。"""
    from claimguard.pipeline import _detect_with_gate

    trace: list[str] = []
    start = time.time()
    det = _detect_with_gate(item["text"], detector, settings, trace)
    return {
        "id": item["id"],
        "industry": det.industry,
        "tags": [h.tag for h in det.hits],
        "trigger_words": {h.tag: h.trigger_words for h in det.hits},
        "attempts": sum(line.startswith("標籤檢查：") and "重試用盡" not in line for line in trace),
        "dropped": any("重試用盡" in line for line in trace),
        "seconds": round(time.time() - start, 1),
    }


def summarize(items: list[dict], preds: dict[str, dict]) -> dict:
    """只計算已有預測的項目（呼叫失敗的不在 preds 裡，下次重跑會再試）。"""
    done = [it for it in items if it["id"] in preds]

    def prf(group: str | None) -> dict:
        sub = [it for it in done if group is None or group_of(it) == group]
        return {**tag_prf([set(it["tags"]) for it in sub], [set(preds[it["id"]]["tags"]) for it in sub]),
                "n": len(sub)}

    ok_items = [it for it in done if group_of(it) == "written_ok"]
    bad_items = [it for it in done if it["tags"]]
    return {
        "completed": len(done),
        "total": len(items),
        "tags_all": prf(None),
        "tags_holdout": prf("holdout"),
        "tags_written_bad": prf("written_bad"),
        "compliant_false_positive_rate": rate([bool(preds[it["id"]]["tags"]) for it in ok_items]),
        "compliant_n": len(ok_items),
        "industry_accuracy": rate([preds[it["id"]]["industry"] == it["industry"] for it in done]),
        "trigger_recall": trigger_recall([it["trigger_words"] for it in bad_items],
                                         [preds[it["id"]]["trigger_words"] for it in bad_items]),
        "gate_first_pass_rate": rate([preds[it["id"]]["attempts"] == 1 and not preds[it["id"]]["dropped"]
                                      for it in done]),
        "gate_dropped_rate": rate([preds[it["id"]]["dropped"] for it in done]),
        "per_tag": per_tag_prf([set(it["tags"]) for it in done], [set(preds[it["id"]]["tags"]) for it in done]),
    }


# ---------- 主程式 ----------

def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()] if path.exists() else []


def print_summary(s: dict) -> None:
    print(f"\n已完成 {s['completed']} / {s['total']} 筆")
    for key, name in [("tags_all", "全部"), ("tags_holdout", "保留案例"), ("tags_written_bad", "自撰違規")]:
        m = s[key]
        print(f"  標籤 {name}（{m['n']} 筆）：P {m['precision']}  R {m['recall']}  F1 {m['f1']}")
    print(f"  合規文案誤報率：{s['compliant_false_positive_rate']}（{s['compliant_n']} 筆）")
    print(f"  產業正確率：{s['industry_accuracy']}　觸發詞召回：{s['trigger_recall']}")
    print(f"  標籤檢查一次通過：{s['gate_first_pass_rate']}　重試用盡被刪減：{s['gate_dropped_rate']}")


def main() -> None:
    from claimguard.agents import LLMDetector
    from claimguard.config import config
    from claimguard.llm import LLMError, QuotaExhausted, complete_json
    from claimguard.pipeline import Settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="這次最多跑幾筆")
    ap.add_argument("--model", default=config.llm_model)
    ap.add_argument("--summary-only", action="store_true")
    ap.add_argument("--dev", action="store_true", help="改用開發集（調整 prompt 時用）")
    ap.add_argument("--prompt", default="detector", help="prompt 檔名，例如 detector_v1")
    args = ap.parse_args()

    items = read_jsonl(DEVSET if args.dev else TESTSET)
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"detector-{args.model}" + ("" if args.prompt == "detector" else f"-{args.prompt}") + ("-dev" if args.dev else "")
    pred_path = RESULTS / f"{name}.jsonl"
    preds = {p["id"]: p for p in read_jsonl(pred_path) if "error" not in p}

    if not args.summary_only:
        todo = [it for it in items if it["id"] not in preds][: args.limit]
        print(f"模型 {args.model}：已有 {len(preds)} 筆，這次跑 {len(todo)} 筆")
        detector = LLMDetector(llm=lambda s, u, t: complete_json(s, u, t, model=args.model), prompt=args.prompt)
        with pred_path.open("a", encoding="utf-8") as f:
            for i, it in enumerate(todo, 1):
                try:
                    rec = predict_one(it, detector, Settings())
                except QuotaExhausted as e:
                    print(f"⚠ {e}；已完成的結果都已存檔，之後重跑會接續")
                    break
                except LLMError as e:
                    rec = {"id": it["id"], "error": str(e)[:200]}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                if "error" not in rec:
                    preds[it["id"]] = rec
                print(f"  [{i}/{len(todo)}] {it['id']} {'錯誤' if 'error' in rec else rec['tags']}")

    summary = summarize(items, preds)
    (RESULTS / f"{name}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print_summary(summary)


if __name__ == "__main__":
    main()
