"""建立評估用的測試集 data/testset/testset.jsonl。

測試集由兩部分組成：
  1. 保留案例（holdout）：從已標註的裁罰案例中，依產業分層抽樣（固定亂數種子）。
     這些案例會從向量索引中排除（build_index.py 讀 holdout_ids.txt），避免檢索時找到「自己」。
     與其他案例幾乎相同的（embedding 相似度 ≥ NEAR_DUP）不抽，以免同一則廣告的重複處分洩漏答案。
     標準答案沿用案例標註（只取 claude-opus-5-5 標註、且至少一個標籤的案例，標準較一致）。
  2. 自撰文案（written.jsonl，人工撰寫）：
     - 合規文案：只用認定準則「通常得使用之詞句」，標準答案為沒有標籤（量測誤報）
     - 違規文案：完整的一段廣告，合規句與違規句混在一起（量測真實輸入）

每行輸出：{"id", "source", "industry", "text", "tags", "trigger_words"}

執行：python scripts/make_testset.py
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from claimguard.validation import check_detection  # noqa: E402
from claimguard.schemas import Detection, TagHit  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
TESTSET_DIR = ROOT / "data" / "testset"
CACHE_PATH = ROOT / "data" / "cache" / "embeddings-gemini-embedding-2-768.json"

SEED = 20261220
QUOTA = {"食品": 30, "化粧品": 15, "醫療器材": 4, "藥品": 1}
# 開發集：調整 prompt 時用來檢查效果，避免直接對測試集調整。從保留案例以外的案例抽，仍在檢索資料庫中
DEV_QUOTA = {"食品": 12, "化粧品": 6, "醫療器材": 1, "藥品": 1}
DEV_SEED = SEED + 1
GOLD_MODEL = "claude-opus-5-5"
NEAR_DUP = 0.95


# ---------- 純函式（有測試） ----------

def case_text(case: dict) -> str:
    return "\n".join(case.get("ad_claims") or []) or case.get("violation_text", "")


def max_similarity(vectors: dict[str, list[float]]) -> dict[str, float]:
    """每個 id 與其他 id 的最大餘弦相似度。"""
    import numpy as np
    ids = list(vectors)
    m = np.array([vectors[i] for i in ids], dtype=float)
    m /= np.linalg.norm(m, axis=1, keepdims=True)
    sim = m @ m.T
    np.fill_diagonal(sim, -1.0)
    return dict(zip(ids, sim.max(axis=1).tolist()))


def pick_holdout(cases: list[dict], quota: dict[str, int], max_sim: dict[str, float],
                 seed: int = SEED) -> list[dict]:
    """依產業分層抽樣；只抽有標籤、由 GOLD_MODEL 標註、且非近似重複的案例。"""
    rng = random.Random(seed)
    picked = []
    for industry, n in quota.items():
        pool = [c for c in cases
                if c["industry"] == industry and c.get("tags") and c.get("tag_model") == GOLD_MODEL
                and max_sim.get(c["case_id"], 0.0) < NEAR_DUP]
        pool.sort(key=lambda c: c["case_id"])
        picked += rng.sample(pool, min(n, len(pool)))
    return picked


def holdout_item(case: dict) -> dict:
    return {"id": case["case_id"], "source": "holdout", "industry": case["industry"],
            "text": case_text(case), "tags": case["tags"], "trigger_words": case["trigger_words"]}


def validate_item(item: dict) -> list[str]:
    """測試集本身也要通過程式驗證：產業、標籤合法，觸發詞逐字出現在文案。"""
    det = Detection(item["industry"], [TagHit(t, item["trigger_words"].get(t, [])) for t in item["tags"]])
    errors = check_detection(item["text"], det)
    if set(item["trigger_words"]) != set(item["tags"]):
        errors.append("tags 與 trigger_words 的標籤不一致")
    return errors


# ---------- 主程式 ----------

def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]


def main() -> None:
    from scripts.build_index import case_embed_text, text_key

    cases = read_jsonl(PROCESSED / "cases_tagged.jsonl")
    cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    vectors = {c["case_id"]: cache[text_key(case_embed_text(c))] for c in cases}
    holdout = pick_holdout(cases, QUOTA, max_similarity(vectors))  # 與先前相同 seed，結果不變
    written = read_jsonl(TESTSET_DIR / "written.jsonl")

    items = [holdout_item(c) for c in holdout] + written
    bad = {it["id"]: e for it in items if (e := validate_item(it))}
    if bad:
        for k, e in bad.items():
            print(f"✗ {k}：{'；'.join(e)}")
        sys.exit(1)

    with (TESTSET_DIR / "testset.jsonl").open("w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    (TESTSET_DIR / "holdout_ids.txt").write_text("\n".join(c["case_id"] for c in holdout) + "\n", encoding="utf-8")

    held = {c["case_id"] for c in holdout}
    max_sim = max_similarity(vectors)
    dev = pick_holdout([c for c in cases if c["case_id"] not in held], DEV_QUOTA, max_sim, seed=DEV_SEED)
    with (TESTSET_DIR / "devset.jsonl").open("w", encoding="utf-8") as f:
        for c in dev:
            f.write(json.dumps(holdout_item(c), ensure_ascii=False) + "\n")
    print(f"開發集 {len(dev)} 筆（不與測試集重疊）")

    by = {}
    for it in items:
        key = (it["source"], it["industry"], "有標籤" if it["tags"] else "無標籤")
        by[key] = by.get(key, 0) + 1
    print(f"測試集 {len(items)} 筆（保留案例 {len(holdout)}、自撰 {len(written)}）")
    for k, v in sorted(by.items()):
        print("  ", k, v)


if __name__ == "__main__":
    main()
