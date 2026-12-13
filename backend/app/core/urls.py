"""使用者提供的網址（職缺連結、作品集連結）寫入前的共用檢查。

只收對外公開的 http(s) 網址：日後任何伺服器端功能去讀這些網址，都不會被拿來打內網、雲端 metadata 或本站自己（SSRF）。
擋掉：非 http(s) 的 scheme（javascript:、data:、file:…）、帶帳密的網址（https://good.com@evil.com/）、
localhost／內部網域、非公開 IP（私有、loopback、link-local、169.254.169.254、保留段），
以及各種 IP 寫法（十進位 2130706433、十六進位 0x7f000001、八進位 0177.0.0.1、簡寫 127.1、[::1]、::ffff:127.0.0.1）。

這裡不做 DNS 解析：寫入時解析擋不住 DNS rebinding。真的要在伺服器端抓網址時，抓的地方要自己在連線前驗 IP、
每次轉址重驗（目前唯一的抓取是作品集讀 GitHub，只連固定主機，見 app/modules/career/github.py）。
"""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from app.core.config import settings

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp")
_IPV4_LIKE = re.compile(r"^[0-9a-fx.]+$", re.I)    # 只有數字、十六進位、點：可能是某種 IPv4 寫法


class UnsafeUrl(ValueError):
    pass


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if _IPV4_LIKE.match(host):
        try:        # inet_aton 接受瀏覽器、curl 也接受的舊式寫法：2130706433、0x7f000001、0177.0.0.1、127.1
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            return None
    return None


def _own_host() -> str:
    return (urlsplit(settings.base_url).hostname or "").lower()


def public_url(value: str, *, assume_https: bool = False) -> str:
    """檢查並回傳整理過的網址；不安全時丟 UnsafeUrl（ValueError，pydantic 會轉成 400）。

    assume_https：沒寫 scheme 時自動補 https://（作品集常有人只貼 github.com/帳號）。
    """
    v = value.strip()
    if assume_https and not _SCHEME.match(v) and not v.startswith("//"):
        v = "https://" + v
    u = urlsplit(v)
    if u.scheme.lower() not in ("http", "https") or not u.netloc:
        raise UnsafeUrl("網址要以 http:// 或 https:// 開頭")
    if "@" in u.netloc:
        raise UnsafeUrl("網址不能包含帳號或密碼（@）")
    try:
        u.port      # 不合法的 port（非數字、超出範圍）會在這裡丟例外
    except ValueError:
        raise UnsafeUrl("網址的連接埠不正確") from None
    host = (u.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrl("網址缺少網域")
    # 單一名稱的主機（db、redis、minio、api 這類叢集內部服務名稱）也擋
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES) or ("." not in host and _ip(host) is None):
        raise UnsafeUrl("只能放公開網站的網址")
    ip = _ip(host)
    if ip is not None:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UnsafeUrl("只能放公開網站的網址")
    if host == _own_host():
        raise UnsafeUrl("不能放本站的網址")
    return v
