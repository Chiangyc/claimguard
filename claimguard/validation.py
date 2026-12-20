"""程式驗證（Rule-based Validation）。

需要精確答案的檢查都在這裡，不交給 LLM 判斷：
字詞位置、標籤是否合法、改寫是否還有觸發詞、引用是否存在。
"""

from __future__ import annotations

from .schemas import Detection, Evidence, Finding
from .tags import ALL_TAGS, INDUSTRIES


def find_spans(text: str, word: str) -> list[tuple[int, int]]:
    """找出 word 在 text 中所有出現的位置（不重疊）。"""
    word = word.strip()
    if not word or not text:
        return []
    spans, start = [], 0
    while (idx := text.find(word, start)) != -1:
        spans.append((idx, idx + len(word)))
        start = idx + len(word)
    return spans


def check_detection(text: str, detection: Detection) -> list[str]:
    """關卡 1：產業與標籤必須在定義清單內，觸發詞必須真的出現在原文。回傳錯誤訊息清單。"""
    errors = []
    if detection.industry not in INDUSTRIES:
        errors.append(f"產業「{detection.industry}」不在 {'、'.join(INDUSTRIES)} 之內")
    for hit in detection.hits:
        if hit.tag not in ALL_TAGS:
            errors.append(f"標籤「{hit.tag}」不在定義清單內")
        if not hit.trigger_words:
            errors.append(f"標籤「{hit.tag}」沒有觸發詞")
        for word in hit.trigger_words:
            if not find_spans(text, word):
                errors.append(f"觸發詞「{word}」不在原文中")
    return errors


def drop_invalid_hits(text: str, detection: Detection) -> Detection:
    """重試仍失敗時的保守處理：只留下合法標籤與真的存在的觸發詞。"""
    hits = []
    for hit in detection.hits:
        if hit.tag not in ALL_TAGS:
            continue
        words = [w for w in hit.trigger_words if find_spans(text, w)]
        if words:
            hits.append(type(hit)(tag=hit.tag, trigger_words=words))
    return Detection(industry=detection.industry, hits=hits)


def check_citations(findings: list[Finding], evidence: list[Evidence]) -> list[str]:
    """關卡 3（忠實度）：引用的條號必須是這次檢索到的條文，案例必須是這次檢索到的案例。"""
    laws = {(a.law_name, a.article) for e in evidence for a in e.laws}
    cases = {c.case_id for e in evidence for c in e.cases}
    errors = []
    for f in findings:
        for ref in f.law_refs:
            if (ref.law_name, ref.article) not in laws:
                errors.append(f"「{f.trigger_word}」引用的 {ref.law_name} 第 {ref.article} 條不在檢索結果中")
        for cid in f.case_ids:
            if cid not in cases:
                errors.append(f"「{f.trigger_word}」引用的案例 {cid} 不在檢索結果中")
    return errors


def strip_invalid_citations(findings: list[Finding], evidence: list[Evidence]) -> list[Finding]:
    """重試仍失敗時的保守處理：刪掉無法驗證的引用。"""
    laws = {(a.law_name, a.article) for e in evidence for a in e.laws}
    cases = {c.case_id for e in evidence for c in e.cases}
    for f in findings:
        f.law_refs = [r for r in f.law_refs if (r.law_name, r.article) in laws]
        f.case_ids = [c for c in f.case_ids if c in cases]
    return findings


PENDING_REASON = "分析未能通過檢查，請人工確認。"


def check_coverage(findings: list[Finding], detection: Detection, evidence: list[Evidence]) -> list[str]:
    """關卡 3（完整性）：每個觸發詞都要有分析、不可分析偵測結果以外的字詞；
    該標籤有檢索到法條時，至少要引用一條。"""
    pairs = {(h.tag, w) for h in detection.hits for w in h.trigger_words}
    has_laws = {e.tag for e in evidence if e.laws}
    seen = set()
    errors = []
    for f in findings:
        key = (f.tag, f.trigger_word)
        if key not in pairs:
            errors.append(f"「{f.trigger_word}」（{f.tag}）不在偵測結果中，不可分析")
            continue
        seen.add(key)
        if f.tag in has_laws and not f.law_refs:
            errors.append(f"「{f.trigger_word}」沒有引用任何法條")
    for tag, word in sorted(pairs - seen):
        errors.append(f"缺少「{word}」（{tag}）的分析")
    return errors


def complete_findings(findings: list[Finding], detection: Detection) -> list[Finding]:
    """重試仍失敗時的保守處理：刪掉偵測結果以外的分析，缺少的觸發詞補上「待人工確認」。"""
    pairs = [(h.tag, w) for h in detection.hits for w in h.trigger_words]
    kept = [f for f in findings if (f.tag, f.trigger_word) in set(pairs)]
    seen = {(f.tag, f.trigger_word) for f in kept}
    kept += [Finding(trigger_word=w, tag=t, reason=PENDING_REASON) for t, w in pairs if (t, w) not in seen]
    return kept


def remaining_triggers(rewrite: str, trigger_words: list[str]) -> list[str]:
    """改寫迴圈的程式檢查：改寫稿裡還留著哪些觸發詞。"""
    return [w for w in dict.fromkeys(trigger_words) if find_spans(rewrite, w)]
