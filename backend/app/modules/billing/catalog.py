"""可以買的東西：方案（30 天／365 天）與加購點數包。

方案價格讀 plans.price_twd（管理後台改價格會直接套用）；年繳 = 月費 × 12 × 0.8（打 8 折，四捨五入到元）。
點數包的點數寫在這裡，價格讀 credit_packs.price_twd（管理後台可以改；這裡的 price_twd 是資料表沒有那一列時的預設）。
2026-11-30 方案：Plus（代碼 pro）NT$399／150 點、Pro（代碼 max）NT$799／350 點、加購 NT$199／80 點。
"""
from dataclasses import dataclass

ANNUAL_DISCOUNT = 0.8


@dataclass(frozen=True)
class Product:
    code: str
    kind: str                  # plan / credits
    plan_code: str | None = None
    days: int | None = None
    credits: float | None = None
    price_twd: int | None = None     # 點數包的預設價格（以 credit_packs 為準）；方案依 plans.price_twd 計算


PRODUCTS: dict[str, Product] = {p.code: p for p in [
    Product("plus_month", "plan", plan_code="pro", days=30),
    Product("plus_year", "plan", plan_code="pro", days=365),
    Product("pro_month", "plan", plan_code="max", days=30),
    Product("pro_year", "plan", plan_code="max", days=365),
    Product("credits_80", "credits", credits=80, price_twd=199),
]}


def plan_price(monthly_twd: int, days: int) -> int:
    return monthly_twd if days <= 31 else round(monthly_twd * 12 * ANNUAL_DISCOUNT)
