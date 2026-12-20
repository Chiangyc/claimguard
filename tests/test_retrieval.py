import datetime as dt

import pytest

from claimguard import retrieval as rt


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        self.conn.calls.append((sql, params))
        self._rows = self.conn.responder(sql, params)

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return FakeCursor(self)


def case_row(cid, score):
    return {"case_id": cid, "product_name": "P", "violation_text": "情節", "law": "食安法第28條",
            "decision_date": dt.date(2026, 3, 1), "source_url": "u", "score": score}


def law_row(name, art, score):
    return {"law_name": name, "article": art, "text": "條文", "version_date": None, "score": score}


def make(responder, **kw):
    conn = FakeConn(responder)
    embeds = []

    def embed_fn(text):
        embeds.append(text)
        return [0.1, 0.2]
    r = rt.PgVectorRetriever("db", embed_fn=embed_fn, connect=lambda url: conn, **kw)
    return r, conn, embeds


def test_search_cases_filters_by_tag_industry_and_threshold():
    r, conn, _ = make(lambda sql, p: [case_row("a", 0.8), case_row("b", 0.59)], min_case_score=0.6)
    cases = r.search_cases("文案", "燃脂瘦身", "食品", 3)
    assert [c.case_id for c in cases] == ["a"]
    assert cases[0].date == "2026-03-01" and cases[0].explanation == "情節"
    sql, params = conn.calls[0]
    assert params["tag"] == "燃脂瘦身" and params["industry"] == "食品" and params["k"] == 3
    assert "ANY(tags)" in sql and params["q"] == "[0.1,0.2]"


def test_query_vector_computed_once_per_text():
    r, _, embeds = make(lambda sql, p: [])
    r.search_cases("同一篇", "治療", "食品", 2)
    r.search_cases("同一篇", "發炎", "食品", 2)
    r.search_laws("同一篇", "治療", "食品", 2)
    assert embeds == ["同一篇"]


def test_search_laws_puts_core_articles_first_in_fixed_order():
    def responder(sql, p):
        if sql is rt.CORE_LAW_SQL:  # 資料庫回傳順序故意打亂
            return [law_row("食品安全衛生管理法", "45", 0.5), law_row("食品安全衛生管理法", "28", 0.4)]
        return [law_row("食品準則", "附件一", 0.7)]
    r, conn, _ = make(responder)
    laws = r.search_laws("文案", "治療", "食品", 2)
    assert [(l.law_name, l.article) for l in laws] == [
        ("食品安全衛生管理法", "28"), ("食品安全衛生管理法", "45"), ("食品準則", "附件一")]
    similar = [p for sql, p in conn.calls if sql is rt.SIMILAR_LAW_SQL][0]
    assert similar["industry"] == "食品" and similar["k"] == 2
    assert similar["names"] == ["食品安全衛生管理法"] * 2 and similar["articles"] == ["28", "45"]


def test_unknown_industry_has_no_core_query():
    r, conn, _ = make(lambda sql, p: [])
    assert r.search_laws("文案", "治療", "其他", 2) == []
    assert all(sql is not rt.CORE_LAW_SQL for sql, _ in conn.calls)


def test_core_articles_cover_cited_laws():
    """案例實際引用的條文都要在核心條文內。"""
    cited = {"食品": {"28"}, "化粧品": {"10"}, "藥品": {"65", "69"}, "醫療器材": {"46"}}
    for industry, arts in cited.items():
        assert arts <= {a for _, a in rt.CORE_ARTICLES[industry]}


# ---------- 對本機資料庫的整合測試（沒有資料庫時略過，不呼叫 API） ----------

def _db():
    psycopg = pytest.importorskip("psycopg")
    from claimguard.config import config
    try:
        return psycopg.connect(config.database_url, connect_timeout=2), config.database_url
    except psycopg.OperationalError:
        pytest.skip("本機資料庫未啟動")


def test_integration_real_database():
    conn, url = _db()
    with conn, conn.cursor() as cur:
        cur.execute("SELECT case_id, industry, tags[1], embedding::text FROM cases WHERE cardinality(tags) > 0 LIMIT 1")
        cid, industry, tag, vec = cur.fetchone()
    vector = [float(x) for x in vec.strip("[]").split(",")]
    r = rt.PgVectorRetriever(url, embed_fn=lambda text: vector)

    cases = r.search_cases("任意", tag, industry, 3)
    assert cases[0].case_id == cid and cases[0].score > 0.99

    laws = r.search_laws("任意", tag, industry, 2)
    core = rt.CORE_ARTICLES[industry]
    assert [(l.law_name, l.article) for l in laws[:len(core)]] == core
    assert len(laws) == len(core) + 2


def test_load_tag_prevalence_filters_unknown_tags_and_bad_values():
    rows = [{"tag": "保證承諾", "p": 0.2}, {"tag": "不存在的標籤", "p": 0.1}, {"tag": "燃脂瘦身", "p": 1.5}]
    conn = FakeConn(lambda sql, params: rows)
    assert rt.load_tag_prevalence("db", connect=lambda url: conn) == {"保證承諾": 0.2}


def test_integration_tag_prevalence_matches_cases_table():
    conn, url = _db()
    with conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cases WHERE '立即速效' = ANY(tags)")
        n = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM cases")
        total = cur.fetchone()[0]
    prev = rt.load_tag_prevalence(url)
    assert abs(prev["立即速效"] - n / total) < 1e-9
    assert set(prev) <= set(__import__("claimguard.tags", fromlist=["ALL_TAGS"]).ALL_TAGS)
