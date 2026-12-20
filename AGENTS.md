# AGENTS.md

給協助開發本專案的 AI Code Agent 閱讀。開始任何工作前請先讀完本檔與 README.md。

## 專案在做什麼

ClaimGuard 審查廣告文案中的違規功效宣稱，提供法條與裁罰案例依據，並產生合規改寫。架構與流程見 `docs/overview.md` 與 `docs/images/`。

## 核心原則（不可違反）

1. **LLM 只負責理解與生成，不負責精確判斷。** 字詞位置、標籤合法性、引用是否存在、風險計算，一律寫在 `claimguard/validation.py` 或 `risk.py`，用程式處理。
2. **所有引用都必須可追溯。** 法條與案例只能來自本次檢索結果，不得由模型生成。
3. **流程順序寫在 `pipeline.py`，不交給模型決定。** 新增關卡時，要明確定義通過條件與失敗時退回到哪一步。
4. **標籤只能使用 `claimguard/tags.py` 的 31 個。** 不得新增，除非使用者明確要求。
5. **不得提交任何金鑰或個資。** 金鑰只放 `.env`；`data/raw/` 不進 git。

## 程式慣例

- Python 3.11+，型別註記完整。
- 各步驟透過 `pipeline.py` 定義的 Protocol 介面相依，方便用假物件測試。
- Prompt 放在 `claimguard/prompts/*.md`，不要寫死在程式裡。
- 新增或修改驗證邏輯時，必須在 `tests/` 補上測試。

## 常用指令

```bash
pytest                                   # 所有測試必須通過
uvicorn claimguard.api:app --reload      # 啟動後端
python eval/run_eval.py                  # 印出評估摘要（評估本身：python eval/eval_detector.py）
```

## 完成的定義

- `pytest` 全部通過。
- 改到流程或驗證邏輯時，README 的說明與圖仍然正確。
- 不要說「應該可以」：實際執行過再回報。
