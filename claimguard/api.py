"""FastAPI 後端：POST /api/review 送入文案，回傳審查報告。

本機執行：uvicorn claimguard.api:app --reload（同時提供 web/ 的網頁）
雲端部署：前端放 GitHub Pages，後端放 Render，設定見 docs/deploy.md
"""

from __future__ import annotations

import threading
from dataclasses import asdict
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import config

ROOT = Path(__file__).resolve().parents[1]

app = FastAPI(title="ClaimGuard API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in config.allowed_origins.split(",") if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class ReviewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000, description="要審查的廣告文案")


@lru_cache(maxsize=1)
def tag_prevalence() -> dict[str, float]:
    """各標籤在裁罰案例中的比例。資料只在重建索引時改變，啟動後讀一次即可。"""
    from .retrieval import load_tag_prevalence
    return load_tag_prevalence(config.database_url)


class UsageLimiter:
    """公開部署時避免額度被少數人用完：每個 IP 每天、全站每天的次數上限。
    存在記憶體中，主機重啟就歸零；真正的花費上限由 llm.check_budget 把關。"""

    def __init__(self, per_ip: int, per_day: int):
        self.per_ip, self.per_day = per_ip, per_day
        self.day = date.today()
        self.by_ip: dict[str, int] = {}
        self.total = 0
        self.lock = threading.Lock()

    def take(self, ip: str) -> str | None:
        """可以使用就記一次並回傳 None，否則回傳原因。"""
        with self.lock:
            if date.today() != self.day:
                self.day, self.by_ip, self.total = date.today(), {}, 0
            if self.total >= self.per_day:
                return "今日使用量已達上限，請明天再試"
            if self.by_ip.get(ip, 0) >= self.per_ip:
                return f"每人每天最多檢查 {self.per_ip} 次，請明天再試"
            self.by_ip[ip] = self.by_ip.get(ip, 0) + 1
            self.total += 1
            return None


limiter = UsageLimiter(config.limit_per_ip, config.limit_per_day)
review_lock = threading.Lock()  # 一次只跑一篇，花費檢查才不會同時通過


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/review")
def review(req: ReviewRequest, request: Request):
    from .agents import LLMAnalyst, LLMDetector, LLMReviewer, LLMWriter
    from .llm import BudgetExceeded, LLMError, QuotaExhausted
    from .pipeline import run_review
    from .retrieval import PgVectorRetriever

    reason = limiter.take(client_ip(request))
    if reason:
        raise HTTPException(status_code=429, detail=reason)
    if not review_lock.acquire(timeout=120):
        raise HTTPException(status_code=503, detail="目前使用人數較多，請稍後再試")
    try:
        report = run_review(
            req.text,
            detector=LLMDetector(),
            retriever=PgVectorRetriever(config.database_url),
            analyst=LLMAnalyst(),
            writer=LLMWriter(),
            reviewer=LLMReviewer(),
            tag_prevalence=tag_prevalence(),
        )
    except BudgetExceeded:
        raise HTTPException(status_code=503, detail="服務額度已用完，暫停提供檢查")
    except QuotaExhausted:
        raise HTTPException(status_code=429, detail="今日使用量已達上限，請稍後再試")
    except LLMError:
        raise HTTPException(status_code=502, detail="檢查失敗，請稍後再試")
    finally:
        review_lock.release()
    return asdict(report)


# 本機執行時順便提供網頁（必須放在所有 API 路由之後）
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
