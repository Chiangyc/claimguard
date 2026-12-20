# 資料

| 資料夾 | 內容 | 進 git |
|---|---|---|
| `raw/` | 從主管機關網站蒐集的原始處分資料與法規全文 | 否 |
| `processed/` | 清理、標註後的 `cases.jsonl`、`laws.jsonl` | 是 |
| `testset/` | 評估用測試集 `testset.jsonl` | 是 |

## 資料來源

### 裁罰案例（已完成）

- 來源：[臺北市政府衛生局公告食品、藥品、醫療器材及化粧品違規廣告處罰案件統計表](https://data.gov.tw/dataset/133356)
- 授權：政府資料開放授權條款第 1 版
- 取得方式：`python scripts/fetch_cases.py`（下載每月 PDF → 抽表格 → 清理 → `processed/cases.jsonl`）
- 不保留「處分商號名稱」欄位；違規情節中的個人姓名原本就已由衛生局遮蔽（如「林OO」）
- 食藥署「違規廣告民眾查詢系統」的 robots.txt 禁止爬取，因此不使用

`cases.jsonl` 每行一筆：

| 欄位 | 說明 |
|---|---|
| `case_id` | 由月份、檔案、項次、產品名產生的固定 ID |
| `industry` | 食品／化粧品／藥品／醫療器材（依罰則法規判斷） |
| `product_name`、`channel` | 產品名稱、刊登管道 |
| `decision_date` | 裁處書發文日期 |
| `ad_claims` | 從違規情節中抽出的廣告原文片段 |
| `violation_text` | 違規情節全文 |
| `law`、`fine` | 罰則條文、罰鍰金額 |
| `source_url` | 原始 PDF 連結 |

### 案例標註

- 取得方式：`python scripts/tag_cases.py`（可加 `--limit 10` 試跑；中斷後重跑會從上次停下的地方繼續）
- 模型：Gemini（`.env` 的 `LLM_MODEL`），prompt 在 `claimguard/prompts/tag_cases.md`
- 每次送 5 筆；結果經程式驗證（標籤須在 31 個之內、觸發詞須逐字出現在原文），不合格的單獨重送一次，仍不合格則只保留通過驗證的部分
- 非 API 產生的標註放在 `annotations/<來源>/*.json`（格式同 prompt 的輸出），以 `python scripts/import_tags.py annotations/<來源> --model <名稱>` 匯入，驗證規則相同
- 目前 474 筆：前 96 筆由 `gemini-3.5-flash` 標註，其餘 378 筆由 `claude-opus-5-5` 標註（`annotations/claude/`），兩者標準可能略有差異
- 輸出 `processed/cases_tagged.jsonl`：在 `cases.jsonl` 的欄位之外，多了

| 欄位 | 說明 |
|---|---|
| `tags` | 違規標籤清單 |
| `trigger_words` | 每個標籤對應的觸發詞（皆為原文逐字片段） |
| `tag_status` | `ok` 一次通過／`retried` 重送後通過／`repaired` 刪除不合格部分後保留 |
| `tag_model` | 標註使用的模型 |

### 測試集（已完成）

- 取得方式：`python scripts/make_testset.py`（固定亂數種子，重跑結果相同）
- 共 100 筆，每筆都通過與標註相同的程式驗證：
  - 保留案例 50 筆：從 Claude 標註的案例依產業分層抽樣（食品 30、化粧品 15、醫療器材 4、藥品 1），排除與其他案例近似重複者；標準答案沿用案例標註。這些案例列在 `testset/holdout_ids.txt`，`build_index.py` 不會把它們寫入索引（資料庫現有 424 筆案例）
  - 自撰合規文案 30 筆（`testset/written.jsonl`）：只使用認定準則「通常得使用之詞句」，標準答案為無標籤，用來量測誤報；其中刻意包含「調整體質」「促進新陳代謝」「幫助入睡」等與標籤定義相近、但法規允許的詞句
  - 自撰違規文案 20 筆（同上檔案）：完整的一段廣告，合規句與違規句混在一起
- 限制：標準答案由同一個模型（Claude）標註與撰寫，未經人工逐筆複核

| 欄位 | 說明 |
|---|---|
| `id` | 案例 ID，或自撰的 `w-ok-NN`、`w-bad-NN` |
| `source` | `holdout` 或 `written` |
| `industry`、`text` | 產業、文案 |
| `tags`、`trigger_words` | 標準答案 |

### 法條（已完成）

- 來源：[全國法規資料庫 Open API](https://law.moj.gov.tw/api/swagger/ui/index)（中文法規、中文命令整包 JSON）
- 取得方式：`python scripts/fetch_laws.py`（加 `--refresh` 重新下載最新版）
- 收錄 7 部：食品安全衛生管理法、健康食品管理法、化粧品衛生安全管理法、藥事法、醫療器材管理法，以及食品、化粧品兩份廣告違規認定準則
- 法規依「條」切塊；兩份認定準則的附件（違規詞句例示、可使用詞句例示）依頁切塊
- 全國法規資料庫網站的 robots.txt 禁止爬取網頁，因此只用官方 Open API 與其提供的附件下載網址，不爬網頁

`laws.jsonl` 每行一塊：

| 欄位 | 說明 |
|---|---|
| `chunk_id` | `法規名稱#條號`，附件為 `法規名稱#附件一`（多頁加 `-p2`） |
| `law_name`、`article` | 法規名稱、條號（如 `28`、`28-1`、`附件一`） |
| `chunk_type` | `article` 或 `attachment` |
| `chapter` | 所屬章名；附件為附件標題 |
| `text` | 條文或附件內容 |
| `industries` | 適用產業 |
| `law_level`、`version_date` | 法律／命令、法規最後異動日期 |
| `url` | 法規或附件網址 |

### 待蒐集

- 其他縣市衛生局的處分資料（擴充案例數，尤其藥品與醫療器材）

每筆資料保留原始來源連結。
