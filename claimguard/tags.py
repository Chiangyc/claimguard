"""31 個違規宣稱標籤的定義。

偵測、案例標註、驗證都只能使用這份清單，任何不在清單內的標籤都會被程式驗證擋下。
"""

TAG_CATEGORIES: dict[str, list[str]] = {
    "提及醫療與治療行為": [
        "治療", "症狀緩解", "預防", "痊癒", "消腫", "矯正復健", "療法", "傷口護理",
    ],
    "宣稱生理機能改變": [
        "再生抗老", "增生", "活化機能", "燃脂瘦身", "排毒解酒", "拉提緊緻",
        "生髮育髮", "豐胸", "長高發育", "生殖機能", "睡眠情緒", "免疫體質",
    ],
    "語氣過度誇大與絕對": [
        "唯一第一", "完全永久", "奇蹟神效", "保證承諾", "立即速效",
    ],
    "提及權威與高風險疾病": [
        "臨床實驗", "醫師專家", "見證推薦", "癌症", "三高心血管", "發炎",
    ],
}

ALL_TAGS: frozenset[str] = frozenset(t for tags in TAG_CATEGORIES.values() for t in tags)

INDUSTRIES: tuple[str, ...] = ("食品", "化粧品", "藥品", "醫療器材")  # 與法規用字及資料庫一致


def tags_prompt_block() -> str:
    """把標籤清單轉成可放進 prompt 的文字。"""
    return "\n".join(f"- 【{cat}】{'、'.join(tags)}" for cat, tags in TAG_CATEGORIES.items())
