"""對外上線時，管理後台密碼太短或跟帳號相同，API 拒絕啟動。"""
from app.core.config import Settings

OK = dict(env="prod", base_url="https://ai.example.com", jwt_secret="x" * 40, cookie_secure=True, password_auth_enabled=False)


def _admin_problem(**kw) -> bool:
    return any("ADMIN_CONSOLE_PASSWORD" in p for p in Settings(**OK, **kw).security_problems())


def test_short_admin_password_blocks_start():
    assert _admin_problem(admin_console_username="boss", admin_console_password="short-pass-123")
    assert _admin_problem(admin_console_username="boss", admin_console_password="x" * 15)


def test_password_same_as_username_blocks_start():
    name = "administrator-account"
    assert _admin_problem(admin_console_username=name, admin_console_password=name)


def test_long_admin_password_is_fine():
    assert not _admin_problem(admin_console_username="boss", admin_console_password="Zq3v9PL0x7mW2kR5sT8n")


def test_console_off_is_fine():
    assert not _admin_problem(admin_console_password="")


def test_local_dev_is_not_checked():
    s = Settings(env="dev", base_url="http://localhost:8009", admin_console_username="a", admin_console_password="a")
    assert s.security_problems() == []
