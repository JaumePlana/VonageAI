"""Load per-account settings from accounts.toml and credentials from the environment."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, set_key

REGIONS = ("emea", "nam", "apac")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Account:
    name: str
    region: str
    # API credentials are optional: portal-only accounts work without them.
    client_id: str | None = None
    client_secret: str | None = None
    # Portal writes (create/save/delete applets) must be enabled per account.
    allow_portal_writes: bool = False
    # Name of the VCC account the portal login must be signed in to. Mandatory in
    # accounts.toml; empty only while `vccflow login` finds out the name.
    portal_account: str | None = None

    @property
    def token_url(self) -> str:
        return f"https://{self.region}.cc.vonage.com/Auth/connect/token"

    @property
    def ipm_base_url(self) -> str:
        return f"https://{self.region}.api.cc.vonage.com/ipm"

    @property
    def media_channels_url(self) -> str:
        """Media Channels API (destinations per channel)."""
        return f"https://{self.region}.api.cc.vonage.com/media-channels"

    @property
    def manager_api_url(self) -> str:
        """API behind VCC Admin's Interaction Manager (plans, mappings, destinations)."""
        return f"https://{self.region}.api.newvoicemedia.com"

    @property
    def portal_url(self) -> str:
        return f"https://{self.region}.newvoicemedia.com/CallCentre"

    @property
    def has_api_credentials(self) -> bool:
        return bool(self.client_id and self.client_secret)


class MissingPortalAccount(ConfigError):
    """The account has no portal_account in accounts.toml."""

    def __init__(self, account: Account):
        super().__init__(
            f"Account '{account.name}' has no portal_account in accounts.toml, so vccflow cannot be sure which "
            f"VCC account it works on. Run: vccflow login -a {account.name} to find out the account's name."
        )
        self.account = account


def load_accounts_file(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(
            f"{path} not found. Copy accounts.example.toml to accounts.toml and edit it."
        )
    with path.open("rb") as f:
        return tomllib.load(f).get("accounts", {})


def list_account_names(path: Path) -> list[str]:
    return sorted(load_accounts_file(path))


def load_account(name: str, path: Path, env: dict[str, str] | None = None,
                 require_portal_account: bool = True) -> Account:
    env = os.environ if env is None else env
    accounts = load_accounts_file(path)
    if name not in accounts:
        known = ", ".join(sorted(accounts)) or "(none)"
        raise ConfigError(f"Unknown account '{name}'. Known accounts: {known}")

    entry = accounts[name]
    region = entry.get("region", "").lower()
    if region not in REGIONS:
        raise ConfigError(f"Account '{name}': region must be one of {', '.join(REGIONS)}")

    def secret(key: str) -> str | None:
        var = entry.get(key)
        if not var:
            return None
        value = env.get(var)
        if not value:
            raise ConfigError(f"Account '{name}': environment variable {var} is not set")
        return value

    account = Account(
        name=name,
        region=region,
        client_id=secret("client_id_env"),
        client_secret=secret("client_secret_env"),
        allow_portal_writes=bool(entry.get("allow_portal_writes", False)),
        portal_account=entry.get("portal_account"),
    )
    if require_portal_account and not account.portal_account:
        raise MissingPortalAccount(account)
    return account


# An alias names files and folders too (.sessions/<alias>.json, exports/<alias>).
ALIAS = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 _.-]*[A-Za-z0-9_-])?")


def _env_name(alias: str, what: str) -> str:
    """"acme-test", "CLIENT_ID" -> ACME_TEST_CLIENT_ID."""
    name = re.sub(r"[^A-Z0-9]+", "_", alias.upper()).strip("_")
    return f"{'_' if name[0].isdigit() else ''}{name}_{what}"


def add_account(path: Path, env_file: Path, alias: str, region: str, portal_account: str, client_id: str = "",
                client_secret: str = "", allow_portal_writes: bool = False) -> None:
    """Add an account at the end of accounts.toml, and its API credentials to .env (and to this process).

    What the files hold already stays as it is. ConfigError, and nothing written, if something is not right."""
    alias, portal_account, client_id, client_secret = (
        x.strip() for x in (alias, portal_account, client_id, client_secret))
    if region not in REGIONS:
        raise ConfigError(f"Choose a region: {', '.join(REGIONS)}")
    if not portal_account:
        raise ConfigError("The account's name in VCC is missing")
    if any(ord(c) < 32 for c in portal_account + client_id + client_secret):
        raise ConfigError("A value contains a line break or another control character")
    if not ALIAS.fullmatch(alias):
        raise ConfigError("The alias is missing, or has other characters than letters without accents, digits, spaces, "
                          "'-', '_' and '.'")
    if bool(client_id) != bool(client_secret):
        raise ConfigError("The client ID and the secret go together: enter both or neither")
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    known = tomllib.loads(text).get("accounts", {})
    if alias.lower() in (k.lower() for k in known):  # Windows file names ignore letter case
        raise ConfigError(f"There is already an account with the alias '{alias}'")

    lines = [f"[accounts.{alias if re.fullmatch(r'[A-Za-z0-9_-]+', alias) else json.dumps(alias)}]",
             f'region = "{region}"', f"portal_account = {json.dumps(portal_account, ensure_ascii=False)}"]
    secrets = {}
    if client_id:
        secrets = {_env_name(alias, "CLIENT_ID"): client_id, _env_name(alias, "CLIENT_SECRET"): client_secret}
        taken = {k.upper() for k in (*(dotenv_values(env_file) if env_file.exists() else ()), *os.environ)}
        if clash := [k for k in secrets if k in taken]:
            raise ConfigError(f"{clash[0]} is already in use, in .env or on this computer: choose another alias")
        lines += [f'{key}_env = "{name}"' for key, name in zip(("client_id", "client_secret"), secrets)]
    if allow_portal_writes:
        lines.append("allow_portal_writes = true")
    end = "\r\n" if "\r\n" in text else "\n"
    gap = "" if not text else end if text.endswith("\n") else end * 2
    new = text + gap + end.join(lines) + end
    added = tomllib.loads(new)["accounts"]
    if set(added) != {*known, alias}:
        raise ConfigError(f"The account could not be added to {path}")

    for name, value in secrets.items():
        set_key(env_file, name, value, encoding="utf-8")
    if secrets and {k: v for k, v in dotenv_values(env_file).items() if k in secrets} != secrets:
        raise ConfigError(f"The client ID or the secret could not be saved in {env_file} as entered: "
                          "enter it there by hand")
    temporary = path.with_name(path.name + ".new")
    temporary.write_bytes(new.encode("utf-8"))
    os.replace(temporary, path)
    os.environ.update(secrets)
