"""服務條款（/terms）、隱私權政策（/privacy）與退款政策（/refund）：公開頁面，經營者名稱與客服 Email 從設定帶入並做 HTML 跳脫。"""
import pytest

from app.core.config import settings


@pytest.mark.parametrize("path", ["/terms", "/privacy", "/refund"])
def test_placeholders_when_not_set(client, monkeypatch, path):
    monkeypatch.setattr(settings, "legal_operator_name", "")
    monkeypatch.setattr(settings, "support_email", "")
    r = client.get(path)
    assert r.status_code == 200
    assert "[待填：經營者名稱]" in r.text and "[待填：客服 Email]" in r.text
    assert "{{" not in r.text


@pytest.mark.parametrize("path", ["/terms", "/privacy", "/refund"])
def test_filled_and_escaped(client, monkeypatch, path):
    monkeypatch.setattr(settings, "legal_operator_name", "王小明 <b>")
    monkeypatch.setattr(settings, "support_email", "help@example.com")
    r = client.get(path)
    assert "王小明 &lt;b&gt;" in r.text and "<b>" not in r.text
    assert '<a href="mailto:help@example.com">help@example.com</a>' in r.text
    assert "[待填" not in r.text
