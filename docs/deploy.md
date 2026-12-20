# 部署：GitHub Pages ＋ Render ＋ Supabase

- **前端**（`web/`）放 GitHub Pages
- **後端 API**放 Render（免費方案）
- **資料庫**放 Supabase（免費 PostgreSQL，支援 pgvector）

金鑰與資料庫密碼只填在 Render 與本機的 `.env.deploy`，不會進 git。

## 1. 建立雲端資料庫（Supabase）

1. 到 supabase.com 註冊，New project：
   - Region 選 **Southeast Asia (Singapore)** 或 Northeast Asia (Tokyo)
   - Database Password 建議只用英文字母和數字（含 `@`、`#` 等符號時，連線字串要另外編碼），並自己記下來
2. 開啟 pgvector：左側 **Database → Extensions**，搜尋 `vector`，打開開關。
3. 取得連線字串：專案頁面上方按 **Connect**，選 **Session pooler**（port 5432），複製連線字串，把 `[YOUR-PASSWORD]` 換成你的密碼。
   - 不要用 Direct connection：它只支援 IPv6，Render 連不上。
   - 不要用 Transaction pooler（port 6543）：程式使用 prepared statements，在這個模式下會出錯。
4. 在專案根目錄建立 `.env.deploy`，內容一行：

   ```
   CLOUD_DATABASE_URL=貼上連線字串
   ```

5. 在本機把資料寫進去（不會呼叫模型，也不會印出連線字串）：

   ```bash
   python scripts/deploy_db.py
   ```

   看到「完成：雲端案例 424 筆」就成功了。累計花費會從本機目前的數字接續。
   也可以到 Supabase 的 **Table Editor** 看到 `cases`、`laws`、`llm_spend` 三張表。

免費專案連續 7 天沒有使用會自動暫停，Demo 前到 Supabase 頁面確認專案是啟用狀態（暫停時按 Restore 即可）。

## 2. 推上 GitHub

建立 repo 並推上去。推之前用 `git status` 確認沒有 `.env`、`.env.deploy`、`gcp_credentials.json`（`.gitignore` 已排除）。

## 3. 部署後端（Render）

1. 到 render.com 用 GitHub 登入，New → **Blueprint**，選這個 repo（會讀取 `render.yaml`）。
2. 填入三個秘密變數：
   - `LLM_API_KEY`：Gemini 金鑰
   - `DATABASE_URL`：Supabase 的 Session pooler 連線字串（與 `.env.deploy` 相同）
   - `ALLOWED_ORIGINS`：GitHub Pages 網址，例如 `https://你的帳號.github.io`（不含路徑、結尾不加 `/`）
3. 部署完成後，打開 `https://claimguard-api-xxxx.onrender.com/health`，看到 `{"status":"ok"}` 即可。

免費方案閒置 15 分鐘會休眠，第一次連線要等約 1 分鐘。Demo 前先打開一次網頁喚醒它。

## 4. 部署前端（GitHub Pages）

1. repo 的 Settings → Pages → Source 選 **GitHub Actions**。
2. Settings → Secrets and variables → Actions → **Variables** 新增 `API_URL`，值是 Render 的網址（例如 `https://claimguard-api-xxxx.onrender.com`）。
3. Actions 頁面手動執行一次「Deploy web to GitHub Pages」（之後改 `web/` 會自動部署）。
4. 網址是 `https://你的帳號.github.io/repo名稱/`。

## 使用限制（防止額度被用完）

在 Render 的環境變數調整：

| 變數 | 預設 | 說明 |
|---|---|---|
| `BUDGET_USD` | 4.0 | 累計估算花費達到就停止呼叫模型 |
| `LIMIT_PER_IP` | 3 | 每個 IP 每天可檢查幾次 |
| `LIMIT_PER_DAY` | 15 | 全站每天可檢查幾次 |

次數限制存在記憶體，主機重啟會歸零；花費上限存在資料庫，重啟不會歸零。

## 換成免費金鑰

可以。到 AI Studio 用**沒有綁定付款方式的 Google Cloud 專案**建立新金鑰，然後在 Render 修改：

- `LLM_API_KEY`：換成新金鑰
- `BUDGET_USD`：改成 `999`（免費金鑰不會產生費用，避免被花費上限擋下）
- `LIMIT_PER_DAY`：改成 `3`（免費方案每天約 20 次請求，一次檢查要 4～13 次）

注意：

- 改之前務必確認新金鑰的專案沒有綁付款，否則把上限調高就可能產生費用。
- 免費額度用完時，網頁會顯示「今日使用量已達上限」，台灣時間約下午 4 點重置。
- 免費方案送出的內容，Google 可能用於改善產品。
