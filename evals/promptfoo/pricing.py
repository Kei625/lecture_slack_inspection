"""評価の費用の計算。単価の表と、呼び出しの記録（トークン数）から費用を出す関数。

harness.py（判定のとき）と summarize.py（保存した結果を集計するとき）の両方から使う。
"""
from __future__ import annotations

# USD / 100 万トークン。キーは（API の種類, モデル ID）
# - OpenAI: docs/research/20261013_detection_model_migration.md の 6.2
# - Amazon Nova: AWS Price List（AmazonBedrock・ap-northeast-1・オンデマンド。公開日 2026-12-22）。
#   apac. の推論プロファイルは、呼び出し元のリージョン（東京）の単価で計算する。別のリージョンから呼ぶときは見直す
#   https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/ap-northeast-1/index.json
PRICES = {
    ("decisions", "gpt-6-luna"): {"in": 0.10, "cached": 0.10, "out": 0.0},
    ("chat", "gpt-6-luna"): {"in": 0.10, "cached": 0.01, "out": 0.50},
    ("chat", "gpt-4o-mini"): {"in": 0.15, "cached": 0.075, "out": 0.60},
    ("chat", "apac.amazon.nova-lite-v1:0"): {"in": 0.072, "cached": 0.018, "out": 0.288},
    ("chat", "apac.amazon.nova-micro-v1:0"): {"in": 0.042, "cached": 0.0105, "out": 0.168},
}


def missing_prices(calls: list[dict]) -> set[tuple]:
    """単価の表に無い（API の種類, モデル ID）"""
    return {(c.get("api"), c.get("model")) for c in calls} - PRICES.keys()


def cost_of(calls: list[dict]) -> float | None:
    """呼び出しの費用の合計（USD）。単価の無いモデルがあれば、0 ドルと区別するため None を返す"""
    if missing_prices(calls):
        return None
    total = 0.0
    for c in calls:
        p = PRICES[(c.get("api"), c.get("model"))]
        cached = c.get("cached", 0) or 0
        total += ((c.get("in", 0) - cached) * p["in"] + cached * p["cached"] + c.get("out", 0) * p["out"]) / 1e6
    return total
