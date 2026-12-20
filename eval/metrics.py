"""評估指標。"""

from __future__ import annotations


def tag_prf(gold: list[set[str]], pred: list[set[str]]) -> dict[str, float]:
    """標籤偵測的 micro Precision / Recall / F1。gold 與 pred 每一筆是一段文案的標籤集合。"""
    if len(gold) != len(pred):
        raise ValueError("gold 與 pred 筆數不同")
    tp = sum(len(g & p) for g, p in zip(gold, pred))
    fp = sum(len(p - g) for g, p in zip(gold, pred))
    fn = sum(len(g - p) for g, p in zip(gold, pred))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3)}


def rate(flags: list[bool]) -> float:
    """通過率、正確率等比例。"""
    return round(sum(flags) / len(flags), 3) if flags else 0.0


def per_tag_prf(gold: list[set[str]], pred: list[set[str]]) -> dict[str, dict[str, float]]:
    """每個標籤各自的 Precision / Recall / F1 與 support（標準答案中出現的次數）。"""
    if len(gold) != len(pred):
        raise ValueError("gold 與 pred 筆數不同")
    out = {}
    for tag in sorted(set().union(*gold, *pred)):
        g = [{tag} & s for s in gold]
        p = [{tag} & s for s in pred]
        out[tag] = {**tag_prf(g, p), "support": sum(tag in s for s in gold)}
    return out


def trigger_recall(gold: list[dict[str, list[str]]], pred: list[dict[str, list[str]]]) -> float:
    """標準答案的觸發詞中，有多少被預測到（同標籤下，兩者互為子字串即算命中）。

    觸發詞的切法因人而異（「7天甩掉5公斤」與「甩掉5公斤」都合理），所以用子字串而非完全相等。
    """
    total = hit = 0
    for g, p in zip(gold, pred):
        for tag, words in g.items():
            for w in words:
                total += 1
                hit += any(w in q or q in w for q in p.get(tag, []))
    return round(hit / total, 3) if total else 0.0
