from claimguard.agents import LLMDetector, build_detector_prompt, parse_detection
from claimguard.pipeline import Settings, _detect_with_gate
from claimguard.tags import ALL_TAGS

TEXT = "專利配方，保證7天瘦5公斤，醫師推薦。"


def test_detector_prompt_lists_all_tags_and_industries():
    system = LLMDetector(llm=lambda *a: {}).system
    assert all(f"- {t}：" in system for t in ALL_TAGS)
    assert all(i in system for i in ("食品", "化粧品", "藥品", "醫療器材"))


def test_build_detector_prompt_with_feedback():
    assert build_detector_prompt(TEXT, []) == f"文案：\n{TEXT}"
    user = build_detector_prompt(TEXT, ["觸發詞「暴瘦」不在原文中"])
    assert user.endswith("請修正：\n- 觸發詞「暴瘦」不在原文中")


def test_parse_detection_merges_and_tolerates_bad_shapes():
    data = {"industry": " 化妝品 ", "hits": [
        {"tag": "保證承諾", "trigger_words": ["保證", " 保證 ", 3, ""]},
        {"tag": "保證承諾", "trigger_words": ["保證7天瘦5公斤"]},
        "壞資料",
        {"tag": "醫師專家"},
    ]}
    det = parse_detection(data)
    assert det.industry == "化粧品"
    assert [(h.tag, h.trigger_words) for h in det.hits] == [
        ("保證承諾", ["保證", "保證7天瘦5公斤"]), ("醫師專家", [])]
    assert parse_detection(["不是物件"]).hits == []


def test_detector_retries_through_tag_gate():
    """第一次輸出有不在原文的觸發詞，關卡退回後第二次修正。"""
    calls = []

    def fake_llm(system, user, temperature):
        calls.append(user)
        if len(calls) == 1:
            return {"industry": "食品", "hits": [{"tag": "燃脂瘦身", "trigger_words": ["暴瘦"]}]}
        return {"industry": "食品", "hits": [{"tag": "燃脂瘦身", "trigger_words": ["7天瘦5公斤"]},
                                             {"tag": "醫師專家", "trigger_words": ["醫師推薦"]}]}

    trace: list[str] = []
    det = _detect_with_gate(TEXT, LLMDetector(llm=fake_llm), Settings(), trace)
    assert [h.tag for h in det.hits] == ["燃脂瘦身", "醫師專家"]
    assert "暴瘦" in calls[1] and "通過（第 2 次）" in trace[-1]


# ---------- 分析代理 ----------

from claimguard.agents import EvidenceIndex, LLMAnalyst, build_analyst_prompt, parse_findings  # noqa: E402
from claimguard.pipeline import _analyze_with_gate  # noqa: E402
from claimguard.schemas import Case, Detection, Evidence, LawArticle, TagHit  # noqa: E402
from claimguard.validation import check_citations  # noqa: E402

DET = Detection("食品", [TagHit("燃脂瘦身", ["7天瘦5公斤"]), TagHit("醫師專家", ["醫師推薦"])])
L28 = LawArticle("食品安全衛生管理法", "28", "不得有不實、誇張或易生誤解之情形。")
L45 = LawArticle("食品安全衛生管理法", "45", "處新臺幣四萬元以上四百萬元以下罰鍰。")
ATT_P1 = LawArticle("食品準則", "附件一", "第一頁")
ATT_P2 = LawArticle("食品準則", "附件一", "第二頁")
CASE = Case("tp-1", "纖體茶", "宣稱七天瘦身", "食安法第28條", "2026-01-01", "u")
EVIDENCE = [
    Evidence("燃脂瘦身", cases=[CASE], laws=[L28, L45, ATT_P1]),
    Evidence("醫師專家", cases=[], laws=[L28, L45, ATT_P2], no_precedent=True),
]


def test_evidence_index_dedups_and_merges_attachment_pages():
    idx = EvidenceIndex(EVIDENCE)
    assert list(idx.laws) == ["L1", "L2", "L3"] and list(idx.cases) == ["C1"]
    assert idx.laws["L3"].text == "第一頁\n第二頁"
    assert idx.law_ref("L2").article == "45" and idx.case_id("C1") == "tp-1"


def test_build_analyst_prompt_lists_ids_per_tag():
    idx = EvidenceIndex(EVIDENCE)
    p = build_analyst_prompt(TEXT, DET, EVIDENCE, idx, ["缺少「醫師推薦」（醫師專家）的分析"])
    assert "L1 食品安全衛生管理法 第28條：" in p and "L3 食品準則 附件一：" in p
    assert "C1 〔纖體茶〕宣稱七天瘦身（裁處依據：食安法第28條）" in p
    assert "- 標籤「燃脂瘦身」：觸發詞 「7天瘦5公斤」；相關法條 L1、L2、L3；相似案例 C1" in p
    assert "- 標籤「醫師專家」：觸發詞 「醫師推薦」；相關法條 L1、L2、L3；相似案例 無相似案例" in p
    assert p.endswith("- 缺少「醫師推薦」（醫師專家）的分析")


def test_parse_findings_maps_ids_and_unknown_ids_fail_citation_check():
    idx = EvidenceIndex(EVIDENCE)
    data = {"findings": [
        {"trigger_word": "7天瘦5公斤", "tag": "燃脂瘦身", "reason": "誇大", "laws": ["L1", "L1", "L9"], "cases": ["C1"]},
        {"trigger_word": "醫師推薦", "tag": "醫師專家", "reason": "背書", "laws": ["L1"], "cases": ["C7"]},
        "壞資料",
    ]}
    fs = parse_findings(data, idx)
    assert [(r.law_name, r.article) for r in fs[0].law_refs] == [
        ("食品安全衛生管理法", "28"), ("編號 L9", "?")]
    assert fs[0].case_ids == ["tp-1"]
    errors = check_citations(fs, EVIDENCE)
    assert any("編號 L9" in e for e in errors) and any("編號 C7" in e for e in errors)
    assert parse_findings(None, idx) == []


def test_analyst_retries_through_faithfulness_gate():
    calls = []

    def fake_llm(system, user, temperature):
        calls.append(user)
        f1 = {"trigger_word": "7天瘦5公斤", "tag": "燃脂瘦身", "reason": "誇大", "laws": ["L1"], "cases": ["C1"]}
        if len(calls) == 1:  # 漏了「醫師推薦」
            return {"findings": [f1]}
        return {"findings": [f1, {"trigger_word": "醫師推薦", "tag": "醫師專家", "reason": "背書", "laws": ["L1"]}]}

    trace: list[str] = []
    fs = _analyze_with_gate(TEXT, DET, EVIDENCE, LLMAnalyst(llm=fake_llm), Settings(), trace)
    assert len(fs) == 2 and "缺少「醫師推薦」（醫師專家）的分析" in calls[1]
    assert trace[-1] == "忠實度檢查：通過（第 2 次）"


def test_case_claims_strips_boilerplate():
    from claimguard.agents import case_claims
    raw = "受處分人某某股份有限公司於官網（網址：https://x）刊登「某茶」食品廣告，內容述及略以：「…七天瘦…」"
    assert case_claims(raw) == "…七天瘦…」"
    assert case_claims("宣稱七天瘦身") == "宣稱七天瘦身"


# ---------- 寫手與審查員 ----------

from claimguard.agents import (  # noqa: E402
    LLMReviewer, LLMWriter, _load_prompt, build_reviewer_prompt, build_writer_prompt,
    parse_candidates, parse_verdict,
)
from claimguard.schemas import Finding  # noqa: E402


def test_prompts_include_shared_allowed_wording_without_placeholder():
    for name in ("detector", "writer", "reviewer"):
        p = _load_prompt(name)
        assert "{{" not in p and "幫助維持消化道機能" in p and "緊緻毛孔" in p and "<!--" not in p


def test_build_writer_prompt_lists_findings_and_feedback():
    fs = [Finding("7天瘦5公斤", "立即速效", "數字化功效")]
    p = build_writer_prompt(TEXT, fs, ["改寫仍含觸發詞：7天瘦5公斤"])
    assert p.startswith(f"原文：\n{TEXT}")
    assert "- 「7天瘦5公斤」（立即速效）：數字化功效" in p
    assert p.endswith("- 改寫仍含觸發詞：7天瘦5公斤")


def test_parse_candidates_dedups_and_drops_bad():
    assert parse_candidates({"candidates": [" A ", "A", "", 3, "B"]}) == ["A", "B"]
    assert parse_candidates("壞資料") == []


def test_writer_calls_llm_with_creative_temperature():
    seen = {}

    def fake(system, user, temperature):
        seen["t"] = temperature
        return {"candidates": ["合規版"]}
    assert LLMWriter(llm=fake).rewrite(TEXT, [], []) == ["合規版"]
    from claimguard.config import config
    assert seen["t"] == config.temp_creative


def test_build_reviewer_prompt_dedups_laws_and_hides_original():
    laws = [L28, L45, L28, ATT_P1]
    p = build_reviewer_prompt("均衡飲食，營養補給", laws)
    assert p.count("第28條") == 1 and "食品準則 附件一：第一頁" in p
    assert p.endswith("## 改寫稿\n均衡飲食，營養補給") and TEXT not in p


def test_parse_verdict_only_counts_phrases_in_candidate():
    cand = "每天一包，幫助維持消化道機能，輕盈每一天。"
    assert parse_verdict({"passed": True, "problems": []}, cand) == (True, "")
    # 列出的問題字句在改寫稿中 → 不通過，即使 passed 寫 true
    ok, reason = parse_verdict({"passed": True, "problems": [{"phrase": "輕盈每一天", "issue": "暗示瘦身"}]}, cand)
    assert not ok and reason == "「輕盈每一天」暗示瘦身"
    # 問題字句不在改寫稿中 → 不採計，但模型判定不通過仍不通過
    ok, reason = parse_verdict({"passed": False, "problems": [{"phrase": "7天瘦", "issue": "數字"}]}, cand)
    assert not ok and "未指出" in reason
    # 模型說通過、但列的字句都不存在 → 通過
    assert parse_verdict({"passed": True, "problems": [{"phrase": "不存在", "issue": "x"}]}, cand)[0]
    assert parse_verdict(None, cand)[0] is False


def test_rewrite_loop_with_real_writer_and_reviewer_parsing():
    """寫手第 1 輪留下觸發詞 → 程式退回；第 2 輪審查員退回；第 3 輪通過。"""
    from claimguard.pipeline import _rewrite_loop
    outputs = iter([
        {"candidates": ["保證輕盈，7天瘦5公斤"]},
        {"candidates": ["一週輕盈有感"]},
        {"candidates": ["每天一包，營養補給"]},
    ])
    verdicts = iter([
        {"passed": False, "problems": [{"phrase": "一週輕盈有感", "issue": "仍為數字化時間效果"}]},
        {"passed": True, "problems": []},
    ])
    writer_users = []

    def wfake(s, u, t):
        writer_users.append(u)
        return next(outputs)

    trace: list[str] = []
    fs = [Finding("7天瘦5公斤", "立即速效", "數字化功效")]
    res = _rewrite_loop(TEXT, fs, ["7天瘦5公斤"], [L28], LLMWriter(llm=wfake),
                        LLMReviewer(llm=lambda s, u, t: next(verdicts)), Settings(), trace)
    assert res.passed and res.rounds == 3 and res.text == "每天一包，營養補給"
    assert "改寫仍含觸發詞：7天瘦5公斤" in writer_users[1]
    assert "「一週輕盈有感」仍為數字化時間效果" in writer_users[2]
