"""What the UI reads from an account: the lists of the tree's first level, plans, applets. Read-only, no Qt."""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from vccflow import export, schedules
from vccflow.audio_library import AudioLibraryClient
from vccflow.auth import AuthError, TokenProvider
from vccflow.callback_numbers import CallbackNumbersClient
from vccflow.config import Account
from vccflow.manager import ManagerClient, ManagerError
from vccflow.portal import PortalClient, check_portal_account
from vccflow.portal_token import PortalTokenProvider
from vccflow.schedules import SchedulesClient
from vccflow.skills import GroupsClient, SkillsClient
from vccflow.ui import settings, texts

EXPORTS = Path("exports")
CACHE = "ui-cache"


class ReadError(Exception):
    """A list the account cannot give, in words for the user."""


@dataclass
class Item:
    """One thing of an account. data is compared; info is only shown (IDs, dates, numbers that differ by design)."""

    name: str
    id: str = ""
    hint: str = ""  # shown after the name, in the tree
    data: dict[str, Any] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)
    raw: Any = None
    label: str = ""  # shown in the tree instead of the name: a file without its folders


@dataclass
class PlanData:
    """What has been read of a plan: its applets, and per applet {"readAt", "entry"} once its settings are read."""

    listing: list[dict] | None = None
    entries: dict[str, dict] = field(default_factory=dict)

    @property
    def read_at(self) -> str | None:
        """When the oldest of the settings was read."""
        return min((e["readAt"] for e in self.entries.values()), default=None)


Key = Callable[[Item], Any]


@dataclass(frozen=True)
class Container:
    key: str
    # Pairing passes, in order: items of both accounts with the same (not None) key are the same thing.
    passes: tuple[Key, ...]


def _name(i: Item) -> Any:
    return i.name or None


def _any_case(i: Item) -> Any:
    return i.name.lower() or None


PLANS, AUDIO = "plans", "audio"
CONTAINERS = (
    # A name can be used in two channels, and for two numbers: the same number pairs first.
    Container("destinations", (lambda i: (i.raw["channel"], i.name, i.raw["address"]),
                               lambda i: (i.raw["channel"], i.name) if i.name else None,
                               lambda i: (i.raw["channel"], i.name.lower()) if i.name else None)),
    Container("mappings", (lambda i: (i.name, json.dumps(i.data, sort_keys=True, default=str)), _name, _any_case)),
    Container(PLANS, (_name, _any_case)),
    Container("skills", (_name, _any_case)),  # VCC: skill names are not case-sensitive
    # As importer.match_groups (user, 2026-12-21): ID and name, then name, then ID. Accounts give the same ID to
    # unrelated groups.
    Container("groups", (lambda i: (i.raw["groupDisplayId"], i.name), _name,
                         lambda i: i.raw["groupDisplayId"] or None, _any_case)),
    Container("data-sources", (_name, _any_case)),
    # A number has an entry per language, which may share the name.
    Container("callback-numbers", (lambda i: (i.name, i.raw.get("clid"), i.raw.get("language")),
                                   lambda i: (i.name, i.raw.get("language")) if i.name else None, _name, _any_case)),
    Container("schedules", (_name,)),  # VCC: schedule names are case-sensitive
    Container(AUDIO, (_name, _any_case)),
    Container("custom-configurations", (_name, _any_case)),
)


def _properties(pairs: list[dict] | None) -> dict[str, str]:
    return {f"{texts.F_PROPERTY} {p.get('key')}": p.get("value") for p in pairs or []}


def _schedule(raw: dict) -> dict[str, Any]:
    """A schedule as the schedules module compares it, a row per weekday and special day."""
    s = schedules.comparable(raw)

    def slots(ref: str | None) -> str:
        periods = ((s.get("dayDefinitions") or {}).get(ref) or {}).get("periods", []) if ref else None
        return schedules.show_slots(None if periods is None else [(p["start"], p["end"], p["target"]) for p in periods])

    out = {texts.F_TIMEZONE: s.get("timezone"), texts.F_DEFAULT_STATUS: s.get("defaultTarget"),
           texts.F_STATUSES: ", ".join(sorted(s.get("targets") or [])), texts.F_24_HOURS: s.get("is24HourFormat")}
    out.update({d.capitalize(): slots((s.get("dayOfWeek") or {}).get(d)) for d in settings.WEEK})
    for c in s.get("customDays") or []:
        off = "" if c.get("enabled", True) else f" ({texts.F_DISABLED})"
        out[f"{texts.F_SPECIAL_DAY} {c['name']}"] = f"{c['date']}{off}: {slots(c.get('dayDefinition'))}"
    return out


class Connection:
    """One account, read by one thread at a time (see worker.py)."""

    def __init__(self, account: Account):
        self.account = account
        self.portal = PortalClient(account)
        check_portal_account(account, self.portal.signed_in_account())
        self.key = settings.hash_key()
        self._plan_names: dict[str, str] | None = None

    # --- lists ---

    def _manager(self, call: Callable[[ManagerClient], Any]) -> Any:
        """call(client) with the API credentials, or with the portal login where they lack the scope."""
        if self.account.has_api_credentials:
            try:
                return call(ManagerClient(TokenProvider(self.account)))
            except (AuthError, ManagerError) as e:
                if "invalid_scope" not in str(e) and getattr(e, "status", None) != 403:
                    raise
        return call(ManagerClient(PortalTokenProvider(self.account)))

    def _api(self, client: Callable) -> list[dict]:
        return client(self.account, log=lambda _: None).list()

    def load(self, key: str) -> list[Item]:
        """The items of one of CONTAINERS, sorted by name, without secrets."""
        items = getattr(self, "_load_" + key.replace("-", "_"))()
        for i in items:
            i.data = settings.scrub(i.data, self.key)
            i.info = settings.scrub(i.info, self.key)
        return sorted(items, key=lambda i: (i.name.lower(), i.name, i.hint))

    def _load_plans(self) -> list[Item]:
        plans = self._manager(lambda c: c.list_plans(include_archived=True))
        self._plan_names = {p["id"]: p["name"] for p in plans}
        return [Item(p["name"], p["id"], raw=p, data={
            texts.F_REPORTING_GROUP: p.get("reportingGroup"),
            texts.F_INITIAL_APPLET: p.get("initialApplet"),
            texts.F_DESCRIPTION: p.get("description"),
            texts.F_CLID: p.get("outboundClidBehaviour"),
            texts.F_ALLOW_TRANSFER: p.get("allowTransfer"),
            texts.F_ALLOW_SCV_TRANSFER: p.get("allowScvTransfer"),
            texts.F_DTMF_TRANSFER: p.get("enableDtmfTransfer"),
            texts.F_NON_VOICE: p.get("enableExternalNonVoiceProcessing"),
            texts.F_RESTRICTION: p.get("appletRestrictionLevel"),
            **_properties(p.get("interactionProperties")),
        }, info={texts.F_CLID_NUMBER: p.get("outboundClid"),  # often another number per account, by design
                 texts.F_ID: p["id"], texts.F_UPDATED: p.get("lastUpdated"), texts.F_UPDATED_BY: p.get("lastUpdatedBy")})
            for p in plans if not p.get("archived")]

    def _load_mappings(self) -> list[Item]:
        if self._plan_names is None:
            self._load_plans()
        out = []
        for m in self._manager(lambda c: c.list_mappings()):
            rules = m.get("rules") or {}
            to = [a.get("address") or "" for a in (rules.get("toAddress") or {}).get("channelAddresses") or []]
            plan = m.get("interactionPlan")
            plan_name = self._plan_names.get(plan, plan)
            implicit = "Implicit" in (m.get("tags") or [])
            out.append(Item(m.get("name") or "", m["id"], raw=m,
                            hint=f"→ {plan_name}" + (f" ({texts.F_IMPLICIT})" if implicit else ""), data={
                texts.F_PLAN: plan_name, texts.F_TO: ", ".join(sorted(to)),
                texts.F_FROM: ", ".join(sorted(map(str, (rules.get("fromAddress") or {}).get("values") or []))),
                texts.F_OTHER_RULES: {k: v for k, v in rules.items() if k not in ("toAddress", "fromAddress")},
                texts.F_PRIORITY: m.get("priority"), texts.F_TAGS: ", ".join(m.get("tags") or []),
                texts.F_DESCRIPTION: m.get("description"), **_properties(m.get("interactionProperties")),
            }, info={texts.F_VALID_FROM: m.get("validFrom"), texts.F_ID: m["id"],
                     texts.F_UPDATED: m.get("lastUpdated"), texts.F_UPDATED_BY: m.get("lastUpdatedBy")}))
        return out

    def _load_destinations(self) -> list[Item]:
        # Always from the Interaction Manager: the Media Channels API names the fields differently, and one
        # account may allow it where the other does not.
        return [Item(d.get("name") or "", f"{channel}/{d['address']}", hint=f"{d['address']} · {channel}",
                     raw={"channel": channel, "address": d["address"]}, data={
            texts.F_CHANNEL: channel, texts.F_ADDRESS: d["address"], texts.F_ACTIVE: d.get("active"),
            texts.F_DESCRIPTION: d.get("description"), texts.F_SERVICE_NAME: d.get("serviceNameReporting"),
            texts.F_DDIS: ", ".join(d.get("telephonyServerDDIs") or []), **_properties(d.get("interactionProperties")),
        }) for channel, found in self._manager(lambda c: c.list_destinations()).items() for d in found or []]

    def _load_skills(self) -> list[Item]:
        return [Item(s["skillName"], s["skillId"], raw=s, data={texts.F_DESCRIPTION: s.get("description")},
                     info={texts.F_DISPLAY_ID: s.get("skillDisplayId"), texts.F_ID: s["skillId"]})
                for s in self._api(SkillsClient)]

    def _load_groups(self) -> list[Item]:
        return [Item(g["groupName"], g["groupId"], hint=g["groupDisplayId"], raw=g, data={
            texts.F_NAME: g["groupName"], texts.F_DISPLAY_ID: g["groupDisplayId"],
            texts.F_MAX_UNEXPECTED: g.get("groupMaxUnexpectedTime"), texts.F_MAX_WRAP_UP: g.get("groupMaxWrapUpTime"),
        }, info={texts.F_ID: g["groupId"]}) for g in self._api(GroupsClient)]

    def _load_data_sources(self) -> list[Item]:
        names = self.portal.list_data_sources()
        if names is None:
            raise ReadError(texts.NO_DATA_SOURCES)
        return [Item(n) for n in names]

    def _load_custom_configurations(self) -> list[Item]:
        names = self.portal.list_custom_configurations()
        if names is None:
            raise ReadError(texts.NO_CUSTOM_CONFIGURATIONS)
        return [Item(n) for n in names]

    def _load_callback_numbers(self) -> list[Item]:
        return [Item(c.get("name") or "", str(c["id"]), hint=f"{c.get('clid')} · {c.get('language')}", raw=c, data={
            texts.F_NUMBER: c.get("clid"), texts.F_LANGUAGE: c.get("language"), texts.F_RECORD: c.get("record"),
            texts.F_WITHHOLD: c.get("withholdClid"), texts.F_DEFAULT: c.get("isDefaultAccount"),
        }, info={texts.F_ID: str(c["id"])}) for c in self._api(CallbackNumbersClient)]

    def _load_schedules(self) -> list[Item]:
        return [Item(s["name"], s["id"], raw=s, data=_schedule(s), info={
            texts.F_ID: s["id"], texts.F_UPDATED: s.get("lastUpdated"), texts.F_UPDATED_BY: s.get("lastUpdatedBy"),
        }) for s in self._api(SchedulesClient)]

    def _load_audio(self) -> list[Item]:
        return [Item("/".join(x for x in (f.get("relativePath"), f.get("fileName")) if x), raw=f, label=f["fileName"],
                     data={texts.F_SIZE: f.get("size")}, info={texts.F_UPDATED: f.get("lastModified")})
                for f in self._api(AudioLibraryClient)]

    # --- plans ---

    def list_applets(self, plan_id: str) -> PlanData:
        """The plan's applets now, with the settings saved for them by an earlier read."""
        listing = self.portal.list_applets(plan_id).get("applets", [])
        return PlanData(listing, load_cache(self.account.name, plan_id, listing))

    def read_applet(self, plan_id: str, applet: dict, listing: list[dict]) -> dict:
        """{"readAt", "entry"}: the applet's settings, without secrets."""
        with tempfile.TemporaryDirectory() as tmp:  # its audio is only needed for the hash of its content
            entry = export.read_applet(self.portal, plan_id, applet, Path(tmp), listing, log=lambda _: None)
        return {"readAt": datetime.now().isoformat(timespec="seconds"), "entry": settings.scrub_applet(entry, self.key),
                "uses": uses(entry)}


# --- results saved between sessions: exports/<account>/ui-cache/<plan ID>.json, without secrets ---

CONFIGURATION = re.compile(r"#\(([^()]*)\)")  # #(Custom Configuration)


def uses(entry: dict) -> dict[str, list[str]]:
    """The data sources the applet sets and reads, and the Custom Configurations it reads (user, 2026-12-22).
    From the settings as read, before secrets are hidden: a #(Name) in a hidden definition would be lost."""
    found = {"set": export.data_sources_created(entry), "read": export.data_sources_used(entry)}
    if "form" in entry:  # an applet vccflow cannot export: what its editor page holds
        found["read"] |= {n for t in export._strings(entry["form"]) for n in export.PLACEHOLDER.findall(t)}
    found["config"] = {n for t in export._strings([entry.get("settings"), entry.get("form")])
                       for n in CONFIGURATION.findall(t)}
    return {k: sorted(v, key=str.lower) for k, v in found.items()}


def applet_key(applet: dict) -> str:
    return str(applet.get("guid") or applet.get("id") or applet["name"])


def _cache_file(account: str, plan_id: str) -> Path:
    return EXPORTS / account / CACHE / f"{re.sub(r'[^A-Za-z0-9-]', '_', plan_id)}.json"


def load_cache(account: str, plan_id: str, listing: list[dict]) -> dict[str, dict]:
    """The saved settings of the applets still in the plan with the same name and type. Those saved before
    what they use was kept with them (2026-12-22) are read again."""
    try:
        saved = json.loads(_cache_file(account, plan_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    now = {applet_key(a): a for a in listing}
    return {k: e for k, e in saved.items() if k in now and "uses" in e
            and (e["entry"]["name"], e["entry"]["kind"]) == (now[k]["name"], now[k]["appletType"])}


def forget_cache(account: str, plan_id: str) -> None:
    _cache_file(account, plan_id).unlink(missing_ok=True)


def save_cache(account: str, plan_id: str, data: PlanData) -> None:
    path = _cache_file(account, plan_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data.entries, ensure_ascii=False, default=str), encoding="utf-8")
