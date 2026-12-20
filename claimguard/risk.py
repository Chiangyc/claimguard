"""風險分數。

每個標籤的 p = 裁罰案例中帶有該標籤的比例。
整體風險 = 1 − ∏(1 − p_i)。
這代表「這類宣稱在裁罰案例中有多常見」，不是實際被罰的機率。

常見程度低不代表不嚴重：宣稱治療疾病的標籤（如癌症）案例少，比例很低。
因此 SEVERE_TAGS 的 p 至少取 SEVERE_FLOOR，只要出現一個，整體風險就至少是 SEVERE_FLOOR。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


# 直接宣稱預防、治療或治癒疾病，屬藥事法所稱醫療效能，非藥品不得宣稱
SEVERE_TAGS: frozenset[str] = frozenset({"治療", "痊癒", "療法", "預防", "癌症", "三高心血管"})
SEVERE_FLOOR = 0.5


def tag_risk(tag: str, prevalence: Mapping[str, float]) -> float:
    """單一標籤的風險：裁罰案例中的比例，嚴重標籤至少為 SEVERE_FLOOR。"""
    p = prevalence.get(tag, 0.0)
    return max(p, SEVERE_FLOOR) if tag in SEVERE_TAGS else p


def tag_prevalence(tag_counts: Mapping[str, int], total_cases: int) -> dict[str, float]:
    """由案例統計算出每個標籤的比例。"""
    if total_cases <= 0:
        return {tag: 0.0 for tag in tag_counts}
    return {tag: count / total_cases for tag, count in tag_counts.items()}


def combined_risk(probabilities: Iterable[float]) -> float:
    """合併多個標籤的風險。"""
    no_risk = 1.0
    for p in probabilities:
        if not 0.0 <= p <= 1.0:
            raise ValueError(f"機率必須介於 0 與 1：{p}")
        no_risk *= 1.0 - p
    return round(1.0 - no_risk, 3)
