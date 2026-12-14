"""可以買的東西：點數包（購買制，2026-12-15 定案；沒有月繳／年繳方案）。

點數包的點數寫在這裡，價格讀 credit_packs.price_twd（管理後台可以改；這裡的 price_twd 是資料表沒有那一列時的預設）。
建立訂單時把價格、基本點數、加贈點數記在 payment_orders，之後改價不影響已經建立的訂單。
基本點數（購買）永久有效；加贈點數（bonus）跟其他贈送的點數一樣，入帳一年後過期。
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    code: str
    name: str
    credits: int             # 基本點數
    bonus: int               # 加贈點數
    price_twd: int           # 預設價格（以 credit_packs 為準）

    @property
    def total(self) -> int:
        return self.credits + self.bonus


PRODUCTS: dict[str, Product] = {p.code: p for p in [
    Product("topup_starter", "輕量儲值", 25, 0, 59),
    Product("topup_practice", "求職練習", 60, 5, 149),
    Product("topup_intensive", "密集準備", 120, 20, 299),
]}
