import pytest

import scripts.tag_cases as tc
from claimguard.llm import LLMError, parse_json
from claimguard.schemas import Detection, TagHit

CASE_A = {"case_id": "a", "industry": "食品", "ad_claims": ["…保證7天瘦6公斤…護心血管…"], "violation_text": ""}
CASE_B = {"case_id": "b", "industry": "化粧品", "ad_claims": ["…活化毛囊…"], "violation_text": ""}


def test_parse_json_accepts_code_fence():
    assert parse_json('```json\n{"ok": true}\n```') == {"ok": True}
    assert parse_json('{"a": 1}') == {"a": 1}
    with pytest.raises(LLMError):
        parse_json("不是 JSON")


def test_claim_text_falls_back_and_truncates():
    assert tc.claim_text({"ad_claims": [], "violation_text": "全文"}) == "全文"
    assert len(tc.claim_text({"ad_claims": ["字" * 5000]})) == tc.MAX_CLAIM_CHARS


def test_merge_same_tag():
    det = Detection("食品", [TagHit("發炎", ["消炎"]), TagHit("發炎", ["消炎", "抗發炎"])])
    assert [(h.tag, h.trigger_words) for h in tc.merge_same_tag(det).hits] == [("發炎", ["消炎", "抗發炎"])]


def test_validate_results_flags_bad_tag_missing_word_and_missing_case():
    results = [
        {"case_id": "a", "hits": [{"tag": "保證承諾", "trigger_words": ["保證"]},
                                  {"tag": "三高心血管", "trigger_words": ["護心血管"]}]},
        {"case_id": "b", "hits": [{"tag": "神奇功效", "trigger_words": ["活化毛囊"]}]},
    ]
    passed, errors = tc.validate_results([CASE_A, CASE_B, {**CASE_B, "case_id": "c"}], results)
    assert set(passed) == {"a"}
    assert any("神奇功效" in e for e in errors["b"])
    assert errors["c"] == ["沒有回傳這筆案例"]


def test_tag_batch_retries_then_repairs(monkeypatch):
    calls = []

    def fake_llm(cases, feedback=None):
        calls.append(([c["case_id"] for c in cases], feedback))
        if feedback is None:  # 第一次批次：a 正確、b 觸發詞不在原文
            return [
                {"case_id": "a", "hits": [{"tag": "保證承諾", "trigger_words": ["保證"]}]},
                {"case_id": "b", "hits": [{"tag": "生髮育髮", "trigger_words": ["活化毛囊", "生髮"]}]},
            ]
        # 重送 b：仍然附了一個不存在的詞
        return [{"case_id": "b", "hits": [{"tag": "生髮育髮", "trigger_words": ["活化毛囊", "長髮"]}]}]

    monkeypatch.setattr(tc, "call_llm", fake_llm)
    records = {r["case_id"]: r for r in tc.tag_batch([CASE_A, CASE_B], "fake")}

    assert records["a"]["tag_status"] == "ok" and records["a"]["tags"] == ["保證承諾"]
    assert records["b"]["tag_status"] == "repaired"
    assert records["b"]["trigger_words"] == {"生髮育髮": ["活化毛囊"]}
    assert calls[1][0] == ["b"] and "生髮" in calls[1][1]["b"][0]


def test_tag_batch_retry_success(monkeypatch):
    def fake_llm(cases, feedback=None):
        if feedback is None:
            return []  # 批次沒回傳任何結果
        return [{"case_id": cases[0]["case_id"], "hits": []}]

    monkeypatch.setattr(tc, "call_llm", fake_llm)
    records = tc.tag_batch([CASE_A], "fake")
    assert records[0]["tag_status"] == "retried" and records[0]["tags"] == []


def test_daily_quota_detection():
    from claimguard.llm import is_daily_quota
    assert is_daily_quota('{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}')
    assert is_daily_quota("Generate content requests per day limit exceeded")
    assert not is_daily_quota("Generate content requests per minute limit exceeded")


def test_tag_batch_stops_on_quota(monkeypatch):
    from claimguard.llm import QuotaExhausted

    def fake_llm(cases, feedback=None):
        raise QuotaExhausted("用完了")

    monkeypatch.setattr(tc, "call_llm", fake_llm)
    with pytest.raises(QuotaExhausted):
        tc.tag_batch([CASE_A], "fake")
