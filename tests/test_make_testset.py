import json
from pathlib import Path

import scripts.build_index as bi
import scripts.make_testset as mt


def case(cid, industry, tags=("燃脂瘦身",), model=mt.GOLD_MODEL):
    return {"case_id": cid, "industry": industry, "ad_claims": ["…甩油…"], "tags": list(tags),
            "trigger_words": {t: ["甩油"] for t in tags}, "tag_model": model}


def test_pick_holdout_is_stratified_deterministic_and_filtered():
    cases = ([case(f"f{i}", "食品") for i in range(10)]
             + [case(f"c{i}", "化粧品") for i in range(5)]
             + [case("empty", "食品", tags=()), case("gem", "食品", model="gemini"), case("dup", "食品")])
    sims = {"dup": 0.99}
    a = mt.pick_holdout(cases, {"食品": 3, "化粧品": 2, "藥品": 1}, sims, seed=1)
    b = mt.pick_holdout(list(reversed(cases)), {"食品": 3, "化粧品": 2, "藥品": 1}, sims, seed=1)
    assert [c["case_id"] for c in a] == [c["case_id"] for c in b]  # 與輸入順序無關
    assert sum(c["industry"] == "食品" for c in a) == 3 and sum(c["industry"] == "化粧品" for c in a) == 2
    assert not {"empty", "gem", "dup"} & {c["case_id"] for c in a}


def test_max_similarity_finds_nearest_other():
    sims = mt.max_similarity({"a": [1, 0], "b": [0.9, 0.1], "c": [0, 1]})
    assert sims["a"] > 0.99 and round(sims["c"], 3) == round(0.1 / (0.82 ** 0.5), 3)


def test_validate_item_checks_words_tags_and_industry():
    ok = {"id": "x", "industry": "食品", "text": "保證7天瘦", "tags": ["保證承諾"], "trigger_words": {"保證承諾": ["保證"]}}
    assert mt.validate_item(ok) == []
    assert mt.validate_item({**ok, "trigger_words": {"保證承諾": ["無效退費"]}})
    assert mt.validate_item({**ok, "industry": "化妝品"})
    assert mt.validate_item({**ok, "tags": ["保證承諾", "燃脂瘦身"]})


def test_exclude_holdout():
    cases = [case("a", "食品"), case("b", "食品")]
    assert [c["case_id"] for c in bi.exclude_holdout(cases, {"b"})] == ["a"]


def test_committed_testset_is_valid_and_disjoint_from_index():
    """實際的測試集檔案：每筆通過驗證、id 不重複、保留案例與 holdout_ids.txt 一致。"""
    root = Path(__file__).resolve().parent.parent / "data" / "testset"
    items = [json.loads(line) for line in (root / "testset.jsonl").open(encoding="utf-8")]
    assert len({it["id"] for it in items}) == len(items)
    assert all(mt.validate_item(it) == [] for it in items)
    holdout = {it["id"] for it in items if it["source"] == "holdout"}
    assert holdout == bi.read_holdout_ids(root / "holdout_ids.txt")
