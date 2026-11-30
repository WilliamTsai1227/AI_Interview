"""藍新金流（NewebPay）幕前支付 MPG：加密訂單、驗章與解密回傳。

規格（NDNF-1.2.6 手冊，參考開源實作 newebpay-kit 與官方範例向量，見 tests/test_billing.py）：
- TradeInfo：交易參數組成 query string，AES-256-CBC（key = HashKey、iv = HashIV）加密後轉小寫十六進位。
  我們加密用標準 PKCS7（16 bytes）；藍新回傳的內容用 32 bytes 補齊（pad 值 1～32），解密時兩種都接受。
- TradeSha：SHA256("HashKey={key}&{TradeInfo}&HashIV={iv}") 轉大寫。
- 付款頁：測試 https://ccore.newebpay.com/MPG/mpg_gateway、正式 https://core.newebpay.com/MPG/mpg_gateway
"""
import hashlib
import hmac
import json
from urllib.parse import parse_qsl, urlencode

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.core.config import settings


class SignatureError(Exception):
    """TradeSha 不符或內容無法解密：不是藍新送來的，或金鑰設定錯了。"""


def gateway_url() -> str:
    host = "core.newebpay.com" if settings.newebpay_env == "production" else "ccore.newebpay.com"
    return f"https://{host}/MPG/mpg_gateway"


def _cipher(key: str, iv: str) -> Cipher:
    return Cipher(algorithms.AES(key.encode()), modes.CBC(iv.encode()))


def encrypt(plain: str, key: str | None = None, iv: str | None = None) -> str:
    key, iv = key or settings.newebpay_hash_key, iv or settings.newebpay_hash_iv
    p = padding.PKCS7(128).padder()
    data = p.update(plain.encode()) + p.finalize()
    e = _cipher(key, iv).encryptor()
    return (e.update(data) + e.finalize()).hex()


def decrypt(hex_text: str, key: str | None = None, iv: str | None = None) -> str:
    key, iv = key or settings.newebpay_hash_key, iv or settings.newebpay_hash_iv
    try:
        raw = bytes.fromhex(hex_text.strip())
        d = _cipher(key, iv).decryptor()
        data = d.update(raw) + d.finalize()
    except ValueError as e:
        raise SignatureError("TradeInfo 無法解密") from e
    n = data[-1] if data else 0
    if not 1 <= n <= 32 or n > len(data) or data[-n:] != bytes([n]) * n:
        raise SignatureError("TradeInfo 補位不正確")
    try:
        return data[:-n].decode()
    except UnicodeDecodeError as e:
        raise SignatureError("TradeInfo 不是文字") from e


def trade_sha(trade_info: str, key: str | None = None, iv: str | None = None) -> str:
    key, iv = key or settings.newebpay_hash_key, iv or settings.newebpay_hash_iv
    return hashlib.sha256(f"HashKey={key}&{trade_info}&HashIV={iv}".encode()).hexdigest().upper()


def build_form(params: dict) -> dict:
    """回傳前端要 POST 到藍新付款頁的欄位。params 會依序組成 query string（值會做 URL 編碼）。"""
    info = encrypt(urlencode(params))
    return {"MerchantID": settings.newebpay_merchant_id, "TradeInfo": info, "TradeSha": trade_sha(info),
            "Version": settings.newebpay_mpg_version}


def parse_callback(form: dict) -> dict:
    """驗證並解開藍新的 Notify／Return POST。回傳 {status, message, result}；驗章失敗丟 SignatureError。"""
    info, sha = form.get("TradeInfo") or "", (form.get("TradeSha") or "").upper()
    if not info or len(sha) != 64 or not hmac.compare_digest(trade_sha(info), sha):
        raise SignatureError("TradeSha 不符")
    if form.get("MerchantID") and form["MerchantID"] != settings.newebpay_merchant_id:
        raise SignatureError("MerchantID 不符")
    plain = decrypt(info)
    try:
        body = json.loads(plain)
    except ValueError:                  # RespondType=String 的格式：key=value&…
        body = dict(parse_qsl(plain))
    result = body.get("Result") or {}
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = dict(parse_qsl(result))
    if not isinstance(result, dict):
        raise SignatureError("Result 格式不對")
    if result.get("MerchantID") and result["MerchantID"] != settings.newebpay_merchant_id:
        raise SignatureError("Result 的 MerchantID 不符")
    return {"status": str(body.get("Status") or form.get("Status") or ""), "message": str(body.get("Message") or ""),
            "result": result}
