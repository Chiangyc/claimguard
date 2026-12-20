"""LLM 與 embedding 呼叫的薄包裝。

其他模組只透過 complete_json() 與 embed() 呼叫模型，換供應商時只需要改這個檔案。
目前支援：Gemini（REST API，免費方案可用）。
"""

from __future__ import annotations

import json
import random
import time
from typing import Any

import requests

from .config import config

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
RETRY_STATUS = {429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    pass


class QuotaExhausted(LLMError):
    """每日額度用完：重試沒有意義，呼叫端應該停下來。"""


class BudgetExceeded(QuotaExhausted):
    """累計花費達到 BUDGET_USD：停止呼叫，呼叫端的處理方式與額度用完相同。"""


# ---------- 花費控管 ----------

# 每百萬 token 的美元價格（輸入, 輸出；思考 token 以輸出計）。
# 取官方價格中較高的一檔，寧可高估：3.6 Flash 在 2026 年底前有優惠，這裡用優惠後的價格。
PRICES: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.6-flash": (1.50, 7.50),
}
# 每次呼叫前，預留一次呼叫可能的最高花費（約 2 萬 token 輸入 + 1 萬 token 輸出）
CALL_RESERVE_USD = 0.12


def call_cost(model: str, usage: dict) -> float:
    if model not in PRICES:
        raise LLMError(f"沒有模型 {model} 的價格，無法控管花費；請先在 llm.PRICES 補上")
    price_in, price_out = PRICES[model]
    out = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
    return (usage.get("promptTokenCount", 0) * price_in + out * price_out) / 1_000_000


# 花費紀錄存在哪裡：本機用檔案（SPEND_STORE=file），雲端部署用資料庫（SPEND_STORE=db），
# 因為雲端主機重啟後檔案會消失，上限就失效了。
SPEND_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS llm_spend (
    id INTEGER PRIMARY KEY, usd DOUBLE PRECISION NOT NULL, calls INTEGER NOT NULL,
    input_tokens BIGINT NOT NULL, output_tokens BIGINT NOT NULL);
INSERT INTO llm_spend VALUES (1, 0, 0, 0, 0) ON CONFLICT DO NOTHING;
"""


def _use_db(path: str | None) -> bool:
    return path is None and config.spend_store == "db"


def _spend_db():
    import psycopg
    conn = psycopg.connect(config.database_url)
    conn.execute(SPEND_TABLE_SQL)
    return conn


def load_spend(path: str | None = None) -> dict:
    if _use_db(path):
        with _spend_db() as conn:
            usd, calls, i, o = conn.execute(
                "SELECT usd, calls, input_tokens, output_tokens FROM llm_spend WHERE id = 1").fetchone()
        return {"usd": usd, "calls": calls, "input_tokens": i, "output_tokens": o}
    from pathlib import Path
    p = Path(path or config.spend_path)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0}


def _record_spend(model: str, usage: dict, path: str | None = None) -> None:
    cost = call_cost(model, usage)
    tin = usage.get("promptTokenCount", 0)
    tout = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
    if _use_db(path):
        with _spend_db() as conn:
            conn.execute("""UPDATE llm_spend SET usd = usd + %s, calls = calls + 1,
                            input_tokens = input_tokens + %s, output_tokens = output_tokens + %s WHERE id = 1""",
                         (cost, tin, tout))
        return
    from pathlib import Path
    s = load_spend(path)
    s["usd"] = round(s["usd"] + cost, 6)
    s["calls"] += 1
    s["input_tokens"] += tin
    s["output_tokens"] += tout
    p = Path(path or config.spend_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def check_budget(model: str, path: str | None = None, budget: float | None = None) -> None:
    """呼叫前檢查：已花費加上一次呼叫的預留額度超過上限就停止。"""
    budget = config.budget_usd if budget is None else budget
    if model not in PRICES:
        raise LLMError(f"沒有模型 {model} 的價格，無法控管花費；請先在 llm.PRICES 補上")
    spent = load_spend(path)["usd"]
    if spent + CALL_RESERVE_USD > budget:
        raise BudgetExceeded(f"已花費約 {spent:.2f} 美元，接近上限 {budget:.2f} 美元，停止呼叫")


def complete_json(
    system: str,
    user: str,
    temperature: float,
    model: str | None = None,
    timeout: float = 180,
) -> Any:
    """送出 system / user prompt，要求模型回傳 JSON，並解析成 Python 物件。"""
    raw = _call_provider(system, user, temperature, model or config.llm_model, timeout)
    return parse_json(raw)


def embed(
    texts: list[str],
    model: str | None = None,
    task: str = "RETRIEVAL_DOCUMENT",
    dim: int | None = None,
) -> list[list[float]]:
    """把文字轉成向量。task：建索引用 RETRIEVAL_DOCUMENT，查詢用 RETRIEVAL_QUERY。"""
    if config.llm_provider != "gemini":
        raise NotImplementedError(f"尚未實作 embedding 供應商：{config.llm_provider}")
    model = model or config.embedding_model
    dim = dim or config.embedding_dim
    vectors: list[list[float]] = []
    for i in range(0, len(texts), 100):  # batchEmbedContents 一次最多 100 筆
        body = {"requests": [
            {"model": f"models/{model}", "content": {"parts": [{"text": t}]},
             "taskType": task, "outputDimensionality": dim}
            for t in texts[i:i + 100]
        ]}
        data = _post(f"{GEMINI_BASE}/{model}:batchEmbedContents", body, timeout=120)
        vectors += [e["values"] for e in data["embeddings"]]
    return vectors


# ---------- 解析 ----------

def parse_json(raw: str) -> Any:
    """解析模型輸出的 JSON；容忍外面包了 ```json 區塊。"""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"模型沒有回傳合法 JSON：{raw[:200]}") from e


# ---------- 供應商 ----------

def _call_provider(system: str, user: str, temperature: float, model: str, timeout: float) -> str:
    if config.llm_provider == "gemini":
        return _gemini_generate(system, user, temperature, model, timeout)
    raise NotImplementedError(f"尚未實作 LLM 供應商：{config.llm_provider}")


def _gemini_generate(system: str, user: str, temperature: float, model: str, timeout: float) -> str:
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
    }
    check_budget(model)
    data = _post(f"{GEMINI_BASE}/{model}:generateContent", body, timeout)
    _record_spend(model, data.get("usageMetadata") or {})
    try:
        cand = data["candidates"][0]
        return "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
    except (KeyError, IndexError) as e:
        reason = (data.get("promptFeedback") or {}).get("blockReason") or data.get("candidates", [{}])[0].get("finishReason")
        raise LLMError(f"模型沒有回傳內容（{reason}）") from e


def _post(url: str, body: dict, timeout: float, max_retries: int = 5) -> dict:
    """送出請求；遇到限流（429）或伺服器錯誤時以指數退避重試。"""
    if not config.llm_api_key:
        raise LLMError("沒有設定 LLM_API_KEY，請檢查 .env")
    headers = {"x-goog-api-key": config.llm_api_key, "Content-Type": "application/json"}
    for attempt in range(max_retries + 1):
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as e:
            if attempt == max_retries:
                raise LLMError(f"連線失敗：{type(e).__name__}") from e
            _sleep(attempt)
            continue
        if resp.ok:
            return resp.json()
        if resp.status_code == 429 and is_daily_quota(resp.text):
            raise QuotaExhausted("今日免費額度已用完，請明天再跑，或在 .env 換一個模型")
        if resp.status_code in RETRY_STATUS and attempt < max_retries:
            _sleep(attempt, resp.headers.get("Retry-After"))
            continue
        msg = resp.json().get("error", {}).get("message", resp.text[:200]) if resp.content else ""
        raise LLMError(f"API 錯誤 {resp.status_code}：{msg}")
    raise LLMError("重試次數用盡")


def is_daily_quota(body: str) -> bool:
    """429 的原因是「每日」上限（而不是每分鐘上限）時回傳 True。"""
    return "PerDay" in body or "per day" in body.lower()


def _sleep(attempt: int, retry_after: str | None = None) -> None:
    wait = float(retry_after) if retry_after and retry_after.isdigit() else min(60, 2 ** attempt * 3)
    time.sleep(wait + random.uniform(0, 1))
