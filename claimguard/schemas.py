"""流程中各步驟交換的資料結構。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TagHit:
    """偵測到的一個違規標籤與觸發字詞。"""
    tag: str
    trigger_words: list[str]


@dataclass
class Detection:
    """步驟 1：產業判斷與標籤偵測的結果。"""
    industry: str
    hits: list[TagHit]


@dataclass
class Case:
    """一筆裁罰案例（來自案例向量庫）。"""
    case_id: str
    product_name: str
    explanation: str
    law: str
    date: str
    link: str
    score: float = 0.0


@dataclass
class LawArticle:
    """一條法規條文（來自法條向量庫）。"""
    law_name: str
    article: str  # 條號，例如 "28"
    text: str
    version_date: str = ""
    score: float = 0.0


@dataclass
class Evidence:
    """步驟 2：某個標籤檢索到的依據。"""
    tag: str
    cases: list[Case] = field(default_factory=list)
    laws: list[LawArticle] = field(default_factory=list)
    no_precedent: bool = False  # 找不到相似案例，改以法條為依據


@dataclass
class LawRef:
    law_name: str
    article: str


@dataclass
class Finding:
    """步驟 3：一個觸發字詞的違規分析。"""
    trigger_word: str
    tag: str
    reason: str
    law_refs: list[LawRef] = field(default_factory=list)
    case_ids: list[str] = field(default_factory=list)


@dataclass
class Highlight:
    """報告中要標在原文上的一段文字。"""
    start: int
    end: int
    finding: Finding


@dataclass
class RewriteResult:
    text: str | None
    passed: bool
    rounds: int
    unresolved: list[str] = field(default_factory=list)


@dataclass
class Report:
    """最後輸出的審查報告。"""
    industry: str
    risk: float
    highlights: list[Highlight]
    evidence: list[Evidence]
    rewrite: RewriteResult | None
    trace: list[str]  # 每道檢查關卡的紀錄
