from scripts.fetch_cases import (
    classify_industry, clean_cell, extract_claims, merge_rows, parse_fine, report_month,
    roc_to_iso, to_record,
)

HEADER = ["項次", "裁處書發文日期", "產品名稱", "來源", "違規情節", "處分商號名稱", "罰鍰金額(元)", "罰則註記", "排名"]
LAW = "食品安全衛生管理法(103.02.5修正公布)第28條第1項"


def test_roc_to_iso():
    assert roc_to_iso("114/12/31") == "2025-12-31"
    assert roc_to_iso("115/3/5") == "2026-03-05"
    assert roc_to_iso("") == ""
    assert roc_to_iso("114/12/31114/12/31") == ""


def test_report_month_and_fine():
    assert report_month("臺北市政府衛生局114年12月份處理化粧品違規廣告") == "2025-12"
    assert parse_fine("330,000") == 330000
    assert parse_fine("") is None


def test_clean_cell_removes_pdf_line_breaks():
    assert clean_cell("食品安全衛生\n管理法") == "食品安全衛生管理法"
    assert clean_cell("8more 暢銷  花果組\n") == "8more 暢銷 花果組"


def test_classify_industry_prefers_law():
    assert classify_industry(LAW, "藥品、醫療器材及一般商品") == "食品"
    assert classify_industry("醫療器材管理法第46條", "") == "醫療器材"
    assert classify_industry("藥事法第65條", "") == "藥品"
    assert classify_industry("化粧品衛生安全管理法第10條第1項", "") == "化粧品"
    assert classify_industry("", "處理化粧品違規廣告") == "化粧品"


def test_extract_claims_keeps_nested_quotes_and_skips_names():
    text = ("受處分人於「蝦皮購物」網站刊登「XX魚油」食品廣告，內容述及略以："
            "「…護心血管…頭痛很常是「腦血管壓力過高」…」等詞句，涉及誇張。")
    assert extract_claims(text) == ["…護心血管…頭痛很常是「腦血管壓力過高」…"]


def test_merge_rows_joins_page_continuation():
    rows = [
        HEADER,
        ["1", "114/12/31", "產品A", "電視", "前半段", "某公司", "330,000", "食品安全衛生", "1"],
        HEADER,  # 下一頁的表頭
        ["", "", "", "", "後半段", "", "", "管理法", ""],
        ["2", "114/12/11", "產品B", "網站", "情節B", "某公司", "210,000", LAW, "2"],
    ]
    merged = merge_rows(rows)
    assert len(merged) == 2
    assert merged[0][4] == "前半段後半段" and merged[0][7] == "食品安全衛生管理法"


def test_merge_rows_keeps_row_without_number_but_with_date():
    rows = [
        ["1", "115/03/24", "產品A", "網站", "情節A", "", "40,000", LAW, ""],
        ["", "115/03/30", "產品B", "網站", "情節B", "", "40,000", LAW, ""],
    ]
    assert [r[2] for r in merge_rows(rows)] == ["產品A", "產品B"]


def test_to_record():
    cells = ["1", "114/12/31", "產品A", "電視",
             "於電視宣播食品廣告，內容述及略以：「…保證7天瘦6公斤…不用節食…」等詞句",
             "某公司", "330,000", LAW, "1"]
    rec = to_record(cells, "臺北市政府衛生局114年12月份處理食品、健康食品違規廣告", "https://x")
    assert rec.industry == "食品" and rec.decision_date == "2025-12-31" and rec.fine == 330000
    assert rec.ad_claims == ["…保證7天瘦6公斤…不用節食…"]
    assert rec.case_id.startswith("tp-2025-12-")
    assert not hasattr(rec, "company")  # 不保留處分商號
