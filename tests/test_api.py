"""API 的使用限制（不呼叫模型）。"""

from claimguard.api import UsageLimiter


def test_usage_limiter_per_ip_and_daily_total():
    lim = UsageLimiter(per_ip=2, per_day=3)
    assert lim.take("a") is None and lim.take("a") is None
    assert "每人每天" in lim.take("a")
    assert lim.take("b") is None
    assert "今日使用量" in lim.take("c")


def test_index_and_health_served():
    from fastapi.testclient import TestClient
    from claimguard.api import app
    c = TestClient(app)
    assert c.get("/health").json() == {"status": "ok"}
    r = c.get("/")
    assert r.status_code == 200 and "ClaimGuard" in r.text
