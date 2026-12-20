"""把案例與法條轉成向量，寫入 PostgreSQL + pgvector。

前一步：fetch_laws.py 產生 laws.jsonl；fetch_cases.py + tag_cases.py 產生 cases_tagged.jsonl

流程：
  1. 讀入 laws.jsonl 與 cases_tagged.jsonl（沒有就略過案例）
  2. 組出每筆要 embedding 的文字
  3. 算 embedding；結果存在 data/cache/，文字沒變就不會重算（不浪費 API 額度）
  4. 建立資料表（claimguard/db/schema.sql），整批寫入（重跑會覆蓋）；
     data/testset/holdout_ids.txt 列出的測試集案例不寫入

執行：
  python scripts/build_index.py              # embedding + 寫入資料庫
  python scripts/build_index.py --skip-db    # 只算 embedding（還沒裝資料庫時）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PROCESSED = ROOT / "data" / "processed"
CACHE_DIR = ROOT / "data" / "cache"
SCHEMA_PATH = ROOT / "claimguard" / "db" / "schema.sql"
HOLDOUT_PATH = ROOT / "data" / "testset" / "holdout_ids.txt"  # 測試集保留的案例，不放進索引
MAX_EMBED_CHARS = 2000


# ---------- 純函式（有測試） ----------

def case_embed_text(case: dict) -> str:
    """案例用廣告原文做 embedding，因為使用者輸入的也是廣告文案。"""
    text = "\n".join(case.get("ad_claims") or []) or case.get("violation_text", "")
    return text[:MAX_EMBED_CHARS]


def law_embed_text(chunk: dict) -> str:
    """法條加上法規名稱、條號、章名，讓「食品」「廣告」這類上下文也進到向量裡。"""
    if chunk["chunk_type"] == "article":
        head = f"{chunk['law_name']} 第{chunk['article']}條（{chunk.get('chapter', '')}）"
    else:
        head = f"{chunk['law_name']} {chunk.get('chapter', '')}"
    return f"{head}\n{chunk['text']}"[:MAX_EMBED_CHARS]


def text_key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


def schema_sql(dim: int) -> str:
    return SCHEMA_PATH.read_text(encoding="utf-8").replace("{dim}", str(dim))


class EmbeddingCache:
    """以文字的 SHA-1 為鍵，把向量存在 JSON 檔。換模型或維度會用不同的檔案。"""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, list[float]] = {}
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))

    def missing(self, texts: list[str]) -> list[str]:
        seen, out = set(), []
        for t in texts:
            k = text_key(t)
            if k not in self.data and k not in seen:
                seen.add(k)
                out.append(t)
        return out

    def add(self, texts: list[str], vectors: list[list[float]]) -> None:
        if len(texts) != len(vectors):
            raise ValueError("文字與向量數量不符")
        for t, v in zip(texts, vectors):
            self.data[text_key(t)] = v

    def get(self, text: str) -> list[float]:
        return self.data[text_key(text)]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")


def exclude_holdout(cases: list[dict], holdout_ids: set[str]) -> list[dict]:
    """測試集保留的案例不進索引，評估時才不會檢索到「自己」。"""
    return [c for c in cases if c["case_id"] not in holdout_ids]


def read_holdout_ids(path: Path) -> set[str]:
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()} if path.exists() else set()


# ---------- 執行 ----------

def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")] if path.exists() else []


def embed_all(cache: EmbeddingCache, texts: list[str], batch: int = 100) -> None:
    from claimguard.llm import embed

    todo = cache.missing(texts)
    print(f"  需要計算 embedding：{len(todo)} 筆（快取已有 {len(texts) - len(todo)} 筆）")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        cache.add(chunk, embed(chunk, task="RETRIEVAL_DOCUMENT"))
        cache.save()  # 每批都存，中斷也不會白算


def write_db(database_url: str, dim: int, cases: list[dict], laws: list[dict], cache: EmbeddingCache) -> None:
    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute(schema_sql(dim))
        cur.execute("TRUNCATE laws")
        cur.executemany(
            """INSERT INTO laws (chunk_id, law_name, article, chunk_type, chapter, text, industries,
                                 law_level, version_date, url, embedding)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)""",
            [(c["chunk_id"], c["law_name"], c["article"], c["chunk_type"], c["chapter"], c["text"],
              c["industries"], c["law_level"], c["version_date"] or None, c["url"],
              to_pgvector(cache.get(law_embed_text(c)))) for c in laws],
        )
        if cases:
            cur.execute("TRUNCATE cases")
            cur.executemany(
                """INSERT INTO cases (case_id, industry, product_name, channel, decision_date, ad_claims,
                                      violation_text, law, fine, tags, trigger_words, source_url, embedding)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)""",
                [(c["case_id"], c["industry"], c["product_name"], c["channel"], c["decision_date"] or None,
                  case_embed_text(c), c["violation_text"], c["law"], c["fine"], c.get("tags", []),
                  Jsonb(c.get("trigger_words", {})), c["source_url"],
                  to_pgvector(cache.get(case_embed_text(c)))) for c in cases],
            )
        conn.commit()
    print(f"  寫入資料庫：法條 {len(laws)} 塊、案例 {len(cases)} 筆")


def main() -> None:
    from claimguard.config import config

    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-db", action="store_true", help="只算 embedding，不寫入資料庫")
    args = ap.parse_args()

    laws = read_jsonl(PROCESSED / "laws.jsonl")
    cases = read_jsonl(PROCESSED / "cases_tagged.jsonl")
    if not cases:
        print("⚠ 找不到 cases_tagged.jsonl，這次只處理法條")
    print(f"法條 {len(laws)} 塊、案例 {len(cases)} 筆；模型 {config.embedding_model}，{config.embedding_dim} 維")

    cache = EmbeddingCache(CACHE_DIR / f"embeddings-{config.embedding_model}-{config.embedding_dim}.json")
    embed_all(cache, [law_embed_text(c) for c in laws] + [case_embed_text(c) for c in cases])

    if args.skip_db:
        print("略過資料庫（--skip-db）")
        return
    # embedding 仍算全部案例（make_testset.py 需要），寫入資料庫時才排除保留案例
    holdout = read_holdout_ids(HOLDOUT_PATH)
    indexed = exclude_holdout(cases, holdout)
    print(f"  排除測試集保留案例 {len(cases) - len(indexed)} 筆")
    write_db(config.database_url, config.embedding_dim, indexed, laws, cache)


if __name__ == "__main__":
    main()
