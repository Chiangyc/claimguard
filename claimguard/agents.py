"""四個 LLM 代理：偵測、分析、寫手、審查員。

每個代理只負責「想」，結果一律交給 validation.py 做程式驗證。
Prompt 寫好後放在 prompts/ 資料夾，這裡只負責組裝與解析。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .config import config
from .llm import complete_json
from .schemas import Case, Detection, Evidence, Finding, LawArticle, LawRef, TagHit

CompleteJson = Callable[..., Any]  # 與 llm.complete_json 相同的簽名，測試時可換成假物件


class LLMDetector:
    """① 產業判斷與違規標籤偵測（低溫）。

    只負責解析模型輸出；標籤、產業、觸發詞是否合法由 pipeline 的標籤檢查（validation.check_detection）判斷。
    """

    def __init__(self, llm: CompleteJson | None = None, prompt: str = "detector"):
        self.llm = llm or complete_json
        self.system = _load_prompt(prompt)  # 評估時可指定舊版 prompt（例如 detector_v1）比較

    def detect(self, text: str, feedback: list[str]) -> Detection:
        data = self.llm(self.system, build_detector_prompt(text, feedback), config.temp_stable)
        return parse_detection(data)


def build_detector_prompt(text: str, feedback: list[str]) -> str:
    user = f"文案：\n{text}"
    if feedback:
        user += "\n\n上一次的輸出有以下問題，請修正：\n" + "\n".join(f"- {e}" for e in feedback)
    return user


def parse_detection(data: Any) -> Detection:
    """把模型輸出轉成 Detection：容忍缺欄位與型別錯誤，同一標籤合併、觸發詞去重。"""
    if not isinstance(data, dict):
        return Detection(industry="", hits=[])
    merged: dict[str, list[str]] = {}
    for h in data.get("hits") or []:
        if not isinstance(h, dict):
            continue
        words = merged.setdefault(str(h.get("tag", "")).strip(), [])
        for w in h.get("trigger_words") or []:
            if isinstance(w, str) and w.strip() and w.strip() not in words:
                words.append(w.strip())
    industry = str(data.get("industry", "")).strip().replace("化妝品", "化粧品")
    return Detection(industry=industry, hits=[TagHit(t, ws) for t, ws in merged.items()])


class LLMAnalyst:
    """③ 違規分析：只能引用檢索到的案例與法條（低溫）。

    法條與案例以編號（L1、C1…）提供給模型，模型只回傳編號，再由程式換回法規名稱與條號，
    避免模型自己寫出（或寫錯）條號。引用是否存在、是否涵蓋每個觸發詞，由 pipeline 的忠實度與完整性檢查判斷。
    """

    def __init__(self, llm: CompleteJson | None = None):
        self.llm = llm or complete_json
        self.system = _load_prompt("analyst")

    def analyze(self, text: str, detection: Detection, evidence: list[Evidence],
                feedback: list[str]) -> list[Finding]:
        index = EvidenceIndex(evidence)
        data = self.llm(self.system, build_analyst_prompt(text, detection, evidence, index, feedback),
                        config.temp_stable)
        return parse_findings(data, index)


MAX_LAW_CHARS = 500
MAX_CASE_CHARS = 200


class EvidenceIndex:
    """把本次檢索到的法條與案例編上 L1…、C1…（去重，依第一次出現的順序）。"""

    def __init__(self, evidence: list[Evidence]):
        self.laws: dict[str, LawArticle] = {}
        self.cases: dict[str, Case] = {}
        law_ids: dict[tuple[str, str], str] = {}
        case_ids: dict[str, str] = {}
        self.tag_laws: dict[str, list[str]] = {}
        self.tag_cases: dict[str, list[str]] = {}
        for e in evidence:
            for a in e.laws:
                key = (a.law_name, a.article)
                if key not in law_ids:
                    law_ids[key] = f"L{len(law_ids) + 1}"
                    self.laws[law_ids[key]] = a
                elif a.text not in self.laws[law_ids[key]].text:  # 同一附件的不同頁：合併內容
                    old = self.laws[law_ids[key]]
                    self.laws[law_ids[key]] = LawArticle(old.law_name, old.article, old.text + "\n" + a.text,
                                                         old.version_date, old.score)
                self.tag_laws.setdefault(e.tag, []).append(law_ids[key])
            for c in e.cases:
                if c.case_id not in case_ids:
                    case_ids[c.case_id] = f"C{len(case_ids) + 1}"
                    self.cases[case_ids[c.case_id]] = c
                self.tag_cases.setdefault(e.tag, []).append(case_ids[c.case_id])

    def law_ref(self, ref_id: str) -> LawRef:
        a = self.laws.get(ref_id)
        return LawRef(a.law_name, a.article) if a else LawRef(f"編號 {ref_id}", "?")

    def case_id(self, ref_id: str) -> str:
        c = self.cases.get(ref_id)
        return c.case_id if c else f"編號 {ref_id}"


def case_claims(explanation: str) -> str:
    """裁罰情節的開頭是「受處分人…於官網（網址…）刊登…廣告，內容述及略以：「…」，
    只取引號內的廣告內容，省下 prompt 長度，也不把業者名稱與網址送進模型。"""
    marker = "略以："
    if marker in explanation:
        return explanation.split(marker, 1)[1].lstrip("「")
    return explanation


def build_analyst_prompt(text: str, detection: Detection, evidence: list[Evidence],
                         index: EvidenceIndex, feedback: list[str]) -> str:
    lines = [f"產業：{detection.industry}", "", "文案：", text, "", "## 法條"]
    for lid, a in index.laws.items():
        head = f"{a.law_name} 第{a.article}條" if a.article.isdigit() else f"{a.law_name} {a.article}"
        lines.append(f"{lid} {head}：{a.text[:MAX_LAW_CHARS]}")
    lines += ["", "## 裁罰案例"]
    if not index.cases:
        lines.append("（無）")
    for cid, c in index.cases.items():
        lines.append(f"{cid} 〔{c.product_name[:40]}〕{case_claims(c.explanation)[:MAX_CASE_CHARS]}（裁處依據：{c.law}）")
    lines += ["", "## 待分析的觸發詞"]
    no_precedent = {e.tag for e in evidence if e.no_precedent}
    for h in detection.hits:
        words = "、".join(f"「{w}」" for w in h.trigger_words)
        laws = "、".join(dict.fromkeys(index.tag_laws.get(h.tag, []))) or "（無）"
        cases = "無相似案例" if h.tag in no_precedent else "、".join(dict.fromkeys(index.tag_cases.get(h.tag, [])))
        lines.append(f"- 標籤「{h.tag}」：觸發詞 {words}；相關法條 {laws}；相似案例 {cases}")
    if feedback:
        lines += ["", "上一次的輸出有以下問題，請修正："] + [f"- {e}" for e in feedback]
    return "\n".join(lines)


def parse_findings(data: Any, index: EvidenceIndex) -> list[Finding]:
    """把模型輸出轉成 Finding；編號換回法規名稱與條號、案例 ID。容忍缺欄位與型別錯誤。"""
    raw = data.get("findings") if isinstance(data, dict) else None
    findings = []
    for f in raw or []:
        if not isinstance(f, dict):
            continue
        laws = [str(x).strip() for x in f.get("laws") or [] if str(x).strip()]
        cases = [str(x).strip() for x in f.get("cases") or [] if str(x).strip()]
        findings.append(Finding(
            trigger_word=str(f.get("trigger_word", "")).strip(),
            tag=str(f.get("tag", "")).strip(),
            reason=str(f.get("reason", "")).strip(),
            law_refs=[index.law_ref(x) for x in dict.fromkeys(laws)],
            case_ids=[index.case_id(x) for x in dict.fromkeys(cases)],
        ))
    return findings


class LLMWriter:
    """④ 文案寫手：高溫產生多個候選改寫。是否還有觸發詞由 pipeline 的程式檢查判斷。"""

    def __init__(self, llm: CompleteJson | None = None):
        self.llm = llm or complete_json
        self.system = _load_prompt("writer")

    def rewrite(self, text: str, findings: list[Finding], feedback: list[str]) -> list[str]:
        data = self.llm(self.system, build_writer_prompt(text, findings, feedback), config.temp_creative)
        return parse_candidates(data)


def build_writer_prompt(text: str, findings: list[Finding], feedback: list[str]) -> str:
    lines = ["原文：", text, "", "## 違規字詞（全部都要刪除或改寫）"]
    for f in findings:
        lines.append(f"- 「{f.trigger_word}」（{f.tag}）：{f.reason}")
    if feedback:
        lines += ["", "上一次的改寫有以下問題，請修正："] + [f"- {e}" for e in feedback]
    return "\n".join(lines)


def parse_candidates(data: Any) -> list[str]:
    raw = data.get("candidates") if isinstance(data, dict) else None
    out: list[str] = []
    for c in raw or []:
        if isinstance(c, str) and c.strip() and c.strip() not in out:
            out.append(c.strip())
    return out


class LLMReviewer:
    """④ 法規審查員：每次都是新對話，只看改寫稿與法條，看不到原文與分析（低溫）。

    審查員指出的問題字句要逐字出現在改寫稿中才採計；模型說通過但列出了問題時，以問題為準。
    """

    def __init__(self, llm: CompleteJson | None = None):
        self.llm = llm or complete_json
        self.system = _load_prompt("reviewer")

    def review(self, candidate: str, laws: list[LawArticle]) -> tuple[bool, str]:
        data = self.llm(self.system, build_reviewer_prompt(candidate, laws), config.temp_stable)
        return parse_verdict(data, candidate)


def build_reviewer_prompt(candidate: str, laws: list[LawArticle]) -> str:
    lines = ["## 相關法條"]
    seen: set[tuple[str, str]] = set()
    for a in laws:
        if (a.law_name, a.article) in seen:
            continue
        seen.add((a.law_name, a.article))
        head = f"{a.law_name} 第{a.article}條" if a.article.isdigit() else f"{a.law_name} {a.article}"
        lines.append(f"- {head}：{a.text[:MAX_LAW_CHARS]}")
    lines += ["", "## 改寫稿", candidate]
    return "\n".join(lines)


def parse_verdict(data: Any, candidate: str) -> tuple[bool, str]:
    """回傳（是否通過, 給寫手的理由）。只採計逐字出現在改寫稿中的問題字句。"""
    if not isinstance(data, dict):
        return False, "審查員沒有回傳可解析的結果"
    problems = []
    for p in data.get("problems") or []:
        if isinstance(p, dict) and str(p.get("phrase", "")).strip() in candidate and str(p.get("phrase", "")).strip():
            problems.append(f"「{str(p['phrase']).strip()}」{str(p.get('issue', '')).strip()}")
    if problems:
        return False, "；".join(problems)
    if data.get("passed") is True:
        return True, ""
    return False, "審查員判定不通過，但未指出改寫稿中的具體字句，請整體再保守一些"


def _load_prompt(name: str) -> str:
    """讀取 prompts/<name>.md，並把 {{allowed_wording}} 換成共用的認定準則可使用詞句。"""
    from pathlib import Path
    folder = Path(__file__).parent / "prompts"
    text = (folder / f"{name}.md").read_text(encoding="utf-8")
    if "{{allowed_wording}}" in text:
        fragment = (folder / "allowed_wording.md").read_text(encoding="utf-8")
        fragment = "\n".join(l for l in fragment.splitlines() if not l.startswith("<!--"))
        text = text.replace("{{allowed_wording}}", fragment)
    return text
