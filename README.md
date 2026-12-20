# ClaimGuard 宣稱守門員

檢查保健食品、化妝品、藥品、醫療器材廣告文案的 AI Agent：標出可能違法的功效宣稱，附上裁罰案例與法條作為依據，並改寫出能通過檢查的合規版本。

> 課程期末專案（Demo 版）。模型使用 Gemini 3.5 Flash，資料庫為 PostgreSQL + pgvector。

## 它會做什麼

以下是實際執行的結果（網頁 Demo 畫面，共 4 次模型呼叫，花費約 0.05 美元、34 秒）：

輸入：

> 【纖暢酵素飲】每天一瓶，7天甩肉3公斤！醫師推薦，清宿便、排毒素，徹底告別便秘。

輸出：

- 產業：食品；整體風險 0.70
- 違規字詞：「7天甩肉3公斤」（燃脂瘦身、立即速效）、「醫師推薦」（醫師專家）、「排毒素」（排毒解酒）、「徹底」（完全永久）、「告別便秘」（症狀緩解）
- 每個字詞的違規原因、引用法條（如食品安全衛生管理法第 28 條、認定準則附件一），以及相似裁罰案例
- 合規改寫：「【纖暢酵素飲】每天一瓶，幫助維持消化道機能，使排便順暢，調整體質。」
- 檢查紀錄：標籤檢查、忠實度檢查、改寫迴圈皆第 1 次通過

## 設計重點：判斷有依據、結果可驗證

LLM 只負責理解與生成，凡是需要精確答案的事都交給程式驗證：

- 觸發詞必須真的出現在原文，標籤必須在 31 個定義內
- 引用的法條與案例必須是這次從知識庫檢索到的
- 改寫稿不得再出現任何觸發詞，且須通過獨立的審查員代理

![系統架構](docs/images/architecture.png)

### 審查流程

流程順序事先定義好，每道關卡失敗時只退回出錯的那一步。

![審查流程](docs/images/review-graph.png)

### 改寫迴圈

寫手代理產生候選改寫，先經程式檢查，再交給開新對話的審查員代理；最多 3 輪。

![改寫迴圈](docs/images/rewrite-loop.png)

### 知識庫

![知識庫建置](docs/images/knowledge-base.png)

## 評估

### 偵測代理（標籤判斷）

測試集 100 筆：50 筆不納入資料庫的真實裁罰案例、20 筆自撰違規文案、30 筆自撰合規文案（建立方式見 `data/README.md`）。

| 指標 | 結果 |
|---|---|
| 標籤 F1（全部違規文案 70 筆） | 0.78（P 0.78、R 0.78） |
| 標籤 F1（真實裁罰案例 50 筆） | 0.76 |
| 標籤 F1（自撰違規文案 20 筆） | 0.84 |
| 合規文案誤報率 | 3.3%（30 筆中 1 筆） |
| 產業判斷正確率 | 100% |
| 標籤檢查一次通過率 | 99% |

依測試集的錯誤類型修改 prompt（補強標籤定義、要求逐句檢查）後，在另外抽出、不與測試集重疊的開發集（19 筆）比較：

| Prompt | P | R | F1 |
|---|---|---|---|
| v1（測試集所用版本） | 0.72 | 0.76 | 0.74 |
| v2（目前版本） | 0.73 | 0.88 | 0.80 |

### 完整流程

5 篇文案實際跑完整流程，全部一次通過標籤檢查與忠實度檢查，改寫皆在第 1 輪通過審查員；每篇花費約 0.05～0.12 美元、30～60 秒。

`python eval/run_eval.py` 會印出所有評估結果的摘要。

### 尚未完成

- 原本規劃的四組做法比較（單一 prompt、基本 RAG、加改寫迴圈、完整系統）因 API 額度有限未執行。
- v2 prompt 尚未在完整測試集上重跑。
- 標準答案由 Claude（claude-opus-5-5）標註與撰寫，未經人工複核。

## 技術

| 技術 | 用途 |
|---|---|
| RAG（Embedding + PostgreSQL/pgvector） | 從裁罰案例與法條中檢索依據 |
| Multi-Agent Collaboration | 寫手與審查員對抗式改寫 |
| Graph 工作流程 | 串接各步驟，設定檢查關卡與退回路線 |
| Rule-based Validation | 字詞定位、引用查驗、風險計算 |
| FastAPI | 後端 API |

## 專案結構

```
claimguard/
  pipeline.py     審查流程與各道關卡
  validation.py   程式驗證
  agents.py       偵測、分析、寫手、審查員四個代理
  prompts/        各代理的 prompt
  retrieval.py    案例庫與法條庫檢索
  risk.py         風險分數
  tags.py         31 個違規標籤
  api.py          FastAPI 後端
scripts/          資料蒐集、標註、建立向量索引與測試集、單篇審查
eval/             測試集評估與指標
tests/            單元測試
web/              前端
docs/             企劃書與架構圖
```

## 本機執行

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # 填入自己的 Gemini API key；可設定 BUDGET_USD 花費上限
docker compose up -d          # 啟動 PostgreSQL + pgvector（或用 Homebrew 安裝 postgresql 與 pgvector）
python scripts/build_index.py # 建立向量索引（需要 data/processed/ 的資料）
pytest                        # 執行測試
uvicorn claimguard.api:app    # 開啟 http://localhost:8000
```

部署到 GitHub Pages（前端）＋ Render（後端）＋ Supabase（資料庫）的步驟見 [docs/deploy.md](docs/deploy.md)。

也可以用指令審查：`python scripts/run_review.py "文案內容"`。

每次呼叫模型後，程式會依回傳的 token 數累計花費（`data/cache/spend.json`），達到 `BUDGET_USD`（預設 4 美元）就停止呼叫。

## 限制

- 本工具僅供參考，不構成法律意見。
- 法規與函釋會更新，法條庫標有版本日期。
- 風險分數代表該類宣稱在裁罰案例中的常見程度，不是被罰機率。宣稱預防、治療或治癒疾病的標籤（治療、痊癒、療法、預防、癌症、三高心血管）案例較少但最嚴重，風險至少以 0.5 計。
