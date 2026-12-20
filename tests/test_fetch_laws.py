from scripts.fetch_laws import (
    attachment_label, chunk_articles, clean_text, iso_date, parse_article_no, select_laws,
)

LAW = {
    "LawName": "食品安全衛生管理法",
    "LawLevel": "法律",
    "LawModifiedDate": "20190612",
    "LawURL": "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=L0040001",
    "LawAbandonNote": "",
    "LawArticles": [
        {"ArticleType": "C", "ArticleNo": "", "ArticleContent": "    第 五 章 食品標示及廣告管理"},
        {"ArticleType": "A", "ArticleNo": "第 28 條",
         "ArticleContent": "食品…不得有不實、誇張或易生誤解之情形。\r\n食品不得為醫療效能之標示、宣傳或廣告。"},
        {"ArticleType": "A", "ArticleNo": "第 28-1 條", "ArticleContent": "（刪除）"},
        {"ArticleType": "C", "ArticleNo": "", "ArticleContent": "第 九 章 罰則"},
        {"ArticleType": "A", "ArticleNo": "第 45 條", "ArticleContent": "違反第二十八條第一項…處新臺幣四萬元以上…"},
    ],
}


def test_parse_article_no():
    assert parse_article_no("第 28 條") == "28"
    assert parse_article_no("第 28-1 條") == "28-1"
    assert parse_article_no("第五章") == ""


def test_iso_date_and_clean_text():
    assert iso_date("20190612") == "2019-06-12"
    assert iso_date("") == ""
    assert clean_text("  一、甲\r\n\r\n  二、乙  ") == "一、甲\n二、乙"


def test_attachment_label():
    assert attachment_label("附件一：涉及影響生理機能或改變身體結構之詞句.PDF") == "附件一"
    assert attachment_label("附件二.PDF") == "附件二"


def test_chunk_articles_by_article_with_chapter():
    chunks = chunk_articles(LAW, ["食品"])
    assert [(c.article, c.chapter) for c in chunks] == [
        ("28", "第 五 章 食品標示及廣告管理"),
        ("45", "第 九 章 罰則"),
    ]  # 已刪除的 28-1 不收
    c = chunks[0]
    assert c.chunk_id == "食品安全衛生管理法#28"
    assert c.text.count("\n") == 1 and "\r" not in c.text
    assert c.version_date == "2019-06-12" and c.industries == ["食品"]


def test_select_laws_skips_abandoned_and_unrelated():
    laws = [
        LAW,
        {"LawName": "藥事法", "LawAbandonNote": "廢"},
        {"LawName": "道路交通管理處罰條例", "LawAbandonNote": ""},
    ]
    assert list(select_laws(laws)) == ["食品安全衛生管理法"]
