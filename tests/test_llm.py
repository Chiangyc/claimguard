import pytest


def test_budget_tracking_and_stop(tmp_path):
    from claimguard import llm
    path = str(tmp_path / "spend.json")
    usage = {"promptTokenCount": 1_000_000, "candidatesTokenCount": 100_000, "thoughtsTokenCount": 100_000}
    assert llm.call_cost("gemini-3.5-flash", usage) == 1.50 + 0.2 * 9.00
    llm.check_budget("gemini-3.5-flash", path, budget=4.0)        # 還沒花錢：可以呼叫
    llm._record_spend("gemini-3.5-flash", usage, path)             # 花了 3.30
    s = llm.load_spend(path)
    assert round(s["usd"], 2) == 3.30 and s["calls"] == 1 and s["output_tokens"] == 200_000
    llm.check_budget("gemini-3.5-flash", path, budget=4.0)        # 3.30 + 0.12 < 4
    llm._record_spend("gemini-3.5-flash", {"promptTokenCount": 400_000}, path)  # 3.90
    with pytest.raises(llm.BudgetExceeded):
        llm.check_budget("gemini-3.5-flash", path, budget=4.0)
    with pytest.raises(llm.LLMError):
        llm.check_budget("未知模型", path, budget=4.0)


def test_empty_env_value_uses_default(monkeypatch):
    from claimguard.config import _env
    monkeypatch.setenv("LLM_MODEL", "")
    assert _env("LLM_MODEL", "gemini-3.5-flash") == "gemini-3.5-flash"
