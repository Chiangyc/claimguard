"""兩個知識庫的檢索：裁罰案例庫與法條庫。

使用 PostgreSQL + pgvector，案例、法條、向量都放在同一個資料庫（由 scripts/build_index.py 建立）。

篩選一律由程式決定，向量相似度只用來排序：
- 案例：同產業、且標註含該標籤 → 依相似度取前 k 筆；低於門檻的不算「相似案例」。
- 法條：只取該產業適用的法規 → 先放該產業的核心條文（禁止規定＋罰則），
  再依相似度補 k 塊（多半是認定準則的附件與條文）。
  只看相似度時，罰則條文幾乎不會排進前幾名，所以核心條文寫死在 CORE_ARTICLES。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from .schemas import Case, LawArticle

EmbedFn = Callable[[str], list[float]]

MAX_QUERY_CHARS = 2000  # 與 build_index.py 的 MAX_EMBED_CHARS 一致
MIN_CASE_SCORE = 0.6    # 餘弦相似度低於此值的案例不視為相似案例（暫定，待評估集校正）

# 各產業一定要附上的條文：(法規名稱, 條號)。順序即報告中的順序。
CORE_ARTICLES: dict[str, list[tuple[str, str]]] = {
    "食品": [("食品安全衛生管理法", "28"), ("食品安全衛生管理法", "45")],
    "化粧品": [("化粧品衛生安全管理法", "10"), ("化粧品衛生安全管理法", "20")],
    "藥品": [("藥事法", "69"), ("藥事法", "65"), ("藥事法", "91")],
    "醫療器材": [("醫療器材管理法", "46"), ("醫療器材管理法", "65")],
}

CASE_SQL = """
SELECT case_id, product_name, violation_text, law, decision_date, source_url,
       1 - (embedding <=> %(q)s::vector) AS score
FROM cases
WHERE industry = %(industry)s AND %(tag)s = ANY(tags)
ORDER BY embedding <=> %(q)s::vector
LIMIT %(k)s
"""

CORE_LAW_SQL = """
SELECT law_name, article, text, version_date,
       1 - (embedding <=> %(q)s::vector) AS score
FROM laws
WHERE chunk_type = 'article' AND (law_name, article) IN (SELECT * FROM UNNEST(%(names)s::text[], %(articles)s::text[]))
"""

SIMILAR_LAW_SQL = """
SELECT law_name, article, text, version_date,
       1 - (embedding <=> %(q)s::vector) AS score
FROM laws
WHERE %(industry)s = ANY(industries)
  AND NOT (chunk_type = 'article' AND (law_name, article) IN (SELECT * FROM UNNEST(%(names)s::text[], %(articles)s::text[])))
ORDER BY embedding <=> %(q)s::vector
LIMIT %(k)s
"""


def to_pgvector(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


def gemini_query_embedder() -> EmbedFn:
    """預設的查詢向量：與建索引同一個 embedding 模型，task 用 RETRIEVAL_QUERY。"""
    from .config import config
    from .llm import embed

    def fn(text: str) -> list[float]:
        return embed([text], config.embedding_model, "RETRIEVAL_QUERY", config.embedding_dim)[0]
    return fn


def row_to_case(row: dict[str, Any]) -> Case:
    date = row["decision_date"]
    return Case(
        case_id=row["case_id"],
        product_name=row["product_name"],
        explanation=row["violation_text"] or "",
        law=row["law"] or "",
        date=date.isoformat() if date else "",
        link=row["source_url"] or "",
        score=round(float(row["score"]), 4),
    )


def row_to_law(row: dict[str, Any]) -> LawArticle:
    date = row["version_date"]
    return LawArticle(
        law_name=row["law_name"],
        article=row["article"],
        text=row["text"],
        version_date=date.isoformat() if date else "",
        score=round(float(row["score"]), 4),
    )


def order_core(rows: list[dict[str, Any]], core: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """核心條文依 CORE_ARTICLES 的順序排列（資料庫回傳順序不固定）。"""
    rank = {key: i for i, key in enumerate(core)}
    return sorted(rows, key=lambda r: rank.get((r["law_name"], r["article"]), len(rank)))


class PgVectorRetriever:
    def __init__(
        self,
        database_url: str,
        embed_fn: EmbedFn | None = None,
        min_case_score: float = MIN_CASE_SCORE,
        connect: Callable[[str], Any] | None = None,
    ):
        self.database_url = database_url
        self.embed_fn = embed_fn or gemini_query_embedder()
        self.min_case_score = min_case_score
        self._connect = connect
        self._query_cache: dict[str, str] = {}

    # 同一篇文案在每個標籤都會查一次，向量只算一次
    def _query_vector(self, text: str) -> str:
        text = text[:MAX_QUERY_CHARS]
        if text not in self._query_cache:
            self._query_cache[text] = to_pgvector(self.embed_fn(text))
        return self._query_cache[text]

    def _fetch(self, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if self._connect is not None:
            conn = self._connect(self.database_url)
        else:
            import psycopg
            from psycopg.rows import dict_row
            conn = psycopg.connect(self.database_url, row_factory=dict_row)
        with conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())

    def search_cases(self, text: str, tag: str, industry: str, k: int) -> list[Case]:
        rows = self._fetch(CASE_SQL, {"q": self._query_vector(text), "industry": industry, "tag": tag, "k": k})
        return [row_to_case(r) for r in rows if float(r["score"]) >= self.min_case_score]

    def search_laws(self, text: str, tag: str, industry: str, k: int) -> list[LawArticle]:
        """回傳核心條文＋相似度前 k 塊（共最多 len(核心) + k 筆）。tag 目前不影響法條篩選。"""
        q = self._query_vector(text)
        core = CORE_ARTICLES.get(industry, [])
        keys = {"names": [n for n, _ in core], "articles": [a for _, a in core]}
        core_rows = order_core(self._fetch(CORE_LAW_SQL, {"q": q, **keys}), core) if core else []
        similar_rows = self._fetch(SIMILAR_LAW_SQL, {"q": q, "industry": industry, "k": k, **keys})
        return [row_to_law(r) for r in core_rows + similar_rows]


PREVALENCE_SQL = "SELECT tag, p FROM tag_prevalence"


def load_tag_prevalence(database_url: str, connect: Callable[[str], Any] | None = None) -> dict[str, float]:
    """從 tag_prevalence view 讀出每個標籤在裁罰案例中的比例（供 risk.combined_risk 使用）。

    只保留 tags.py 定義的 31 個標籤；比例由程式檢查必須介於 0 與 1。
    """
    from .tags import ALL_TAGS
    if connect is not None:
        conn = connect(database_url)
    else:
        import psycopg
        from psycopg.rows import dict_row
        conn = psycopg.connect(database_url, row_factory=dict_row)
    with conn, conn.cursor() as cur:
        cur.execute(PREVALENCE_SQL, {})
        rows = cur.fetchall()
    out = {}
    for r in rows:
        p = float(r["p"])
        if r["tag"] in ALL_TAGS and 0.0 <= p <= 1.0:
            out[r["tag"]] = p
    return out
