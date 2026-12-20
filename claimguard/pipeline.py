"""審查流程（Graph）。

流程順序寫死在這裡，不讓 LLM 決定下一步：
  ① 偵測 → [標籤檢查] → ② 檢索 → [覆蓋率關卡] → ③ 分析 → [忠實度與完整性檢查] → ④ 改寫迴圈 → ⑤ 報告
每道關卡失敗時，只退回出錯的那一步。

各步驟的實作（LLM 代理、向量庫）以參數傳入，方便替換與測試。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .risk import combined_risk, tag_risk
from .schemas import (
    Case, Detection, Evidence, Finding, Highlight, LawArticle, Report, RewriteResult,
)
from .validation import (
    check_citations, check_coverage, check_detection, complete_findings, drop_invalid_hits,
    find_spans, remaining_triggers, strip_invalid_citations,
)


# ---------- 各步驟的介面 ----------

class Detector(Protocol):
    def detect(self, text: str, feedback: list[str]) -> Detection: ...


class Retriever(Protocol):
    def search_cases(self, text: str, tag: str, industry: str, k: int) -> list[Case]: ...
    def search_laws(self, text: str, tag: str, industry: str, k: int) -> list[LawArticle]: ...


class Analyst(Protocol):
    def analyze(self, text: str, detection: Detection, evidence: list[Evidence],
                feedback: list[str]) -> list[Finding]: ...


class Writer(Protocol):
    def rewrite(self, text: str, findings: list[Finding], feedback: list[str]) -> list[str]: ...


class Reviewer(Protocol):
    def review(self, candidate: str, laws: list[LawArticle]) -> tuple[bool, str]: ...


@dataclass
class Settings:
    max_retries: int = 2          # 關卡 1、3 失敗時最多重試幾次
    max_rewrite_rounds: int = 3   # 改寫迴圈上限
    k_cases: int = 2
    k_laws: int = 2


# ---------- 主流程 ----------

def run_review(
    text: str,
    detector: Detector,
    retriever: Retriever,
    analyst: Analyst,
    writer: Writer,
    reviewer: Reviewer,
    tag_prevalence: dict[str, float],
    settings: Settings | None = None,
) -> Report:
    s = settings or Settings()
    trace: list[str] = []

    # ① 偵測 + 標籤檢查
    detection = _detect_with_gate(text, detector, s, trace)
    if not detection.hits:
        trace.append("結果：未發現違規標籤")
        return Report(detection.industry, 0.0, [], [], None, trace)

    # ② 檢索 + 覆蓋率關卡
    evidence = _retrieve_with_gate(text, detection, retriever, s, trace)

    # ③ 分析 + 忠實度檢查
    findings = _analyze_with_gate(text, detection, evidence, analyst, s, trace)

    # ④ 改寫迴圈
    laws = [a for e in evidence for a in e.laws]
    triggers = [w for h in detection.hits for w in h.trigger_words]
    rewrite = _rewrite_loop(text, findings, triggers, laws, writer, reviewer, s, trace)

    # ⑤ 報告
    highlights = [
        Highlight(start, end, f)
        for f in findings
        for start, end in find_spans(text, f.trigger_word)
    ]
    risk = combined_risk(tag_risk(h.tag, tag_prevalence) for h in detection.hits)
    return Report(detection.industry, risk, highlights, evidence, rewrite, trace)


# ---------- 各關卡 ----------

def _detect_with_gate(text, detector, s, trace) -> Detection:
    feedback: list[str] = []
    for attempt in range(s.max_retries + 1):
        detection = detector.detect(text, feedback)
        errors = check_detection(text, detection)
        if not errors:
            trace.append(f"標籤檢查：通過（第 {attempt + 1} 次）")
            return detection
        trace.append(f"標籤檢查：退回 — {'；'.join(errors)}")
        feedback = errors
    trace.append("標籤檢查：重試用盡，移除不合法的標籤與觸發詞")
    return drop_invalid_hits(text, detection)


def _retrieve_with_gate(text, detection, retriever, s, trace) -> list[Evidence]:
    evidence = []
    for hit in detection.hits:
        cases = retriever.search_cases(text, hit.tag, detection.industry, s.k_cases)
        laws = retriever.search_laws(text, hit.tag, detection.industry, s.k_laws)
        ev = Evidence(tag=hit.tag, cases=cases, laws=laws, no_precedent=not cases)
        if ev.no_precedent:
            trace.append(f"覆蓋率關卡：「{hit.tag}」無相似案例，改以法條為依據")
        if not cases and not laws:
            trace.append(f"覆蓋率關卡：「{hit.tag}」查無任何依據，報告中標示為待人工確認")
        evidence.append(ev)
    return evidence


def _analyze_with_gate(text, detection, evidence, analyst, s, trace) -> list[Finding]:
    feedback: list[str] = []
    for attempt in range(s.max_retries + 1):
        findings = analyst.analyze(text, detection, evidence, feedback)
        errors = check_citations(findings, evidence) + check_coverage(findings, detection, evidence)
        if not errors:
            trace.append(f"忠實度檢查：通過（第 {attempt + 1} 次）")
            return findings
        trace.append(f"忠實度檢查：退回 — {'；'.join(errors)}")
        feedback = errors
    trace.append("忠實度檢查：重試用盡，刪除無法驗證的引用，未涵蓋的觸發詞標示為待人工確認")
    return complete_findings(strip_invalid_citations(findings, evidence), detection)


def _rewrite_loop(text, findings, triggers, laws, writer, reviewer, s, trace) -> RewriteResult:
    feedback: list[str] = []
    best: str | None = None
    for rnd in range(1, s.max_rewrite_rounds + 1):
        candidates = writer.rewrite(text, findings, feedback)
        clean = [c for c in candidates if not remaining_triggers(c, triggers)]
        if not clean:
            left = sorted({w for c in candidates for w in remaining_triggers(c, triggers)})
            feedback = [f"改寫仍含觸發詞：{'、'.join(left)}"]
            trace.append(f"改寫第 {rnd} 輪：程式檢查退回 — {feedback[0]}")
            best = best or (candidates[0] if candidates else None)
            continue
        candidate = clean[0]
        best = candidate
        passed, reason = reviewer.review(candidate, laws)
        if passed:
            trace.append(f"改寫第 {rnd} 輪：程式檢查與審查員皆通過")
            return RewriteResult(candidate, True, rnd)
        feedback = [reason]
        trace.append(f"改寫第 {rnd} 輪：審查員退回 — {reason}")
    trace.append(f"改寫迴圈：已達 {s.max_rewrite_rounds} 輪上限，交由使用者判斷")
    return RewriteResult(best, False, s.max_rewrite_rounds, unresolved=feedback)
