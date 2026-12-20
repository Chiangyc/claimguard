"""印出目前所有評估結果的摘要（不呼叫模型）。

評估本身由 eval/eval_detector.py 執行：
  python eval/eval_detector.py              # 測試集（100 筆）
  python eval/eval_detector.py --dev        # 開發集（調整 prompt 用）

原本規劃比較 A～D 四種做法（單一 prompt、基本 RAG、加改寫迴圈、完整系統），
因 API 額度有限未執行，列為後續工作。
"""

from __future__ import annotations

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


def main() -> None:
    files = sorted(RESULTS.glob("detector-*-summary.json"))
    if not files:
        print("還沒有評估結果，請先執行 python eval/eval_detector.py")
        return
    print(f"{'結果檔':<45}{'筆數':>6}{'P':>7}{'R':>7}{'F1':>7}{'合規誤報':>8}{'產業':>7}")
    for f in files:
        s = json.loads(f.read_text(encoding="utf-8"))
        t = s["tags_all"]
        print(f"{f.stem.removesuffix('-summary'):<45}{s['completed']:>6}{t['precision']:>7.2f}{t['recall']:>7.2f}"
              f"{t['f1']:>7.2f}{s['compliant_false_positive_rate']:>8.2f}{s['industry_accuracy']:>7.2f}")
    reviews = sorted((RESULTS / "reviews").glob("*.json"))
    if reviews:
        costs = [json.loads(p.read_text(encoding="utf-8"))["cost_usd"] for p in reviews]
        print(f"\n完整審查 {len(reviews)} 篇，平均花費 {sum(costs) / len(costs):.3f} 美元")


if __name__ == "__main__":
    main()
