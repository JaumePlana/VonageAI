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


def numbers_to_map(addresses: list[str], mappings: list[dict], plan_id: str) -> tuple[list[str], list[str]]:
    """Which PSTN numbers a new mapping to the plan should take; and why the others are left.

    A number already mapped to the plan is left. One with only its implicit mapping (tags "Implicit", priority
    100: every number has one, to the placeholder plan named after it) is taken: the new mapping, priority
    200 as the page gives, comes first. One with another explicit mapping is left with a warning: two
    mappings of the same priority would compete."""
    take, notes = [], []
    for address in addresses:
        mine = [m for m in mappings if address in _addresses(m)]
        explicit = [m for m in mine if "Implicit" not in (m.get("tags") or [])]
        if any(m.get("interactionPlan") == plan_id for m in mine):
            notes.append(f"+{address} is already mapped to the plan")
        elif explicit:
            others = ", ".join(m.get("name", "?") for m in explicit)
            notes.append(f"WARNING: +{address} is mapped to another plan ({others}): not mapped; change it in the portal")
        else:
            take.append(address)
    return take, notes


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
                    reporting_group: str | None = None, description: str | None = None) -> dict:
        self._require_writes()
        if self.find_plan(name) is not None:
            raise PlanAdminError(f"An Interaction Plan named '{name}' already exists in '{self.account.name}'")
        body = {"name": name, **NEW_PLAN, "description": description, "reportingGroup": reporting_group,
                "interactionProperties": [{"key": k, "value": v} for k, v in (properties or {}).items()] or None}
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
