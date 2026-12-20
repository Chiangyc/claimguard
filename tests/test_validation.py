from claimguard.schemas import Case, Detection, Evidence, Finding, LawArticle, LawRef, TagHit
from claimguard.validation import (
    check_citations, check_detection, drop_invalid_hits, find_spans, remaining_triggers,
)

TEXT = "本產品採用獨家奈米技術，保證三天甩油，保證有效。"


def test_find_spans_all_occurrences():
    assert find_spans(TEXT, "保證") == [(12, 14), (19, 21)]
    assert find_spans(TEXT, "不存在") == []
    assert find_spans(TEXT, "  ") == []


def test_check_detection_passes_valid_hits():
    det = Detection("食品", [TagHit("保證承諾", ["保證"]), TagHit("燃脂瘦身", ["甩油"])])
    assert check_detection(TEXT, det) == []


def test_check_detection_flags_unknown_tag_and_missing_word():
    det = Detection("食品", [TagHit("神奇功效", ["保證"]), TagHit("燃脂瘦身", ["暴瘦"])])
    errors = check_detection(TEXT, det)
    assert any("神奇功效" in e for e in errors)
    assert any("暴瘦" in e for e in errors)


def test_check_detection_flags_unknown_industry():
    assert check_detection(TEXT, Detection("化粧品", [])) == []
    errors = check_detection(TEXT, Detection("化妝品", []))  # 與資料庫用字不同，檢索會查不到
    assert len(errors) == 1 and "化妝品" in errors[0]


def test_drop_invalid_hits_keeps_only_verifiable():
    det = Detection("食品", [TagHit("神奇功效", ["保證"]), TagHit("燃脂瘦身", ["甩油", "暴瘦"])])
    cleaned = drop_invalid_hits(TEXT, det)
    assert [(h.tag, h.trigger_words) for h in cleaned.hits] == [("燃脂瘦身", ["甩油"])]


def test_check_citations():
    evidence = [Evidence(
        tag="燃脂瘦身",
        cases=[Case("c1", "某茶", "宣稱甩油", "食安法", "2024-01", "https://example.com")],
        laws=[LawArticle("食品安全衛生管理法", "28", "…")],
    )]
    good = [Finding("甩油", "燃脂瘦身", "…", [LawRef("食品安全衛生管理法", "28")], ["c1"])]
    bad = [Finding("甩油", "燃脂瘦身", "…", [LawRef("藥事法", "999")], ["c9"])]
    assert check_citations(good, evidence) == []
    assert len(check_citations(bad, evidence)) == 2


def test_remaining_triggers():
    assert remaining_triggers("有助維持健康體態", ["保證", "甩油"]) == []
    assert remaining_triggers("保證維持體態", ["保證", "甩油", "保證"]) == ["保證"]


def test_check_coverage_and_complete_findings():
    from claimguard.validation import PENDING_REASON, check_coverage, complete_findings
    det = Detection("食品", [TagHit("保證承諾", ["保證"]), TagHit("燃脂瘦身", ["甩油"])])
    ev = [Evidence("保證承諾", laws=[LawArticle("食安法", "28", "")]), Evidence("燃脂瘦身")]
    findings = [
        Finding("保證", "保證承諾", "絕對化用語"),               # 有法條可引卻沒引
        Finding("甩油", "燃脂瘦身", "誇大"),                    # 該標籤沒有檢索到法條，不要求引用
        Finding("奈米", "唯一第一", "不在偵測結果"),
    ]
    errors = check_coverage(findings, det, ev)
    assert errors == ["「保證」沒有引用任何法條", "「奈米」（唯一第一）不在偵測結果中，不可分析"]
    assert "缺少「甩油」（燃脂瘦身）的分析" in check_coverage(findings[:1], det, ev)

    done = complete_findings(findings[:1] + findings[2:], det)
    assert [(f.tag, f.trigger_word, f.reason) for f in done] == [
        ("保證承諾", "保證", "絕對化用語"), ("燃脂瘦身", "甩油", PENDING_REASON)]
