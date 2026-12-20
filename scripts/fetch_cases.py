"""蒐集裁罰案例：臺北市政府衛生局違規廣告處罰案件統計表。

資料來源：政府資料開放平臺 dataset 133356（政府資料開放授權條款第 1 版）
  https://data.gov.tw/dataset/133356
每月公告三份 PDF：食品／健康食品、化粧品、藥品／醫療器材／一般商品。

步驟：
  1. 下載檔案清單（CSV，Big5）
  2. 逐一下載 PDF 到 data/raw/taipei/（已下載的會跳過）
  3. 用 pdfplumber 抽表格，處理跨頁斷行
  4. 清理欄位、抽出廣告原文，輸出 data/processed/cases.jsonl

不保留「處分商號名稱」欄位：審查用不到，且可能是個人商號。

執行：python scripts/fetch_cases.py
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

INDEX_URL = (
    "https://data.taipei/api/dataset/80bbc388-4f91-4d3f-96f9-ab81fa33feca"
    "/resource/58d64ef9-63e8-4589-9417-a526fc985ba1/download"
)
SOURCE = "臺北市政府衛生局違規廣告處罰案件統計表（data.gov.tw/dataset/133356）"
HEADERS = {"User-Agent": "ClaimGuard-research/0.1"}
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "taipei"
OUT_PATH = ROOT / "data" / "processed" / "cases.jsonl"

COLUMNS = ["項次", "裁處書發文日期", "產品名稱", "來源", "違規情節", "處分商號名稱", "罰鍰金額(元)", "罰則註記", "排名"]


@dataclass
class CaseRecord:
    case_id: str
    industry: str          # 食品、化粧品、藥品、醫療器材、其他
    product_name: str
    channel: str           # 來源：網站、電視、廣播…
    decision_date: str     # ISO 格式
    ad_claims: list[str]   # 從違規情節中抽出的廣告原文片段
    violation_text: str    # 違規情節全文
    law: str               # 罰則註記
    fine: int | None
    report_month: str      # 例如 2025-12
    source: str
    source_url: str


# ---------- 純函式（有測試） ----------

def roc_to_iso(roc: str) -> str:
    """民國日期 114/12/31 → 2025-12-31。格式不符時回傳空字串。"""
    m = re.fullmatch(r"\s*(\d{2,3})[/.-](\d{1,2})[/.-](\d{1,2})\s*", roc or "")
    if not m:
        return ""
    y, mo, d = (int(x) for x in m.groups())
    return f"{y + 1911:04d}-{mo:02d}-{d:02d}"


def report_month(title: str) -> str:
    """從檔名「…114年12月份…」取出 2025-12。"""
    m = re.search(r"(\d{2,3})年(\d{1,2})月", title)
    return f"{int(m.group(1)) + 1911:04d}-{int(m.group(2)):02d}" if m else ""


def parse_fine(s: str) -> int | None:
    digits = re.sub(r"[^\d]", "", s or "")
    return int(digits) if digits else None


def clean_cell(s: str | None) -> str:
    """去掉 PDF 斷行造成的換行，並把連續空白縮成一個。"""
    return re.sub(r"[ \t\u3000]+", " ", (s or "").replace("\n", "")).strip()


def classify_industry(law: str, file_title: str) -> str:
    """依罰則的法規名稱判斷產業；判斷不出來時依檔名。"""
    if "健康食品" in law or "食品安全衛生" in law:
        return "食品"
    if "化粧品" in law or "化妝品" in law:
        return "化粧品"
    if "醫療器材" in law:
        return "醫療器材"
    if "藥事法" in law:
        return "藥品"
    if "化粧品" in file_title:
        return "化粧品"
    if "食品" in file_title:
        return "食品"
    return "其他"


def extract_claims(text: str) -> list[str]:
    """抽出違規情節中引用的廣告原文。

    衛生局的寫法通常是：…廣告，內容述及略以：「…原文…」，涉及誇大…
    取最外層「」包住的內容；巢狀的「」（例如產品名）保留在內。
    """
    claims, depth, buf = [], 0, []
    for ch in text:
        if ch == "「":
            if depth > 0:
                buf.append(ch)
            depth += 1
        elif ch == "」" and depth > 0:
            depth -= 1
            if depth == 0:
                claims.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        elif depth > 0:
            buf.append(ch)
    # 很短的引號內容通常是產品名或媒體名，不是宣稱
    return [c for c in claims if (len(c) >= 15 and "…" in c) or len(c) >= 30]


def merge_rows(rows: list[list[str | None]]) -> list[list[str]]:
    """合併表格列。

    - 去掉每頁重複的表頭
    - 項次與發文日期都是空的列，是上一筆跨頁的延續，接到上一筆後面
    - 項次空白但有發文日期的列，是獨立的一筆（原表有時漏編項次）
    """
    merged: list[list[str]] = []
    for row in rows:
        cells = [(c or "") for c in row]
        if len(cells) < len(COLUMNS):
            cells += [""] * (len(COLUMNS) - len(cells))
        cells = cells[: len(COLUMNS)]
        if clean_cell(cells[0]) == "項次":
            continue
        is_continuation = not clean_cell(cells[0]) and not clean_cell(cells[1])
        if is_continuation and merged:
            prev = merged[-1]
            merged[-1] = [p + c for p, c in zip(prev, cells)]
            continue
        if not any(clean_cell(c) for c in cells):
            continue
        merged.append(cells)
    return merged


def make_case_id(month: str, industry_file: str, row_no: str, product: str) -> str:
    h = hashlib.sha1(f"{month}|{industry_file}|{row_no}|{product}".encode()).hexdigest()[:8]
    return f"tp-{month}-{h}"


def to_record(cells: list[str], title: str, url: str) -> CaseRecord:
    c = {k: clean_cell(v) for k, v in zip(COLUMNS, cells)}
    month = report_month(title)
    law = c["罰則註記"]
    return CaseRecord(
        case_id=make_case_id(month, title, c["項次"], c["產品名稱"]),
        industry=classify_industry(law, title),
        product_name=c["產品名稱"],
        channel=c["來源"],
        decision_date=roc_to_iso(c["裁處書發文日期"]),
        ad_claims=extract_claims(c["違規情節"]),
        violation_text=c["違規情節"],
        law=law,
        fine=parse_fine(c["罰鍰金額(元)"]),
        report_month=month,
        source=SOURCE,
        source_url=url,
    )


# ---------- 下載與解析 ----------

def fetch_index(session) -> list[dict[str, str]]:
    raw = session.get(INDEX_URL, headers=HEADERS, timeout=60).content
    text = raw.decode("big5hkscs", errors="replace")
    return [r for r in csv.DictReader(io.StringIO(text)) if r.get("檔案格式", "").upper() == "PDF"]


def download(session, url: str, title: str) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / (re.sub(r"[^\w\u4e00-\u9fff]+", "_", title)[:80] + ".pdf")
    if path.exists() and path.stat().st_size > 0:
        return path
    resp = session.get(url, headers=HEADERS, timeout=120)
    resp.raise_for_status()
    if not resp.content.startswith(b"%PDF"):
        raise ValueError(f"下載到的不是 PDF：{title}")
    path.write_bytes(resp.content)
    time.sleep(1)  # 對政府網站客氣一點
    return path


def parse_pdf(path: Path) -> list[list[str]]:
    import pdfplumber

    rows: list[list[str | None]] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                rows.extend(table)
    return merge_rows(rows)


def main() -> None:
    import requests

    session = requests.Session()
    index = fetch_index(session)
    print(f"檔案清單：{len(index)} 份 PDF")

    records: dict[str, CaseRecord] = {}
    for item in index:
        title, url = item["資料集名稱"], item["檔案連結"]
        try:
            path = download(session, url, title)
            rows = parse_pdf(path)
        except Exception as e:  # 單一檔案失敗不影響其他檔案
            print(f"  ✗ {title}：{e}", file=sys.stderr)
            continue
        for cells in rows:
            rec = to_record(cells, title, url)
            records[rec.case_id] = rec
        print(f"  ✓ {title}：{len(rows)} 筆")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for rec in sorted(records.values(), key=lambda r: (r.report_month, r.case_id)):
            f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
    print(f"輸出 {len(records)} 筆 → {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
