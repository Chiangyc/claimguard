"""匯入人工或其他模型（非 API）產生的標註，並以同一套程式驗證。

標註檔放在 data/annotations/<來源>/*.json，格式與 tag_cases.md 的輸出相同：
  {"results": [{"case_id": "...", "hits": [{"tag": "...", "trigger_words": ["..."]}]}]}

驗證規則與 tag_cases.py 相同：標籤須在 31 個之內、觸發詞須逐字出現在原文。
不合格的部分會列出來；加 --repair 則刪除不合格部分後匯入。

執行：
  python scripts/import_tags.py data/annotations/claude --model claude-opus-5-5
  python scripts/import_tags.py data/annotations/claude --model claude-opus-5-5 --repair
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.tag_cases as tc  # noqa: E402
from claimguard.validation import drop_invalid_hits  # noqa: E402


def load_results(folder: Path) -> list[dict]:
    results = []
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        results += data.get("results", [])
    return results


def import_results(cases: list[dict], results: list[dict], model: str, repair: bool) -> tuple[list[dict], dict]:
    """回傳（可寫入的紀錄, 未通過的錯誤）。"""
    by_id = {c["case_id"]: c for c in cases}
    targets = [by_id[r["case_id"]] for r in results if r.get("case_id") in by_id]
    passed, errors = tc.validate_results(targets, results)
    records = [tc.tagged_record(c, passed[c["case_id"]], "ok", model) for c in targets if c["case_id"] in passed]
    if repair:
        raw = {r["case_id"]: r for r in results}
        for cid in list(errors):
            if cid not in raw:
                continue
            c = by_id[cid]
            det = drop_invalid_hits(tc.claim_text(c), tc.merge_same_tag(tc.to_detection(raw[cid], c["industry"])))
            records.append(tc.tagged_record(c, det, "repaired", model))
            del errors[cid]
    return records, errors


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--model", required=True, help="標註來源，寫入 tag_model 欄位")
    ap.add_argument("--repair", action="store_true", help="刪除不合格部分後匯入")
    args = ap.parse_args()

    cases = [json.loads(line) for line in tc.IN_PATH.open(encoding="utf-8")]
    done = set()
    if tc.OUT_PATH.exists():
        done = {json.loads(line)["case_id"] for line in tc.OUT_PATH.open(encoding="utf-8")}
    results = [r for r in load_results(args.folder) if r.get("case_id") not in done]
    unknown = [r.get("case_id") for r in results if r.get("case_id") not in {c["case_id"] for c in cases}]
    if unknown:
        print(f"⚠ 找不到的 case_id：{unknown[:5]}…（{len(unknown)} 筆）")

    records, errors = import_results(cases, results, args.model, args.repair)
    for cid, errs in errors.items():
        print(f"✗ {cid}：{'；'.join(errs)}")
    with tc.OUT_PATH.open("a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"匯入 {len(records)} 筆，未通過 {len(errors)} 筆；目前共 {len(done) + len(records)} / {len(cases)} 筆")


if __name__ == "__main__":
    main()
