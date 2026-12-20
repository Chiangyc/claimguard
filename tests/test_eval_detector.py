from claimguard.pipeline import Settings
from claimguard.schemas import Detection, TagHit
from eval import eval_detector as ed

ITEMS = [
    {"id": "h1", "source": "holdout", "industry": "食品", "text": "保證7天瘦",
     "tags": ["保證承諾", "立即速效"], "trigger_words": {"保證承諾": ["保證"], "立即速效": ["7天瘦"]}},
    {"id": "ok1", "source": "written", "industry": "化粧品", "text": "保濕滋潤", "tags": [], "trigger_words": {}},
    {"id": "ok2", "source": "written", "industry": "食品", "text": "幫助入睡", "tags": [], "trigger_words": {}},
    {"id": "bad1", "source": "written", "industry": "食品", "text": "降血壓",
     "tags": ["三高心血管"], "trigger_words": {"三高心血管": ["降血壓"]}},
]


def pred(i, industry, tw, attempts=1, dropped=False):
    return {"id": i, "industry": industry, "tags": list(tw), "trigger_words": tw,
            "attempts": attempts, "dropped": dropped}


def test_summarize_groups_and_rates():
    preds = {
        "h1": pred("h1", "食品", {"保證承諾": ["保證"]}),
        "ok1": pred("ok1", "化粧品", {}),
        "ok2": pred("ok2", "食品", {"睡眠情緒": ["幫助入睡"]}, attempts=2),
        # bad1 尚未完成
    }
    s = ed.summarize(ITEMS, preds)
    assert s["completed"] == 3 and s["total"] == 4
    assert s["tags_holdout"] == {"precision": 1.0, "recall": 0.5, "f1": 0.667, "n": 1}
    assert s["tags_written_bad"]["n"] == 0
    assert s["compliant_false_positive_rate"] == 0.5 and s["compliant_n"] == 2
    assert s["industry_accuracy"] == 1.0
    assert s["trigger_recall"] == 0.5
    assert s["gate_first_pass_rate"] == 0.667
    assert s["per_tag"]["睡眠情緒"]["precision"] == 0.0


def test_predict_one_records_attempts_and_drop():
    class Bad:  # 永遠回傳不在原文的觸發詞 → 重試用盡後被刪減
        def detect(self, text, feedback):
            return Detection("食品", [TagHit("三高心血管", ["降血糖"])])

    rec = ed.predict_one(ITEMS[3], Bad(), Settings(max_retries=1))
    assert rec["tags"] == [] and rec["dropped"] is True and rec["attempts"] == 2

    class Good:
        def detect(self, text, feedback):
            return Detection("食品", [TagHit("三高心血管", ["降血壓"])])

    rec = ed.predict_one(ITEMS[3], Good(), Settings())
    assert rec["tags"] == ["三高心血管"] and rec["attempts"] == 1 and rec["dropped"] is False
