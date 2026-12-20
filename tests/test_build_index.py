import pytest

import scripts.build_index as bi


def test_case_embed_text_uses_claims_then_fallback():
    assert bi.case_embed_text({"ad_claims": ["…甩油…", "…排毒…"]}) == "…甩油…\n…排毒…"
    assert bi.case_embed_text({"ad_claims": [], "violation_text": "全文"}) == "全文"


def test_law_embed_text_includes_context():
    art = {"chunk_type": "article", "law_name": "食品安全衛生管理法", "article": "28",
           "chapter": "第 五 章 食品標示及廣告管理", "text": "食品不得為醫療效能之標示。"}
    assert bi.law_embed_text(art).startswith("食品安全衛生管理法 第28條（第 五 章 食品標示及廣告管理）\n")
    att = {"chunk_type": "attachment", "law_name": "化粧品準則", "article": "附件一",
           "chapter": "附件一：涉及影響生理機能之詞句", "text": "1. 活化毛囊"}
    assert bi.law_embed_text(att) == "化粧品準則 附件一：涉及影響生理機能之詞句\n1. 活化毛囊"


def test_to_pgvector():
    assert bi.to_pgvector([0.5, -1.0, 1e-8]) == "[0.5,-1,1e-08]"


def test_schema_sql_fills_dimension():
    sql = bi.schema_sql(768)
    assert "vector(768)" in sql and "{dim}" not in sql


def test_embedding_cache_skips_known_and_duplicates(tmp_path):
    cache = bi.EmbeddingCache(tmp_path / "c.json")
    assert cache.missing(["a", "b", "a"]) == ["a", "b"]
    cache.add(["a"], [[1.0, 0.0]])
    assert cache.missing(["a", "b"]) == ["b"]
    cache.save()
    reloaded = bi.EmbeddingCache(tmp_path / "c.json")
    assert reloaded.get("a") == [1.0, 0.0]
    with pytest.raises(ValueError):
        cache.add(["x", "y"], [[1.0]])
