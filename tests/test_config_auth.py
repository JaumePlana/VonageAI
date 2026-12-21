import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vccflow.auth import AuthError, TokenProvider
from vccflow.config import ConfigError, load_account

ACCOUNTS = """
[accounts.acme-test]
region = "emea"
portal_account = "Acme"
client_id_env = "T_ID"
client_secret_env = "T_SECRET"
"""


@pytest.fixture
def accounts_file(tmp_path: Path) -> Path:
    p = tmp_path / "accounts.toml"
    p.write_text(ACCOUNTS)
    return p


def test_load_account_reads_secrets_from_env(accounts_file):
    acc = load_account("acme-test", accounts_file, env={"T_ID": "id", "T_SECRET": "s"})
    assert acc.client_id == "id"
    assert acc.token_url == "https://emea.cc.vonage.com/Auth/connect/token"
    assert acc.ipm_base_url == "https://emea.api.cc.vonage.com/ipm"


def test_missing_env_var_is_reported(accounts_file):
    with pytest.raises(ConfigError, match="T_SECRET"):
        load_account("acme-test", accounts_file, env={"T_ID": "id"})


def test_unknown_account(accounts_file):
    with pytest.raises(ConfigError, match="Unknown account"):
        load_account("nope", accounts_file, env={})


def _provider(accounts_file, status=200, body=None):
    acc = load_account("acme-test", accounts_file, env={"T_ID": "id", "T_SECRET": "s"})
    session = MagicMock()
    session.post.return_value.status_code = status
    session.post.return_value.json.return_value = body or {"access_token": "tok", "expires_in": 900}
    session.post.return_value.text = "denied"
    now = [0.0]
    return TokenProvider(acc, session=session, clock=lambda: now[0]), session, now


def test_token_is_cached_until_near_expiry(accounts_file):
    provider, session, now = _provider(accounts_file)
    assert provider.token("interaction-plans:read") == "tok"
    now[0] = 800
    provider.token("interaction-plans:read")
    assert session.post.call_count == 1
    now[0] = 850
    provider.token("interaction-plans:read")
    assert session.post.call_count == 2


def test_token_request_failure(accounts_file):
    provider, _, _ = _provider(accounts_file, status=401)
    with pytest.raises(AuthError, match="401"):
        provider.token("interaction-plans:read")


def test_add_account_keeps_the_files_and_can_be_loaded(tmp_path, monkeypatch):
    from vccflow.config import add_account
    config, env = tmp_path / "accounts.toml", tmp_path / ".env"
    before = '# mine\r\n[accounts.acme]\r\nregion = "emea"  # kept\r\nportal_account = "Acme"'
    config.write_bytes(before.encode())
    env.write_text("# mine\nACME_CLIENT_ID=abc\n", encoding="utf-8")
    monkeypatch.setattr(os, "environ", dict(os.environ))
    secret = "a'b\"c#d $e\\f=="
    add_account(config, env, "New.Co 2", "apac", 'Näme "x"', "id-1", secret, True)
    text = config.read_bytes().decode()
    assert text.startswith(before) and "\n" not in text.replace("\r\n", "")
    assert env.read_text(encoding="utf-8").startswith("# mine\nACME_CLIENT_ID=abc\n")
    got = load_account("New.Co 2", config)
    assert (got.region, got.portal_account, got.client_id, got.client_secret, got.allow_portal_writes) == (
        "apac", 'Näme "x"', "id-1", secret, True)
    assert secret not in text
    add_account(config, env, "plain", "emea", "Plain")
    assert not load_account("plain", config).has_api_credentials and not load_account("plain", config).allow_portal_writes


@pytest.mark.parametrize("values, message", [
    ({"alias": "ACME"}, "already"), ({"alias": "../x"}, "alias"), ({"alias": ""}, "alias"), ({"region": ""}, "region"),
    ({"portal_account": " "}, "missing"), ({"client_id": "a"}, "together"), ({"portal_account": "a\nb"}, "control"),
    ({"alias": "ac.me", "client_id": "a", "client_secret": "b"}, "in use"),
])
def test_add_account_refuses_and_writes_nothing(tmp_path, values, message):
    from vccflow.config import add_account
    config, env = tmp_path / "accounts.toml", tmp_path / ".env"
    config.write_text('[accounts.acme]\nregion = "emea"\n', encoding="utf-8")
    env.write_text("AC_ME_CLIENT_ID=1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        add_account(config, env, **{"alias": "new", "region": "emea", "portal_account": "New", **values})
    assert "new" not in config.read_text(encoding="utf-8") and env.read_text(encoding="utf-8") == "AC_ME_CLIENT_ID=1\n"
