"""蒐集法條：全國法規資料庫 Open API。

資料來源：https://law.moj.gov.tw/api/swagger/ui/index
  - 中文法規（法律）：https://law.moj.gov.tw/api/ch/law/json
  - 中文命令（認定準則等）：https://law.moj.gov.tw/api/ch/order/json
  兩者都是整包 ZIP，內含所有法規的 JSON。

步驟：
  1. 下載兩個 ZIP 到 data/raw/laws/（已存在則跳過，加 --refresh 重新下載）
  2. 挑出 TARGET_LAWS 中的法規，依「條」切塊，保留章名、條號、異動日期
  3. 下載兩份認定準則的附件 PDF（違規詞句例示、可使用詞句例示），依頁切塊
  4. 輸出 data/processed/laws.jsonl

執行：python scripts/fetch_laws.py [--refresh]
"""

from __future__ import annotations

import json
import re
import sys
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

API = {
    "law": "https://law.moj.gov.tw/api/ch/law/json",
    "order": "https://law.moj.gov.tw/api/ch/order/json",
}
HEADERS = {"User-Agent": "ClaimGuard-research/0.1"}
ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "laws"
OUT_PATH = ROOT / "data" / "processed" / "laws.jsonl"

# 法規名稱 → 適用產業
TARGET_LAWS: dict[str, list[str]] = {
    "食品安全衛生管理法": ["食品"],
    "健康食品管理法": ["食品"],
    "食品及相關產品標示宣傳廣告涉及不實誇張易生誤解或醫療效能認定準則": ["食品"],
    "化粧品衛生安全管理法": ["化粧品"],
    "化粧品標示宣傳廣告涉及虛偽誇大或醫療效能認定準則": ["化粧品"],
    "藥事法": ["藥品"],
    "醫療器材管理法": ["醫療器材"],
}
# 只下載這些法規的附件（認定準則的詞句例示表）
ATTACHMENT_LAWS = {
    "食品及相關產品標示宣傳廣告涉及不實誇張易生誤解或醫療效能認定準則",
    "化粧品標示宣傳廣告涉及虛偽誇大或醫療效能認定準則",
}


@dataclass
class LawChunk:
    chunk_id: str
    law_name: str
    article: str            # 條號，如 "28"、"28-1"；附件為 "附件一"
    chunk_type: str         # article 或 attachment
    chapter: str            # 所屬章名，例如「第 五 章 食品標示及廣告管理」
    text: str
    industries: list[str] = field(default_factory=list)
    law_level: str = ""     # 法律、命令
    version_date: str = ""  # 法規最後異動日期 YYYY-MM-DD
    url: str = ""


# ---------- 純函式（有測試） ----------

def parse_article_no(raw: str) -> str:
    """「第 28 條」→ "28"；「第 28-1 條」→ "28-1"。格式不符回傳空字串。"""
    m = re.fullmatch(r"\s*第\s*(\d+(?:-\d+)?)\s*條\s*", raw or "")
    return m.group(1) if m else ""


def iso_date(yyyymmdd: str) -> str:
    s = (yyyymmdd or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else ""


def clean_text(s: str) -> str:
    """統一換行，去掉行首尾空白與空行。"""
    lines = [ln.strip() for ln in (s or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(ln for ln in lines if ln)


def attachment_label(file_name: str) -> str:
    """「附件一：涉及影響生理機能…PDF」→「附件一」。"""
    m = re.match(r"(附件[一二三四五六七八九十\d]+)", file_name or "")
    return m.group(1) if m else re.sub(r"\.pdf$", "", file_name or "", flags=re.I)


def chunk_articles(law: dict, industries: list[str]) -> list[LawChunk]:
    """把一部法規依「條」切塊。ArticleType C 是章節標題，A 是條文。"""
    name = law["LawName"]
    chunks, chapter = [], ""
    for art in law.get("LawArticles", []):
        if art.get("ArticleType") == "C":
            chapter = re.sub(r"\s+", " ", art.get("ArticleContent", "")).strip()
            continue
        no = parse_article_no(art.get("ArticleNo", ""))
        text = clean_text(art.get("ArticleContent", ""))
        if not no or not text:
            continue
        if re.fullmatch(r"[（(]?刪除[）)]?。?", text):
            continue  # 已刪除的條文
        chunks.append(LawChunk(
            chunk_id=f"{name}#{no}",
            law_name=name,
            article=no,
            chunk_type="article",
            chapter=chapter,
            text=text,
            industries=industries,
            law_level=law.get("LawLevel", ""),
            version_date=iso_date(law.get("LawModifiedDate", "")),
            url=law.get("LawURL", ""),
        ))
    return chunks


def select_laws(laws: list[dict]) -> dict[str, dict]:
    """依名稱挑出目標法規，排除已廢止的。"""
    return {
        L["LawName"]: L for L in laws
        if L.get("LawName") in TARGET_LAWS and not (L.get("LawAbandonNote") or "").strip()
    }


# ---------- 下載與解析 ----------

def load_bulk(session, kind: str, refresh: bool) -> list[dict]:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"ch_{kind}.zip"
    if refresh or not path.exists():
        resp = session.get(API[kind], headers=HEADERS, timeout=600)
        resp.raise_for_status()
        path.write_bytes(resp.content)
    with zipfile.ZipFile(path) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".json"))
        data = json.loads(zf.read(name).decode("utf-8-sig"))
    return data["Laws"]


def attachment_chunks(session, law: dict, industries: list[str]) -> list[LawChunk]:
    import pdfplumber

    name = law["LawName"]
    chunks = []
    for att in law.get("LawAttachements") or []:
        label = attachment_label(att.get("FileName", ""))
        fid = re.search(r"FileId=(\w+)", att.get("FileURL", ""))
        path = RAW_DIR / "attachments" / f"{fid.group(1) if fid else label}.pdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            resp = session.get(att["FileURL"], headers=HEADERS, timeout=60)
            resp.raise_for_status()
            if not resp.content.startswith(b"%PDF"):
                print(f"  ✗ {name} {label}：不是 PDF", file=sys.stderr)
                continue
            path.write_bytes(resp.content)
            time.sleep(1)
        title = re.sub(r"\.pdf$", "", att.get("FileName", ""), flags=re.I)
        with pdfplumber.open(path) as pdf:
            pages = [clean_text(p.extract_text() or "") for p in pdf.pages]
        for i, text in enumerate(pages, 1):
            if not text:
                continue
            suffix = f"-p{i}" if len(pages) > 1 else ""
            chunks.append(LawChunk(
                chunk_id=f"{name}#{label}{suffix}",
                law_name=name,
                article=label,
                chunk_type="attachment",
                chapter=title,
                text=text,
                industries=industries,
                law_level=law.get("LawLevel", ""),
                version_date=iso_date(law.get("LawModifiedDate", "")),
                url=att.get("FileURL", ""),
            ))
    return chunks


def main() -> None:
    import requests

    refresh = "--refresh" in sys.argv
    session = requests.Session()
    laws = load_bulk(session, "law", refresh) + load_bulk(session, "order", refresh)
    selected = select_laws(laws)

    missing = set(TARGET_LAWS) - set(selected)
    if missing:
        print(f"⚠ 找不到：{'、'.join(sorted(missing))}", file=sys.stderr)

    chunks: list[LawChunk] = []
    for name, law in selected.items():
        industries = TARGET_LAWS[name]
        arts = chunk_articles(law, industries)
        atts = attachment_chunks(session, law, industries) if name in ATTACHMENT_LAWS else []
        chunks += arts + atts
        print(f"  ✓ {name}（{iso_date(law['LawModifiedDate'])}）：{len(arts)} 條" + (f"、附件 {len(atts)} 塊" if atts else ""))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
    print(f"輸出 {len(chunks)} 塊 → {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
