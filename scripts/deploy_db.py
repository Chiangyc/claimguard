"""把本機的資料（案例、法條、向量）寫進雲端資料庫，並帶入目前的累計花費。

雲端資料庫的連線字串放在 .env.deploy（已列入 .gitignore，不會上傳）：
  CLOUD_DATABASE_URL=postgresql://...

用法：python scripts/deploy_db.py
不會呼叫任何模型：向量全部來自 data/cache 的快取，快取不完整時直接停止。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def read_cloud_url() -> str:
    from dotenv import dotenv_values
    url = os.getenv("CLOUD_DATABASE_URL") or dotenv_values(ROOT / ".env.deploy").get("CLOUD_DATABASE_URL")
    if not url:
        sys.exit("找不到 CLOUD_DATABASE_URL：請在 .env.deploy 填入雲端資料庫的連線字串")
    return url


def main() -> None:
    import psycopg

    from claimguard.config import config
    from claimguard.llm import SPEND_TABLE_SQL, load_spend
    from scripts.build_index import (
        CACHE_DIR, HOLDOUT_PATH, PROCESSED, EmbeddingCache, case_embed_text, exclude_holdout,
        law_embed_text, read_holdout_ids, read_jsonl, write_db,
    )

    url = read_cloud_url()
    laws = read_jsonl(PROCESSED / "laws.jsonl")
    cases = read_jsonl(PROCESSED / "cases_tagged.jsonl")
    cache = EmbeddingCache(CACHE_DIR / f"embeddings-{config.embedding_model}-{config.embedding_dim}.json")
    missing = cache.missing([law_embed_text(c) for c in laws] + [case_embed_text(c) for c in cases])
    if missing:
        sys.exit(f"快取缺少 {len(missing)} 筆向量，請先在本機執行 python scripts/build_index.py")

    indexed = exclude_holdout(cases, read_holdout_ids(HOLDOUT_PATH))
    print(f"寫入雲端資料庫：法條 {len(laws)} 塊、案例 {len(indexed)} 筆")
    write_db(url, config.embedding_dim, indexed, laws, cache)

    # 雲端的花費從本機目前的累計開始算，兩邊合計才不會超過上限
    local = load_spend(config.spend_path)["usd"]
    with psycopg.connect(url) as conn:
        conn.execute(SPEND_TABLE_SQL)
        conn.execute("UPDATE llm_spend SET usd = GREATEST(usd, %s) WHERE id = 1", (local,))
        usd = conn.execute("SELECT usd FROM llm_spend WHERE id = 1").fetchone()[0]
        n = conn.execute("SELECT count(*) FROM cases").fetchone()[0]
    print(f"完成：雲端案例 {n} 筆；累計花費從 {usd:.2f} 美元起算（上限見 Render 的 BUDGET_USD）")


if __name__ == "__main__":
    main()
