"""從環境變數讀取設定（本機開發時放在 .env）。"""

from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # 沒裝 python-dotenv 時直接讀系統環境變數
    pass


def _env(name: str, default: str) -> str:
    """讀環境變數；沒設或設成空字串（例如 .env 裡寫 LLM_MODEL=）都用預設值。"""
    return os.getenv(name) or default


@dataclass(frozen=True)
class Config:
    llm_provider: str = _env("LLM_PROVIDER", "gemini")
    llm_model: str = _env("LLM_MODEL", "gemini-3.5-flash")
    llm_api_key: str = _env("LLM_API_KEY", "")
    embedding_model: str = _env("EMBEDDING_MODEL", "gemini-embedding-2")
    embedding_dim: int = int(_env("EMBEDDING_DIM", "768"))
    database_url: str = _env("DATABASE_URL", "postgresql://claimguard:claimguard@localhost:5432/claimguard")
    # 溫度：偵測、分析、審查要穩定；改寫要多樣
    temp_stable: float = float(_env("TEMP_STABLE", "0"))
    temp_creative: float = float(_env("TEMP_CREATIVE", "0.9"))
    # 花費上限（美元）：累計估算花費達到上限就停止呼叫。150 台幣約 4.6 美元，預留匯率與稅的空間
    budget_usd: float = float(_env("BUDGET_USD", "4.0"))
    spend_path: str = _env("SPEND_PATH", "data/cache/spend.json")
    spend_store: str = _env("SPEND_STORE", "file")  # file：本機檔案；db：存在資料庫（雲端部署用）
    # 雲端部署的使用限制：每個 IP 每天幾次、全站每天幾次；允許呼叫 API 的前端網址（逗號分隔）
    limit_per_ip: int = int(_env("LIMIT_PER_IP", "3"))
    limit_per_day: int = int(_env("LIMIT_PER_DAY", "15"))
    allowed_origins: str = _env("ALLOWED_ORIGINS", "*")


config = Config()
