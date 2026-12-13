"""輸入欄位的共用型別：清單裡「每一項」的長度上限（只限制項目數時，單一項目仍可能塞進超長文字）。"""
from typing import Annotated

from pydantic import Field

Tag = Annotated[str, Field(max_length=60)]          # 職稱、產業、地點、分類這類短詞
Line = Annotated[str, Field(max_length=300)]        # 一行條列：工作內容、條件、追問
Link = Annotated[str, Field(max_length=500)]


def no_angle_brackets(v: str | None) -> str | None:
    """名稱這類短欄位不收 < >：前端一律用 textContent 顯示，這是多一層保險（日後若有匯出、Email 等地方用 HTML 呈現也不會變成 XSS）。"""
    if v is not None and ("<" in v or ">" in v):
        raise ValueError("不能包含 < 或 >")
    return v


def strip_angle_brackets(v: str) -> str:
    """外部來源的名稱（例如 Google 帳號名稱）不能拒絕，就把 < > 拿掉。"""
    return v.replace("<", "").replace(">", "")
