"""用假的代理測試流程與關卡，不需要 LLM 或資料庫。"""

from claimguard.pipeline import Settings, run_review
from claimguard.schemas import Case, Detection, Finding, LawArticle, LawRef, TagHit

TEXT = "本產品採用獨家奈米技術，保證三天甩油，並能改善糖尿病體質。"
LAW = LawArticle("食品安全衛生管理法", "28", "…")


class FakeDetector:
    """第一次回傳不存在的標籤，第二次才正確，用來測退回。"""
    def __init__(self):
        self.calls = 0

    def detect(self, text, feedback):
        self.calls += 1
        if self.calls == 1:
            return Detection("食品", [TagHit("神奇功效", ["保證"])])
        return Detection("食品", [TagHit("保證承諾", ["保證"]), TagHit("燃脂瘦身", ["甩油"])])


class FakeRetriever:
    def search_cases(self, text, tag, industry, k):
        return [Case("c1", "某茶", "宣稱甩油", "食安法", "2024-01", "")] if tag == "燃脂瘦身" else []

    def search_laws(self, text, tag, industry, k):
        return [LAW]


class FakeAnalyst:
    """第一次引用檢索不到的案例，第二次才正確。"""
    def __init__(self):
        self.calls = 0

    def analyze(self, text, detection, evidence, feedback):
        self.calls += 1
        case = "c999" if self.calls == 1 else "c1"
        return [
            Finding("保證", "保證承諾", "絕對化用語", [LawRef("食品安全衛生管理法", "28")]),
            Finding("甩油", "燃脂瘦身", "誇大功效", [LawRef("食品安全衛生管理法", "28")], [case]),
        ]


class FakeWriter:
    def __init__(self, outputs):
        self.outputs = iter(outputs)

    def rewrite(self, text, findings, feedback):
        return next(self.outputs)


class FakeReviewer:
    def __init__(self, verdicts):
        self.verdicts = iter(verdicts)

    def review(self, candidate, laws):
        return next(self.verdicts)


def run(writer, reviewer):
    return run_review(
        TEXT, FakeDetector(), FakeRetriever(), FakeAnalyst(), writer, reviewer,
        tag_prevalence={"保證承諾": 0.5, "燃脂瘦身": 0.5}, settings=Settings(),
    )


def test_full_flow_with_retries_and_rewrite_loop():
    writer = FakeWriter([
        ["保證維持體態"],                       # 第 1 輪：程式檢查擋下
        ["有助調節血糖"],                       # 第 2 輪：審查員退回
        ["搭配均衡飲食，有助維持健康體態"],       # 第 3 輪：通過
    ])
    reviewer = FakeReviewer([(False, "仍屬疾病相關宣稱"), (True, "")])
    report = run(writer, reviewer)

    assert report.risk == 0.75
    assert {h.finding.trigger_word for h in report.highlights} == {"保證", "甩油"}
    assert report.rewrite.passed and report.rewrite.rounds == 3
    assert report.rewrite.text == "搭配均衡飲食，有助維持健康體態"
    trace = "\n".join(report.trace)
    assert "標籤檢查：退回" in trace and "標籤檢查：通過（第 2 次）" in trace
    assert "「保證承諾」無相似案例" in trace
    assert "忠實度檢查：退回" in trace and "忠實度檢查：通過（第 2 次）" in trace


def test_rewrite_loop_stops_at_limit():
    writer = FakeWriter([["版本 A"], ["版本 B"], ["版本 C"]])
    reviewer = FakeReviewer([(False, "理由一"), (False, "理由二"), (False, "理由三")])
    report = run(writer, reviewer)

    assert not report.rewrite.passed
    assert report.rewrite.unresolved == ["理由三"]
    assert "已達 3 輪上限" in report.trace[-1]


def test_no_violation_returns_early():
    class CleanDetector:
        def detect(self, text, feedback):
            return Detection("食品", [])

    report = run_review("均衡飲食", CleanDetector(), None, None, None, None, {})
    assert report.highlights == [] and report.rewrite is None
