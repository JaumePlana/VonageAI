"""Copy an Interaction Plan from one account to another (or within one), step by step, for the desktop app's copy
wizard (user, 2026-12-22): export the source, check the copy without writing, then copy and compare. No Qt here.

The steps are what copy-plan does, plus what the wizard lets the user choose: a target plan that does not exist yet
(created with the source's name), what to do with the data sources set at the plan's level (its
interactionProperties), and which of the missing skills, groups and schedules to create.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from vccflow import compare, export, importer
from vccflow.auth import AuthError, TokenProvider
from vccflow.config import Account
from vccflow.manager import ManagerClient, ManagerError
from vccflow.plan_admin import PlanAdmin, merge_properties
from vccflow.portal import PortalClient, PortalError
from vccflow.portal_token import PortalTokenProvider
from vccflow.schedules import SchedulesClient
from vccflow.skills import GroupsClient, SkillsClient

Log = Callable[[str], None]

# What to do with the data sources set at the plan's level (user, 2026-12-22, as for destinations).
KEEP, ADD, APPLY = "keep", "add", "apply"
# The plan's own settings the wizard can copy (user, 2026-12-23), as VCC Admin names them: description, reporting
# group, tags, Allow DTMF transfer, Display in agent interface, Show in Salesforce. The plan's type (applet
# restriction level) only when the plan is created: VCC Admin does not let it be changed afterwards.
SETTINGS = ("description", "reportingGroup", "tags", "enableDtmfTransfer", "allowTransfer", "allowScvTransfer")
CREATE_ONLY_SETTINGS = ("appletRestrictionLevel",)


def plan_settings(plan: dict | None, new: bool) -> dict:
    """The settings of plan (the plans list's entry) to copy into a new plan (new) or an existing one."""
    keys = SETTINGS + (CREATE_ONLY_SETTINGS if new else ())
    return {k: (plan or {}).get(k) for k in keys if k in (plan or {})}


def properties_after(source: list[dict] | None, target: list[dict] | None, mode: str) -> list[dict]:
    """The target plan's data sources after the copy. KEEP: as they are; ADD: the source's on top of the target's (a
    key both have, letter case aside, takes the source's value); APPLY: the source's only."""
    if mode == KEEP:
        return [dict(p) for p in target or []]
    if mode == APPLY:
        return [{"key": p.get("key"), "value": p.get("value")} for p in source or []]
    merged, _ = merge_properties(target, {p.get("key"): p.get("value") for p in source or []})
    return merged


@dataclass
class Copy:
    """One copy: what the wizard has chosen."""

    source: Account
    source_plan_id: str
    source_plan_name: str
    target: Account
    target_plan_id: str | None  # None: the plan is created, named target_plan_name
    target_plan_name: str
    properties: str = KEEP
    skip: dict[str, set[str]] = field(default_factory=dict)  # see importer.import_plan
    folder: Path | None = None  # the export, once made
    settings: dict | None = None  # the source plan's settings to apply (see plan_settings); None: left as they are

    @property
    def new_plan(self) -> bool:
        return self.target_plan_id is None


def _manager(account: Account) -> ManagerClient:
    return ManagerClient(TokenProvider(account) if account.has_api_credentials else PortalTokenProvider(account))


def plan_metadata(portal: PortalClient, plan_id: str, log: Log) -> dict | None:
    """The plan-level settings an export keeps (reporting group, Outbound CLID), as copy-plan reads them."""
    for client in ([_manager(portal.account)] + ([ManagerClient(PortalTokenProvider(portal.account))]
                                                 if portal.account.has_api_credentials else [])):
        try:
            plan = next((p for p in client.list_plans(include_archived=True) if p["id"] == plan_id), None)
        except (AuthError, ManagerError, PortalError) as e:
            log(f"WARNING: could not read the plan's settings: {e}")
            continue
        if plan:
            return {"reportingGroupName": plan.get("reportingGroup"), "displayInAgentInterface": None,
                    "outboundClidBehaviour": plan.get("outboundClidBehaviour"), "outboundClid": plan.get("outboundClid")}
        return None
    return None


def export_source(job: Copy, log: Log) -> Path:
    """Export the source plan, with its audio, where copy-plan puts it: exports/<account>/plans/<plan name>."""
    portal = PortalClient(job.source)
    folder = Path("exports") / job.source.name / "plans" / export._safe_filename(job.source_plan_name)
    log(f"Exporting '{job.source_plan_name}' from '{job.source.name}'")
    doc = export.export_plan(portal, job.source_plan_id, job.source_plan_name, folder,
                             metadata=plan_metadata(portal, job.source_plan_id, log), log=log,
                             schedules=SchedulesClient(job.source, log=log), groups=GroupsClient(job.source, log=log))
    media = sum(len(a.get("media", [])) for a in doc["applets"])
    log(f"Exported {len(doc['applets'])} applets and {media} audio files")
    job.folder = folder
    return folder


def _import(job: Copy, portal: PortalClient, plan_id: str | None, dry_run: bool, log: Log,
            report: dict | None = None) -> list[str]:
    return importer.import_plan(portal, job.folder, plan_id, job.target_plan_name, dry_run=dry_run,
                                skip_unsupported=True, log=log, skills=SkillsClient(job.target, log=log),
                                groups=GroupsClient(job.target, log=log), schedules=SchedulesClient(job.target, log=log),
                                report=report, skip=job.skip)


def check(job: Copy, log: Log) -> dict:
    """The import's checks, without writing: importer's report. A problem that stops the copy is in
    report["problems"], or raised as an error."""
    report: dict = {}
    log(f"Checking the copy into '{job.target_plan_name}' in '{job.target.name}'"
        + (" (a new plan)" if job.new_plan else ""))
    _import(job, PortalClient(job.target), job.target_plan_id, True, log, report)
    return report


def _admin_plan(admin: PlanAdmin, plan_id: str) -> dict:
    plan = next((p for p in admin.list_plans() if p["id"] == plan_id), None)
    if plan is None:
        raise PortalError(f"The plan {plan_id} is not in the account any more")
    return plan


def run(job: Copy, source_properties: list[dict] | None, log: Log) -> dict:
    """Copy: create the target plan if it is new, import the applets, set the plan's data sources, then compare
    both plans. Return {"plan_id", "differences" (read back after the import), "report" (compare's)}."""
    admin = PlanAdmin(job.target, log=log)
    plan_id, new = job.target_plan_id, job.new_plan
    if new:
        wanted = properties_after(source_properties, [], job.properties)
        log(f"Creating the plan '{job.target_plan_name}' in '{job.target.name}'")
        props = {p["key"]: p["value"] for p in wanted}
        created = (admin.create_plan(job.target_plan_name, props, fields=job.settings) if job.settings
                   else admin.create_plan(job.target_plan_name, props))
        plan_id = created["id"]
        job.target_plan_id = plan_id
        if wanted:
            log(f"   with {len(wanted)} data sources at the plan's level: {', '.join(p['key'] for p in wanted)}")
        if job.settings:
            log(f"   with the source plan's settings: {_settings_text(job.settings)}")
    portal = PortalClient(job.target)
    import_report: dict = {}
    differences = _import(job, portal, plan_id, False, log, import_report)
    if not new and (job.properties != KEEP or job.settings):
        plan = _admin_plan(admin, plan_id)
        changes: dict = {}
        if job.properties != KEEP:
            wanted = properties_after(source_properties, plan.get("interactionProperties"), job.properties)
            if wanted != [dict(p) for p in plan.get("interactionProperties") or []]:
                log(f"4. Setting the plan's data sources ({'added' if job.properties == ADD else 'applied'} "
                    "from the source)")
                changes["interactionProperties"] = wanted or None
        settings = {k: v for k, v in (job.settings or {}).items() if k in SETTINGS and plan.get(k) != v}
        if settings:
            log(f"4. Setting the source plan's settings: {_settings_text(settings)}")
            changes.update(settings)
        if changes:
            admin.update_plan(plan, **changes)
    if differences:
        log("WARNING: the copy differs from the source:")
        for d in differences:
            log(f"  {d}")
    log("Comparing both plans")
    source_portal = PortalClient(job.source)
    report = compare.compare_plans(source_portal, job.source_plan_id, job.source_plan_name, portal, plan_id,
                                   job.target_plan_name, plan_metadata(source_portal, job.source_plan_id, log),
                                   plan_metadata(portal, plan_id, log))
    log(compare.format_report(report))
    return {"plan_id": plan_id, "differences": differences, "report": report, "import": import_report}


def _settings_text(settings: dict) -> str:
    return ", ".join(f"{k} = {v!r}" for k, v in settings.items())
