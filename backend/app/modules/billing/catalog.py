"""可以買的東西：點數包（購買制，2026-12-14 起沒有月繳／年繳方案）。

點數包的點數寫在這裡，價格讀 credit_packs.price_twd（管理後台可以改；這裡的 price_twd 是資料表沒有那一列時的預設）。
每一筆買到的點數從付款成功起一年後過期（membership.quota.VALID_DAYS）。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    code: str
    credits: float
    price_twd: int           # 預設價格（以 credit_packs 為準）


PRODUCTS: dict[str, Product] = {p.code: p for p in [
    Product("credits_80", 80, 199),
    Product("credits_200", 200, 449),
    Product("credits_500", 500, 999),
]}
