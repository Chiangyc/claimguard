import json

import scripts.import_tags as it

CASE_A = {"case_id": "a", "industry": "食品", "ad_claims": ["…保證7天瘦6公斤…護心血管…"], "violation_text": ""}
CASE_B = {"case_id": "b", "industry": "化粧品", "ad_claims": ["…活化毛囊…"], "violation_text": ""}

GOOD_A = {"case_id": "a", "hits": [{"tag": "保證承諾", "trigger_words": ["保證"]}]}
BAD_B = {"case_id": "b", "hits": [{"tag": "生髮育髮", "trigger_words": ["活化毛囊", "長出頭髮"]}]}


def test_load_results_reads_all_batches_in_order(tmp_path):
    (tmp_path / "batch_02.json").write_text(json.dumps({"results": [BAD_B]}), encoding="utf-8")
    (tmp_path / "batch_01.json").write_text(json.dumps({"results": [GOOD_A]}), encoding="utf-8")
    assert [r["case_id"] for r in it.load_results(tmp_path)] == ["a", "b"]


def test_import_results_rejects_invalid_without_repair():
    records, errors = it.import_results([CASE_A, CASE_B], [GOOD_A, BAD_B], "m", repair=False)
    assert [r["case_id"] for r in records] == ["a"]
    assert records[0]["tag_status"] == "ok" and records[0]["tag_model"] == "m"
    assert any("長出頭髮" in e for e in errors["b"])


def test_import_results_repair_drops_invalid_words():
    records, errors = it.import_results([CASE_A, CASE_B], [GOOD_A, BAD_B], "m", repair=True)
    by_id = {r["case_id"]: r for r in records}
    assert errors == {}
    assert by_id["b"]["tag_status"] == "repaired"
    assert by_id["b"]["trigger_words"] == {"生髮育髮": ["活化毛囊"]}


def test_import_results_ignores_unknown_case_ids():
    records, errors = it.import_results([CASE_A], [GOOD_A, {"case_id": "zzz", "hits": []}], "m", repair=False)
    assert [r["case_id"] for r in records] == ["a"] and errors == {}
