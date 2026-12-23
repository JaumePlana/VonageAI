"""Copy a skill, group or schedule into another account, for the desktop app (user, 2026-12-23). No Qt here.

prepare() reads the target account and says what a copy would do (a Proposal); apply() does it.

- Skill: created by name. One the target has (letter case aside) is not copied.
- Group: name, display ID, "Maximum time in unexpected state" and "Maximum time in wrap state". A group with the
  same name is updated (its maximum times; its ID stays). One with only the same ID is the conflict: update that
  group (its name too), or create a new one with an ID VCC chooses, or with an ID the user enters.
- Schedule: created, or the target's one with the same name replaced. One-off special days in the past are left
  out (VCC takes no past date). For a replacement, what is removed and what is applied, the time zone, the 12/24
  hour format and the service statuses are shown first: plans using the schedule get the changes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vccflow import schedules as sched
from vccflow.config import Account
from vccflow.schedules import SchedulesClient
from vccflow.skills import GroupsClient, SkillsClient

SKILLS, GROUPS, SCHEDULES = "skills", "groups", "schedules"
KINDS = (SKILLS, GROUPS, SCHEDULES)
CREATE, UPDATE, NOTHING, CONFLICT = "create", "update", "nothing", "conflict"
# For a group whose ID the target uses for another group.
UPDATE_THAT, AUTO_ID, OWN_ID = "update", "auto", "own"
WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass
class Proposal:
    kind: str
    name: str
    action: str  # CREATE, UPDATE, NOTHING or CONFLICT
    lines: list[str] = field(default_factory=list)  # what is written
    removed: list[str] = field(default_factory=list)  # a schedule's: what the target loses
    warnings: list[str] = field(default_factory=list)
    source: dict = field(default_factory=dict)
    target: dict | None = None  # the target's item it writes over
    body: dict | None = None
    used_ids: set[str] = field(default_factory=set)  # groups: the target's display IDs


def _client(kind: str, account: Account):
    return {SKILLS: SkillsClient, GROUPS: GroupsClient, SCHEDULES: SchedulesClient}[kind](account)


def prepare(kind: str, source: dict, target: Account, client=None) -> Proposal:
    """What copying source (the item as its API lists it) into the target account would do, read now."""
    client = client or _client(kind, target)
    return {SKILLS: _skill, GROUPS: _group, SCHEDULES: _schedule}[kind](source, client.list())


def _skill(source: dict, there: list[dict]) -> Proposal:
    name = source["skillName"]
    same = next((s for s in there if s["skillName"].lower() == name.lower()), None)
    if same:
        return Proposal(SKILLS, name, NOTHING, [f"The target already has the skill '{same['skillName']}'."], source=source,
                        target=same)
    return Proposal(SKILLS, name, CREATE, [f"Create the skill '{name}'."], source=source,
                    body={"name": name, "description": source.get("description") or ""})


def _times(g: dict) -> str:
    return (f"maximum time in unexpected state {g.get('groupMaxUnexpectedTime')} s, "
            f"in wrap state {g.get('groupMaxWrapUpTime')} s")


def _group(source: dict, there: list[dict]) -> Proposal:
    name, gid = source["groupName"], str(source.get("groupDisplayId") or "")
    times = {k: source.get(k) for k in ("groupMaxUnexpectedTime", "groupMaxWrapUpTime")}
    used = {str(g.get("groupDisplayId")) for g in there}
    by_name = next((g for g in there if g["groupName"] == name), None) or next(
        (g for g in there if g["groupName"].lower() == name.lower()), None)
    by_id = next((g for g in there if str(g.get("groupDisplayId")) == gid), None)
    p = Proposal(GROUPS, name, CREATE, source=source, used_ids=used)
    if by_name:
        p.target = by_name
        changes = {k: v for k, v in times.items() if by_name.get(k) != v}
        if by_name["groupName"] != name:
            changes["groupName"] = name
        if str(by_name.get("groupDisplayId")) != gid:
            p.warnings.append(f"The target's group '{by_name['groupName']}' has ID {by_name.get('groupDisplayId')} "
                              f"(the source's has {gid}): matched by name, its ID stays.")
        if not changes:
            p.action = NOTHING
            p.lines.append(f"The target's group '{by_name['groupName']}' has the same settings: nothing to copy.")
            return p
        p.action, p.body = UPDATE, changes
        p.lines.append(f"Update the target's group '{by_name['groupName']}' ({by_name.get('groupDisplayId')}): "
                       + "; ".join(_change(k, by_name.get(k), v) for k, v in changes.items()))
        return p
    if by_id:
        p.action, p.target = CONFLICT, by_id
        p.warnings.append(f"The ID {gid} is used in the target by the group '{by_id['groupName']}'.")
        p.body = {"groupName": name, **times}
        p.lines.append(f"Source group: '{name}' ({gid}), {_times(source)}.")
        return p
    p.body = {"groupDisplayId": gid, "groupName": name, **times}
    p.lines.append(f"Create the group '{name}' with ID {gid}, {_times(source)}.")
    return p


GROUP_LABELS = {"groupName": "name", "groupMaxUnexpectedTime": "maximum time in unexpected state",
                "groupMaxWrapUpTime": "maximum time in wrap state", "groupDisplayId": "ID"}


def _change(key: str, old, new) -> str:
    return f"{GROUP_LABELS.get(key, key)} {old} → {new}"


def _schedule(source: dict, there: list[dict]) -> Proposal:
    name = source["name"]
    today, tz_note = sched.today_in(source.get("timezone") or "UTC")
    body, notes = sched.prepare_copy(source, name, today)
    p = Proposal(SCHEDULES, name, CREATE, source=source, body=body, warnings=[n for n in [tz_note] if n])
    p.warnings += [n[0].upper() + n[1:] + "." for n in notes]
    same = next((s for s in there if s["name"] == name), None)  # names are case-sensitive in VCC
    problems = sched.check(body)
    if problems:
        p.action = NOTHING
        p.warnings += problems
        p.lines.append("The schedule cannot be saved as it is.")
        return p
    if same is None:
        p.lines.append(f"Create the schedule '{name}' ({body.get('timezone')}, "
                       f"{'24' if body.get('is24HourFormat') else '12'}-hour format, statuses "
                       f"{', '.join(body.get('targets') or [])}).")
        return p
    p.target = same
    applied, removed, warnings = schedule_changes(same, body)
    if not applied and not removed:
        p.action = NOTHING
        p.lines.append(f"The target's schedule '{name}' is the same: nothing to copy.")
        return p
    p.action, p.lines, p.removed = UPDATE, applied, removed
    p.warnings = warnings + p.warnings
    return p


def schedule_changes(old: dict, new: dict) -> tuple[list[str], list[str], list[str]]:
    """Replacing old by new: (what is applied, what is removed, warnings)."""
    a, b = sched.comparable(old), sched.comparable(new)
    applied, removed, warnings = [], [], []
    if a.get("timezone") != b.get("timezone"):
        applied.append(f"Time zone changes: {a.get('timezone')} → {b.get('timezone')}")
    if bool(a.get("is24HourFormat")) != bool(b.get("is24HourFormat")):
        applied.append(f"Format changes: {'24' if a.get('is24HourFormat') else '12'}-hour → "
                       f"{'24' if b.get('is24HourFormat') else '12'}-hour")
    gone = [t for t in a.get("targets") or [] if t not in (b.get("targets") or [])]
    new_t = [t for t in b.get("targets") or [] if t not in (a.get("targets") or [])]
    if gone:
        removed.append(f"Service statuses: {', '.join(gone)}")
    if new_t:
        applied.append(f"Service statuses added: {', '.join(new_t)}")
    if gone or new_t:
        warnings.append("The service statuses change: Schedule Routers of the target's plans that use this schedule "
                        "route by status; " + (f"routes for {', '.join(gone)} stop working. " if gone else "")
                        + "Check them after the copy.")
    if a.get("defaultTarget") != b.get("defaultTarget"):
        applied.append(f"Default status: {a.get('defaultTarget')} → {b.get('defaultTarget')}")

    def slots(s: dict, ref):
        periods = ((s.get("dayDefinitions") or {}).get(ref) or {}).get("periods", []) if ref else None
        return [(x["start"], x["end"], x["target"]) for x in periods] if periods is not None else None

    for day in WEEK:
        sa, sb = slots(a, (a.get("dayOfWeek") or {}).get(day)), slots(b, (b.get("dayOfWeek") or {}).get(day))
        if sa != sb:
            applied.append(f"{day.capitalize()}: {sched.show_slots(sa)} → {sched.show_slots(sb)}")
    ca = {c["name"]: c for c in a.get("customDays") or []}
    cb = {c["name"]: c for c in b.get("customDays") or []}
    for n in sorted(ca.keys() | cb.keys(), key=lambda k: (k.lower(), k)):
        if n not in cb:
            removed.append(f"Special day '{n}' ({ca[n]['date']}): {sched.show_slots(slots(a, ca[n]['dayDefinition']))}")
        elif n not in ca:
            applied.append(f"Special day added: '{n}' ({cb[n]['date']}): "
                           f"{sched.show_slots(slots(b, cb[n]['dayDefinition']))}")
        else:
            was = (ca[n]["date"], ca[n].get("enabled"), slots(a, ca[n]["dayDefinition"]))
            now = (cb[n]["date"], cb[n].get("enabled"), slots(b, cb[n]["dayDefinition"]))
            if was != now:
                applied.append(f"Special day '{n}': {_day(*was)} → {_day(*now)}")
    if removed or applied:
        warnings.insert(0, f"The target's Interaction Plans that use '{old['name']}' get these changes.")
    return applied, removed, warnings


def _day(date: str, enabled, slots) -> str:
    return f"{date}{'' if enabled is not False else ' (disabled)'}, {sched.show_slots(slots)}"


def apply(p: Proposal, target: Account, choice: str = UPDATE_THAT, own_id: str = "", client=None) -> str:
    """Do what the proposal says; for a group conflict, as chosen. Return what was done, in words."""
    client = client or _client(p.kind, target)
    if p.action == NOTHING:
        return p.lines[0] if p.lines else "Nothing to copy."
    if p.kind == SKILLS:
        client.create(p.body["name"], p.body["description"])
        return f"The skill '{p.name}' was created in {target.name}."
    if p.kind == GROUPS:
        if p.action == UPDATE or (p.action == CONFLICT and choice == UPDATE_THAT):
            client.update(p.target, **p.body)
            return f"The group '{p.target['groupName']}' ({p.target.get('groupDisplayId')}) was updated in {target.name}."
        body = dict(p.body)
        if p.action == CONFLICT:
            if choice == OWN_ID and not own_id.strip():
                raise ValueError("Enter an ID for the new group.")
            if choice == OWN_ID and own_id.strip() in p.used_ids:
                raise ValueError(f"The ID {own_id.strip()} is used in {target.name} too.")
            body["groupDisplayId"] = own_id.strip() if choice == OWN_ID else ""
        made = client.create(body.get("groupDisplayId", ""), body["groupName"], body["groupMaxUnexpectedTime"],
                             body["groupMaxWrapUpTime"])
        return (f"The group '{p.name}' was created in {target.name} with ID "
                f"{(made or {}).get('groupDisplayId') or body.get('groupDisplayId') or '(chosen by VCC)'}.")
    if p.action == UPDATE:
        client.update(p.target["id"], p.body)
        return f"The schedule '{p.name}' was replaced in {target.name}."
    client.create(p.body)
    return f"The schedule '{p.name}' was created in {target.name}."
