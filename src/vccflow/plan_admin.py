"""Create and edit Interaction Plans, destinations and mappings: the API behind VCC Admin's Interaction
Plan Management page (exports/HAR/interactionPlanManager.har, 2026-11-30), on the API host.

- Plans: POST interaction-plan/plans {name, allowTransfer, enableDtmfTransfer, allowScvTransfer,
  appletRestrictionLevel, description, reportingGroup, tags, interactionProperties} -> 201 with the plan;
  PATCH interaction-plan/plans/<id> with the same fields (the whole object); the page "deletes" a plan by
  archiving it: PATCH {"archived": true, "name": "<name><YYYY-MM-DD-hh-mm>"}. Only the name is required.
- Plan data sources ("keys") are the plan's interactionProperties [{key, value}]: optional, several
  (the user thinks 15 at most).
- Destinations: POST address/api {type "api", name, address, description, serviceNameReporting,
  interactionProperties}; PATCH address/api/<address>; DELETE address/api/<address>. Only API destinations
  can be created (PSTN numbers are provisioned by Vonage). A PSTN destination is edited the same way
  (interactionPlanManager_editInteractionPlan.har): PATCH address/pstn/<number without +> {type "pstn", name,
  description, serviceNameReporting, interactionProperties} (null clears them).
- Mappings: POST interaction-plan/mappings {name, priority, description, interactionPlan (plan ID), rules
  {toAddress {type "List", channelAddresses [{channelType, address}]}, fromAddress}, validFrom,
  interactionProperties}; PATCH and DELETE interaction-plan/mappings/<id>. Name, at least one destination
  and the plan are required. The page creates mappings with priority 200 (a testing plan adds a second
  mapping "testing-<id>", priority 300, with the interaction source as fromAddress: not used here).

Scopes: interaction-plans:read/write, addresses:read/write; the portal login offers them all.
"""

from __future__ import annotations

from urllib.parse import quote

from vccflow.scoped_api import ApiError, ScopedApi

PLANS = "interaction-plan/plans"
MAPPINGS = "interaction-plan/mappings"
PLAN_READ, PLAN_WRITE = ("interaction-plans:read", "interaction-plans:write"), ("interaction-plans:write",)
ADDRESS_READ = ("addresses:read", "addresses:write")
ADDRESS_WRITE = "addresses:write"
# The fields the page posts when it creates or edits a plan (0025, 0030).
PLAN_FIELDS = ("name", "allowTransfer", "enableDtmfTransfer", "allowScvTransfer", "appletRestrictionLevel",
               "description", "reportingGroup", "tags", "interactionProperties")
NEW_PLAN = {"allowTransfer": False, "enableDtmfTransfer": False, "allowScvTransfer": False,
            "appletRestrictionLevel": "Default", "description": None, "reportingGroup": None, "tags": None,
            "interactionProperties": None}
MAPPING_PRIORITY = 200  # what the page gives a new mapping


class PlanAdminError(ApiError):
    pass


def merge_properties(current: list[dict] | None, wanted: dict[str, str]) -> tuple[list[dict], list[str]]:
    """The plan's interaction properties with the wanted ones set; keys match without letter case (as data
    source names do). Return (the new list, what changes: "added X = v", "changed X from a to v")."""
    out = [dict(p) for p in current or []]
    changes = []
    for key, value in wanted.items():
        there = next((p for p in out if str(p.get("key", "")).lower() == key.lower()), None)
        if there is None:
            out.append({"key": key, "value": value})
            changes.append(f"added {key} = {value}")
        elif there.get("value") != value:
            changes.append(f"changed {there['key']} from {there.get('value')!r} to {value!r}")
            there["value"] = value
    return out, changes


def plan_mappings(addresses: list[str], mappings: list[dict], plan_id: str,
                  plan_name: str) -> tuple[list[dict], list[str]]:
    """How to map the design's PSTN numbers to the plan (user, 2026-12-01). Returns (actions, notes).

    A mapping to another plan whose destinations are ALL numbers the design sends to this plan is pointed at
    this plan (user, 2026-12-01). The target is a mapping that already goes to the plan (the one named after
    the plan first), else such a repointed mapping (the one named after the plan first); without either, a new
    mapping is created, named after the plan, or "<name> (2)", "(3)"... when that name is taken: mapping names
    are unique. A mapping with other destinations keeps its plan. Each number not yet mapped to the plan is
    added to the target and taken out of the explicit mappings that send it to another plan; one of those left
    without numbers is deleted (a mapping needs at least one destination). Implicit mappings (tags "Implicit",
    priority 100, one per number) are left: the target, priority 200, comes first. Testing mappings (with an
    interaction source, fromAddress) are left, with a note.

    Actions, in the order to apply them (the target first, so no number is ever left unmapped):
    {"op": "create", "name", "addresses"}, {"op": "add", "mapping", "addresses"},
    {"op": "repoint", "mapping", "addresses" (to add)}, {"op": "remove", "mapping", "addresses"},
    {"op": "delete", "mapping", "addresses"}."""
    def explicit(m: dict) -> bool:
        return "Implicit" not in (m.get("tags") or [])

    def testing(m: dict) -> bool:
        return bool((m.get("rules") or {}).get("fromAddress"))

    to_plan = [m for m in mappings if m.get("interactionPlan") == plan_id and explicit(m) and not testing(m)]
    target = next((m for m in to_plan if m.get("name") == plan_name), to_plan[0] if to_plan else None)
    notes: list[str] = []
    wanted = []
    for a in addresses:
        if any(a in _addresses(m) for m in to_plan):
            notes.append(f"+{a} is already mapped to the plan")
        else:
            wanted.append(a)
    for m in mappings:
        if testing(m) and m.get("interactionPlan") != plan_id and set(addresses) & set(_addresses(m)):
            notes.append(f"testing mapping '{m.get('name')}' also has "
                         f"{', '.join('+' + a for a in addresses if a in _addresses(m))}: left as it is")
    others = [m for m in mappings
              if m.get("interactionPlan") != plan_id and explicit(m) and not testing(m) and set(wanted) & set(_addresses(m))]
    whole = [m for m in others if set(_addresses(m)) <= set(wanted)]
    covered = {a for m in whole for a in _addresses(m)}
    rest = [a for a in wanted if a not in covered]
    actions: list[dict] = []
    if whole and target is None:
        target = next((m for m in whole if m.get("name") == plan_name), whole[0])
    for m in whole:
        actions.append({"op": "repoint", "mapping": m, "addresses": rest if m is target else []})
    if rest and target is not None and target not in whole:
        actions.append({"op": "add", "mapping": target, "addresses": rest})
    elif rest and target is None:
        names = {m.get("name") for m in mappings}
        name, n = plan_name, 2
        while name in names:
            name, n = f"{plan_name} ({n})", n + 1
        if name != plan_name:
            notes.append(f"a mapping named '{plan_name}' already exists (to another plan): the new one is '{name}'")
        actions.append({"op": "create", "name": name, "addresses": rest})
    for m in others:
        if any(m is w for w in whole):
            continue
        moved = [a for a in wanted if a in _addresses(m)]
        if not moved:
            continue
        left = [a for a in _addresses(m) if a not in moved]
        actions.append({"op": "remove" if left else "delete", "mapping": m, "addresses": moved})
    return actions, notes


def _addresses(mapping: dict) -> list[str]:
    rules = (mapping.get("rules") or {}).get("toAddress") or {}
    return [c.get("address") for c in rules.get("channelAddresses") or []]


class PlanAdmin(ScopedApi):
    error = PlanAdminError
    what = "Interaction Plan management"

    def __init__(self, account, *args, **kwargs):
        super().__init__(account, *args, **kwargs)
        self.base = account.manager_api_url

    def list_plans(self, include_archived: bool = False) -> list[dict]:
        plans = self._call("GET", f"{self.base}/{PLANS}", PLAN_READ).json()
        return plans if include_archived else [p for p in plans if not p.get("archived")]

    def find_plan(self, name: str) -> dict | None:
        """The plan with exactly this name (not archived), or None; several is an error."""
        found = [p for p in self.list_plans() if p.get("name") == name]
        if len(found) > 1:
            raise PlanAdminError(f"'{self.account.name}' has {len(found)} Interaction Plans named '{name}'")
        return found[0] if found else None

    def create_plan(self, name: str, properties: dict[str, str] | None = None,
                    reporting_group: str | None = None, description: str | None = None,
                    fields: dict | None = None) -> dict:
        """fields: more of PLAN_FIELDS to set (e.g. another plan's settings, copied)."""
        self._require_writes()
        if self.find_plan(name) is not None:
            raise PlanAdminError(f"An Interaction Plan named '{name}' already exists in '{self.account.name}'")
        body = {"name": name, **NEW_PLAN, "description": description, "reportingGroup": reporting_group,
                "interactionProperties": [{"key": k, "value": v} for k, v in (properties or {}).items()] or None}
        unknown = set(fields or {}) - set(PLAN_FIELDS)
        if unknown:
            raise PlanAdminError(f"Plan fields {', '.join(sorted(unknown))} have not been recorded")
        body.update({k: v for k, v in (fields or {}).items() if k not in ("name", "interactionProperties")})
        return self._call("POST", f"{self.base}/{PLANS}", PLAN_WRITE, json=body).json()

    def update_plan(self, plan: dict, **changes) -> dict:
        """PATCH the plan as the page does: its whole object, with the changes."""
        self._require_writes()
        unknown = set(changes) - set(PLAN_FIELDS)
        if unknown:
            raise PlanAdminError(f"Plan fields {', '.join(sorted(unknown))} have not been recorded")
        body = {k: plan.get(k, NEW_PLAN.get(k)) for k in PLAN_FIELDS}
        body.update(changes)
        return self._call("PATCH", f"{self.base}/{PLANS}/{plan['id']}", PLAN_WRITE, json=body).json()

    def archive_plan(self, plan: dict, now=None) -> dict:
        """"Delete" a plan as VCC Admin does (0027, 0071): archive it, renamed "<name><YYYY-MM-DD-hh-mm>" so its
        name is free again. Its applets stay in the archived plan."""
        from datetime import datetime
        self._require_writes()
        stamp = (now or datetime.now()).strftime("%Y-%m-%d-%I-%M")
        return self._call("PATCH", f"{self.base}/{PLANS}/{plan['id']}", PLAN_WRITE,
                          json={"archived": True, "name": f"{plan['name']}{stamp}"}).json()

    def list_destinations(self, channel: str) -> list[dict]:
        return self._call("GET", f"{self.base}/address/{channel}", ADDRESS_READ).json()

    def update_destination(self, dest: dict, properties: list[dict] | None) -> dict:
        """PATCH a destination as the page does (its name, description and reporting with the new data sources)."""
        self._require_writes()
        kind = str(dest.get("type") or "").lower()
        if kind not in ("pstn", "api"):
            raise PlanAdminError(f"Editing {dest.get('type')} destinations has not been recorded")
        body = {"type": kind, "name": dest.get("name"), "description": dest.get("description"),
                "serviceNameReporting": dest.get("serviceNameReporting"), "interactionProperties": properties or None}
        url = f"{self.base}/address/{kind}/{quote(str(dest['address']), safe='')}"
        return self._call("PATCH", url, (ADDRESS_WRITE,), json=body).json()

    def list_mappings(self) -> list[dict]:
        return self._call("GET", f"{self.base}/{MAPPINGS}", PLAN_READ).json()

    def update_mapping(self, mapping: dict, **changes) -> dict:
        """PATCH a mapping as the page does (0052): its whole object, with the changes."""
        self._require_writes()
        fields = ("name", "priority", "description", "interactionPlan", "rules", "validFrom", "interactionProperties")
        unknown = set(changes) - set(fields)
        if unknown:
            raise PlanAdminError(f"Mapping fields {', '.join(sorted(unknown))} have not been recorded")
        body = {k: mapping.get(k) for k in fields}
        body["rules"] = {"toAddress": (mapping.get("rules") or {}).get("toAddress"),
                         "fromAddress": (mapping.get("rules") or {}).get("fromAddress")}
        body.update(changes)
        return self._call("PATCH", f"{self.base}/{MAPPINGS}/{mapping['id']}", PLAN_WRITE, json=body).json()

    def delete_mapping(self, mapping: dict) -> None:
        """DELETE a mapping, as the page does (interactionPlanManager.har)."""
        self._require_writes()
        self._call("DELETE", f"{self.base}/{MAPPINGS}/{mapping['id']}", PLAN_WRITE)

    def set_mapping_numbers(self, mapping: dict, addresses: list[str]) -> dict:
        """PATCH a mapping with these PSTN numbers as its destinations (its other channels kept)."""
        to = dict((mapping.get("rules") or {}).get("toAddress") or {"type": "List"})
        others = [c for c in to.get("channelAddresses") or [] if c.get("channelType") != "Pstn"]
        to["channelAddresses"] = others + [{"channelType": "Pstn", "address": a} for a in addresses]
        return self.update_mapping(mapping, rules={"toAddress": to,
                                                   "fromAddress": (mapping.get("rules") or {}).get("fromAddress")})

    def create_mapping(self, name: str, plan_id: str, addresses: list[tuple[str, str]],
                       properties: dict[str, str] | None = None, description: str | None = None,
                       priority: int = MAPPING_PRIORITY) -> dict:
        """A mapping of destinations [(channelType "Pstn" | "Api", address)] to a plan, as the page creates it."""
        self._require_writes()
        if not name or not addresses or not plan_id:
            raise PlanAdminError("A mapping needs a name, at least one destination and a plan")
        body = {"name": name, "priority": priority, "description": description, "interactionPlan": plan_id,
                "rules": {"toAddress": {"type": "List", "channelAddresses": [
                    {"channelType": t, "address": a} for t, a in addresses]}, "fromAddress": None},
                "validFrom": None,
                "interactionProperties": [{"key": k, "value": v} for k, v in (properties or {}).items()] or None}
        return self._call("POST", f"{self.base}/{MAPPINGS}", PLAN_WRITE, json=body).json()
