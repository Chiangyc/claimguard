import pytest

from claimguard.risk import combined_risk, tag_prevalence
from eval.metrics import rate, tag_prf


def test_combined_risk():
    assert combined_risk([]) == 0.0
    assert combined_risk([0.5]) == 0.5
    assert combined_risk([0.5, 0.5]) == 0.75
    with pytest.raises(ValueError):
        combined_risk([1.5])


def test_tag_prevalence():
    assert tag_prevalence({"保證承諾": 20}, 100) == {"保證承諾": 0.2}
    assert tag_prevalence({"保證承諾": 20}, 0) == {"保證承諾": 0.0}


def test_tag_prf():
    gold = [{"保證承諾", "燃脂瘦身"}, set()]
    pred = [{"保證承諾"}, {"治療"}]
    assert tag_prf(gold, pred) == {"precision": 0.5, "recall": 0.5, "f1": 0.5}


def test_rate():
    assert rate([True, False, True, True]) == 0.75
    assert rate([]) == 0.0


def test_per_tag_prf():
    from eval.metrics import per_tag_prf
    gold = [{"治療", "發炎"}, {"治療"}, set()]
    pred = [{"治療"}, {"發炎"}, {"發炎"}]
    r = per_tag_prf(gold, pred)
    assert r["治療"] == {"precision": 1.0, "recall": 0.5, "f1": 0.667, "support": 2}
    assert r["發炎"] == {"precision": 0.0, "recall": 0.0, "f1": 0.0, "support": 1}


def test_trigger_recall_uses_substring_match_within_tag():
    from eval.metrics import trigger_recall
    gold = [{"立即速效": ["7天甩掉5公斤"], "保證承諾": ["無效退費"]}]
    pred = [{"立即速效": ["甩掉5公斤"], "燃脂瘦身": ["無效退費"]}]
    assert trigger_recall(gold, pred) == 0.5


def test_severe_tags_have_floor():
    from claimguard.risk import SEVERE_FLOOR, SEVERE_TAGS, tag_risk
    from claimguard.tags import ALL_TAGS
    assert SEVERE_TAGS <= ALL_TAGS
    prev = {"癌症": 0.01, "治療": 0.6, "保證承諾": 0.2}
    assert tag_risk("癌症", prev) == SEVERE_FLOOR
    assert tag_risk("治療", prev) == 0.6           # 比例本來就較高時不降低
    assert tag_risk("保證承諾", prev) == 0.2
    assert tag_risk("痊癒", {}) == SEVERE_FLOOR     # 資料庫沒有該標籤時仍有下限
    assert combined_risk(tag_risk(t, prev) for t in ["癌症", "保證承諾"]) == 0.6
