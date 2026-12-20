"""用 LLM 為裁罰案例標註違規標籤，並以程式驗證結果。

前一步：python scripts/fetch_cases.py（產生 data/processed/cases.jsonl）

流程：
  1. 讀入 cases.jsonl，略過 cases_tagged.jsonl 中已標過的（可中斷後續跑）
  2. 每次送 BATCH_SIZE 筆給 LLM 標註
  3. 程式驗證：標籤必須在 31 個之內、觸發詞必須逐字出現在原文
     不合格的案例單獨重送一次並附上錯誤訊息；仍不合格就只保留通過驗證的部分
  4. 逐批寫入 data/processed/cases_tagged.jsonl

執行：
  python scripts/tag_cases.py              # 全部
  python scripts/tag_cases.py --limit 10   # 只標前 10 筆（試跑）
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claimguard.schemas import Detection, TagHit  # noqa: E402
from claimguard.validation import check_detection, drop_invalid_hits  # noqa: E402

IN_PATH = ROOT / "data" / "processed" / "cases.jsonl"
OUT_PATH = ROOT / "data" / "processed" / "cases_tagged.jsonl"
PROMPT_PATH = ROOT / "claimguard" / "prompts" / "tag_cases.md"
BATCH_SIZE = 5
MAX_CLAIM_CHARS = 2000  # 太長的原文截斷，控制 token 用量


# ---------- 純函式（有測試） ----------

def claim_text(case: dict) -> str:
    """要標註的原文：抽出的廣告原文片段；抽不到時用違規情節全文。"""
    text = "\n".join(case.get("ad_claims") or []) or case.get("violation_text", "")
    return text[:MAX_CLAIM_CHARS]


def build_user_prompt(cases: list[dict], feedback: dict[str, list[str]] | None = None) -> str:
    items = []
    for c in cases:
        item = {"case_id": c["case_id"], "industry": c["industry"], "text": claim_text(c)}
        if feedback and feedback.get(c["case_id"]):
            item["上一次的錯誤"] = feedback[c["case_id"]]
        items.append(item)
    return "請標註以下案例：\n" + json.dumps(items, ensure_ascii=False, indent=1)


def to_detection(result: dict, industry: str) -> Detection:
    hits = []
    for h in result.get("hits") or []:
        words = [w for w in (h.get("trigger_words") or []) if isinstance(w, str)]
        hits.append(TagHit(tag=str(h.get("tag", "")), trigger_words=words))
    return Detection(industry=industry, hits=hits)


def merge_same_tag(det: Detection) -> Detection:
    """同一標籤出現多次時合併，觸發詞去重。"""
    merged: dict[str, list[str]] = {}
    for h in det.hits:
        merged.setdefault(h.tag, [])
        merged[h.tag] += [w for w in h.trigger_words if w not in merged[h.tag]]
    return Detection(det.industry, [TagHit(t, ws) for t, ws in merged.items()])


def tagged_record(case: dict, det: Detection, status: str, model: str) -> dict:
    return {
        **case,
        "tags": [h.tag for h in det.hits],
        "trigger_words": {h.tag: h.trigger_words for h in det.hits},
        "tag_status": status,  # ok：一次通過；retried：重送後通過；repaired：刪掉不合格部分
        "tag_model": model,
    }


def validate_results(cases: list[dict], results: list[dict]) -> tuple[dict[str, Detection], dict[str, list[str]]]:
    """對每筆結果做程式驗證。回傳（通過的偵測結果, 未通過的錯誤訊息）。"""
    by_id = {r.get("case_id"): r for r in results if isinstance(r, dict)}
    passed, errors = {}, {}
    for c in cases:
        r = by_id.get(c["case_id"])
        if r is None:
            errors[c["case_id"]] = ["沒有回傳這筆案例"]
            continue
        det = merge_same_tag(to_detection(r, c["industry"]))
        errs = check_detection(claim_text(c), det)
        if errs:
            errors[c["case_id"]] = errs
        else:
            passed[c["case_id"]] = det
    return passed, errors


# ---------- 執行 ----------

def call_llm(cases: list[dict], feedback: dict[str, list[str]] | None = None) -> list[dict]:
    from claimguard.llm import complete_json
    from claimguard.config import config

    system = PROMPT_PATH.read_text(encoding="utf-8")
    data = complete_json(system, build_user_prompt(cases, feedback), config.temp_stable)
    return data.get("results", []) if isinstance(data, dict) else []


def tag_batch(cases: list[dict], model: str) -> list[dict]:
    from claimguard.llm import QuotaExhausted

    try:
        results = call_llm(cases)
    except QuotaExhausted:
        raise
    except Exception as e:
        print(f"  ⚠ 批次失敗，改逐筆重送：{e}", file=sys.stderr)
        results = []
    passed, errors = validate_results(cases, results)
    status = {cid: "ok" for cid in passed}
    raw_by_id = {r.get("case_id"): r for r in results if isinstance(r, dict)}

    # 不合格的逐筆重送一次，附上錯誤訊息
    for c in [c for c in cases if c["case_id"] in errors]:
        cid = c["case_id"]
        try:
            retry = call_llm([c], {cid: errors[cid]})
        except QuotaExhausted:
            raise
        except Exception as e:
            print(f"  ⚠ {cid} 重送失敗：{e}", file=sys.stderr)
            retry = []
        p2, e2 = validate_results([c], retry)
        if cid in p2:
            passed[cid], status[cid] = p2[cid], "retried"
            continue
        source = (retry[0] if retry else None) or raw_by_id.get(cid)
        if source is None:
            continue  # 完全沒有結果，下次執行時再試
        det = drop_invalid_hits(claim_text(c), merge_same_tag(to_detection(source, c["industry"])))
        passed[cid], status[cid] = det, "repaired"

    return [tagged_record(c, passed[c["case_id"]], status[c["case_id"]], model)
            for c in cases if c["case_id"] in passed]


def main() -> None:
    from claimguard.config import config
    from claimguard.llm import QuotaExhausted

    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="最多標註幾筆（0 = 全部）")
    args = ap.parse_args()

    cases = [json.loads(line) for line in IN_PATH.open(encoding="utf-8")]
    done = set()
    if OUT_PATH.exists():
        done = {json.loads(line)["case_id"] for line in OUT_PATH.open(encoding="utf-8")}
    todo = [c for c in cases if c["case_id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"共 {len(cases)} 筆，已標註 {len(done)} 筆，本次標註 {len(todo)} 筆（模型：{config.llm_model}）")

    start = time.time()
    with OUT_PATH.open("a", encoding="utf-8") as f:
        for i in range(0, len(todo), BATCH_SIZE):
            batch = todo[i:i + BATCH_SIZE]
            try:
                records = tag_batch(batch, config.llm_model)
            except QuotaExhausted as e:
                print(f"⚠ {e}。已完成的結果都已保存，下次執行會從這裡繼續。")
                break
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            n = min(i + BATCH_SIZE, len(todo))
            print(f"  {n}/{len(todo)}  {time.time() - start:.0f}s", flush=True)
    print(f"完成 → {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
