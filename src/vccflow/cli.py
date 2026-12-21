"""Command-line entry point: vccflow <command> --account <name>."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from vccflow import compare, export, har, importer, manager, poc, textcheck, visio, visio_plan
from vccflow.auth import AuthError, TokenProvider
from vccflow.config import ConfigError, MissingPortalAccount, list_account_names, load_account
from vccflow.ipm import IpmClient, IpmError
from vccflow.manager import ManagerClient, ManagerError
from vccflow.media_channels import MediaChannelsClient, MediaChannelsError
from vccflow import callback_numbers
from vccflow.callback_numbers import CallbackNumbersClient, CallbackNumbersError
from vccflow import schedules
from vccflow.schedules import SchedulesClient, SchedulesError
from vccflow.skills import GroupsClient, GroupsError, SkillsClient, SkillsError
from vccflow.portal import PortalClient, PortalError, check_portal_account, remove_session
from vccflow.portal_token import PortalTokenProvider


def _client(args: argparse.Namespace) -> IpmClient:
    account = load_account(args.account, Path(args.config))
    return IpmClient(TokenProvider(account))


def _manager(args: argparse.Namespace) -> ManagerClient:
    """Interaction Manager API client: API credentials if the account has them, else the portal login."""
    account = load_account(args.account, Path(args.config))
    if account.has_api_credentials:
        return ManagerClient(TokenProvider(account))
    print(f"No API credentials for '{account.name}'; using the portal login.", file=sys.stderr)
    return ManagerClient(PortalTokenProvider(account))


def _with_portal_login_fallback(args: argparse.Namespace, call):
    """Run call(client); if the API credentials lack the scope, retry with the portal login's token."""
    client = _manager(args)
    try:
        return call(client)
    except (AuthError, ManagerError) as e:
        refused = "invalid_scope" in str(e) or getattr(e, "status", None) == 403
        if not refused or isinstance(client.tokens, PortalTokenProvider):
            raise
    print(f"The API credentials of '{args.account}' lack the scope; using the portal login.", file=sys.stderr)
    return call(ManagerClient(PortalTokenProvider(client.tokens.account)))


def _portal(args: argparse.Namespace, account_name: str | None = None) -> tuple[PortalClient, ManagerClient | None]:
    """Portal client, plus the Interaction Manager API client used to look plans up (if credentials exist)."""
    account = load_account(account_name or args.account, Path(args.config))
    api = ManagerClient(TokenProvider(account)) if account.has_api_credentials else None
    return PortalClient(account), api


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_accounts(args: argparse.Namespace) -> None:
    for name in list_account_names(Path(args.config)):
        print(name)


def cmd_list_plans(args: argparse.Namespace) -> None:
    account = load_account(args.account, Path(args.config))
    if args.source == "portal":
        _print_json(PortalClient(account).list_plans())
    elif args.source == "ipm":
        _print_json(IpmClient(TokenProvider(account)).list_plans())
    else:
        _print_json(_with_portal_login_fallback(args, lambda c: c.list_plans(include_archived=args.archived)))


def cmd_list_mappings(args: argparse.Namespace) -> None:
    _print_json(_with_portal_login_fallback(args, lambda c: c.list_mappings()))


def _callback_numbers(args: argparse.Namespace) -> CallbackNumbersClient:
    return CallbackNumbersClient(load_account(args.account, Path(args.config)))


def cmd_list_callback_numbers(args: argparse.Namespace) -> None:
    _print_json(_callback_numbers(args).list())


def cmd_export_callback_numbers(args: argparse.Namespace) -> None:
    text = _callback_numbers(args).export_csv()
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8", newline="")
        print(f"Saved {args.out}: fill in NewName for the entries to rename, then run rename-callback-numbers.")
    else:
        sys.stdout.write(text)


def cmd_rename_callback_numbers(args: argparse.Namespace) -> None:
    client = _callback_numbers(args)
    text = Path(args.csv).read_text(encoding="utf-8-sig")
    changes = client.plan_bulk(callback_numbers.parse_csv(text))
    if not changes:
        print("Nothing to rename: no row has a NewName different from its Name.")
        return
    for c in changes:
        print(f"  {c['Clid']} ({c['entry'].get('language')}): '{c['Name']}' -> '{c['NewName']}'")
    if args.dry_run:
        print(f"Dry run: {len(changes)} entries would be renamed in '{args.account}'.")
        return
    message, done = client.rename_bulk(text)
    print(f"{message} Checked: the {len(done)} entries above now have their new names.")


def cmd_list_data_sources(args: argparse.Namespace) -> None:
    """The account's data source names, sorted as VCC treats them: not case-sensitive."""
    names = PortalClient(load_account(args.account, Path(args.config))).list_data_sources(args.plan)
    if names is None:
        raise SystemExit(f"No Announcer, Set Data Source or Data Connector in '{args.account}' to read the list from.")
    likes = [s.lower() for s in args.like or []]
    names = [n for n in names if not likes or any(s in n.lower() for s in likes)]
    _print_json(sorted(names, key=lambda n: (n.lower(), n)))


def cmd_list_custom_configurations(args: argparse.Namespace) -> None:
    """The account's Custom Configuration names, sorted; Vonage sets them and their values on request."""
    names = PortalClient(load_account(args.account, Path(args.config))).list_custom_configurations(args.plan)
    if names is None:
        raise SystemExit(f"No Data Connector in '{args.account}' to read the list from.")
    likes = [s.lower() for s in args.like or []]
    names = [n for n in names if not likes or any(s in n.lower() for s in likes)]
    _print_json(sorted(names, key=lambda n: (n.lower(), n)))


def cmd_rename_callback_number(args: argparse.Namespace) -> None:
    saved = _callback_numbers(args).rename(args.number, args.name)
    print(f"Renamed {saved['clid']} ({saved.get('language')}, ID {saved['id']}) to '{saved['name']}' in '{args.account}'.")


def cmd_list_skills(args: argparse.Namespace) -> None:
    """The account's skills (User Admin API), sorted by name: name and ID."""
    items = SkillsClient(load_account(args.account, Path(args.config))).list()
    _print_json(sorted(({"name": s["skillName"], "id": s["skillId"]} for s in items), key=lambda s: s["name"].lower()))


def _schedules(args: argparse.Namespace, account_name: str) -> SchedulesClient:
    return SchedulesClient(load_account(account_name, Path(args.config)))


def cmd_list_schedules(args: argparse.Namespace) -> None:
    items = _schedules(args, args.account).list()
    if args.summary:
        for s in sorted(items, key=lambda s: s["name"].lower()):
            print(schedules.describe(s))
    else:
        _print_json(items)


def cmd_copy_schedule(args: argparse.Namespace) -> None:
    target_name = args.to or args.source_account
    new_name = args.name or args.schedule
    if target_name == args.source_account and new_name == args.schedule:
        raise SystemExit("A copy in the same account needs another name: add --name \"<new name>\"")
    source = _schedules(args, args.source_account)
    target = source if target_name == args.source_account else _schedules(args, target_name)
    original = source.find(args.schedule)
    saved, body, notes = source.copy_to(original, new_name, target, dry_run=args.dry_run)
    for n in notes:
        print(f"NOTE: {n}")
    special = body.get("customDays") or []
    what = (f"'{original['name']}' ({args.source_account}) -> '{new_name}' ({target_name}): "
            f"{len(body.get('targets') or [])} service statuses, {len(body.get('dayOfWeek') or {})} active weekdays, "
            f"{len(special)} special days")
    if args.dry_run:
        print(f"Dry run, nothing written: {what}")
        return
    print(f"Copied {what}; new ID {saved['id']}.")
    diffs = schedules.differences(original, saved)
    left_out = {f"special day '{c['name']}' only in the first" for c in original.get("customDays") or []
                if c["name"] not in {d["name"] for d in special}}
    unexpected = [d for d in diffs if d not in left_out]
    if unexpected:
        print("WARNING: the copy differs from the source:\n  " + "\n  ".join(unexpected))
    else:
        print("Read back: the copy matches the source"
              + (" apart from the special days left out above." if left_out else "."))


def cmd_delete_schedule(args: argparse.Namespace) -> None:
    client = _schedules(args, args.account)
    s = client.find(args.schedule)
    print(f"{'Would delete' if args.dry_run else 'Deleting'} '{s['name']}' (ID {s['id']}) in '{args.account}': "
          f"{len(s.get('dayOfWeek') or {})} active weekdays, {len(s.get('customDays') or [])} special days, "
          f"last updated {s.get('lastUpdated')} by {s.get('lastUpdatedBy')}.")
    if args.dry_run:
        print("Dry run: nothing deleted. vccflow cannot tell whether a plan's Schedule Router uses it: check before deleting.")
        return
    client.delete(s["id"])
    print(f"Deleted; '{s['name']}' is no longer listed in '{args.account}'.")


def cmd_compare_schedules(args: argparse.Namespace) -> None:
    a = _schedules(args, args.source_account).find(args.schedule)
    b = _schedules(args, args.to or args.source_account).find(args.other or args.schedule)
    diffs = schedules.differences(a, b)
    print(f"Comparing '{a['name']}' ({args.source_account}) with '{b['name']}' ({args.to or args.source_account})")
    print(f"DIFFERENCES ({len(diffs)})" + "".join(f"\n  {d}" for d in diffs))
    if diffs:
        raise SystemExit(1)


def cmd_list_destinations(args: argparse.Namespace) -> None:
    channels = tuple(args.channel) if args.channel else manager.CHANNELS
    account = load_account(args.account, Path(args.config))
    if args.source == "media-channels" and account.has_api_credentials:
        try:
            _print_json(MediaChannelsClient(TokenProvider(account)).list_destinations(channels))
            return
        except (AuthError, MediaChannelsError) as e:
            refused = "invalid_scope" in str(e) or getattr(e, "status", None) == 403
            if not refused:
                raise
            print(f"The API credentials of '{account.name}' cannot use the Media Channels API (scope admin:read); "
                  "using the Interaction Manager instead.", file=sys.stderr)
    _print_json(_with_portal_login_fallback(args, lambda c: c.list_destinations(channels)))


def _plan_metadata(portal: PortalClient, api: ManagerClient | None, plan_id: str) -> dict | None:
    """Plan-level settings for the export: reporting group and Outbound CLID from the Interaction
    Manager API (with the portal login's token if the account has no API credentials), and the
    agent-interface flag from the public IPM API, which only API credentials can reach."""
    metadata: dict = {}
    try:
        client = api or ManagerClient(PortalTokenProvider(portal.account))
        plan = next((p for p in client.list_plans(include_archived=True) if p["id"] == plan_id), None)
        if plan:
            metadata = {
                "reportingGroupName": plan.get("reportingGroup"),
                "displayInAgentInterface": None,
                "outboundClidBehaviour": plan.get("outboundClidBehaviour"),
                "outboundClid": plan.get("outboundClid"),
            }
    except (AuthError, ManagerError, PortalError) as e:
        print(f"WARNING: could not read the plan's settings: {e}", file=sys.stderr)
    if api:
        try:
            ipm = IpmClient(api.tokens).get_plan(plan_id)
            metadata.setdefault("reportingGroupName", ipm.get("reportingGroupName"))
            metadata["displayInAgentInterface"] = ipm.get("displayInAgentInterface")
        except IpmError:
            pass  # the public API is not enabled on every account
    return metadata or None


def _export(portal: PortalClient, api: ManagerClient | None, plan: str, out: str | None) -> tuple[Path, str]:
    """Export a plan; return (export folder, plan ID)."""
    account = portal.account.name
    plan_id, plan_name = poc.resolve_plan(plan, portal, api)
    metadata = _plan_metadata(portal, api, plan_id)
    folder = Path(out or f"exports/{account}/plans/{export._safe_filename(plan_name)}")
    print(f"Exporting '{plan_name}' from '{account}' to {folder}")
    doc = export.export_plan(portal, plan_id, plan_name, folder, metadata=metadata,
                             schedules=SchedulesClient(portal.account), groups=GroupsClient(portal.account))
    n_media = sum(len(a.get("media", [])) for a in doc["applets"])
    print(f"Saved {folder / 'plan.json'}: {len(doc['applets'])} applets, {n_media} media files")
    if doc["requires"]["dataSources"]:
        print(f"Data sources used: {', '.join(doc['requires']['dataSources'])}")
    if doc["requires"]["dataSourcesNeeded"]:
        print(f"Of these, not set by the plan itself (must exist in a target account): "
              f"{', '.join(doc['requires']['dataSourcesNeeded'])}")
    if any(a.get("type") == "DataRetriever" for a in doc["applets"]):
        print("NOTE: Data Connector definitions are exported as-is and may contain credentials. Keep exports private.")
    for applet, warning in textcheck.plan_warnings(doc):
        print(f"WARNING: {f'{applet!r}: ' if applet else ''}{warning}: {textcheck.ADVICE}")
    return folder, plan_id


def _import(portal: PortalClient, source: Path, plan_id: str, plan_name: str, args: argparse.Namespace) -> None:
    dry_run = args.dry_run
    diffs = importer.import_plan(portal, source, plan_id, plan_name, dry_run=dry_run,
                                 skip_unsupported=args.skip_unsupported,
                                 require_data_sources=args.require_data_sources,
                                 skills=SkillsClient(portal.account),
                                 groups=GroupsClient(portal.account),
                                 schedules=SchedulesClient(portal.account))
    if dry_run:
        print("Dry run: nothing was changed.")
    elif diffs:
        print("WARNING: the copy differs from the source:")
        for d in diffs:
            print(f"  {d}")
        raise PortalError(f"{len(diffs)} differences after import; check the plan in the Architect")
    else:
        print(f"Imported into '{plan_name}' ({portal.account.name}); the copy matches the source.")


def cmd_export_plan(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    _export(portal, api, args.plan, args.out)


def cmd_import_plan(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    plan_id, plan_name = poc.resolve_plan(args.target, portal, api)
    _import(portal, Path(args.source), plan_id, plan_name, args)


def cmd_copy_plan(args: argparse.Namespace) -> None:
    to_account = args.to_account or args.from_account
    # Resolve the target before exporting, so a wrong name or session fails fast.
    target, target_api = _portal(args, to_account)
    target_id, target_name = poc.resolve_plan(args.target, target, target_api)
    source, source_api = _portal(args, args.from_account)
    folder, source_id = _export(source, source_api, args.plan, args.out)
    if to_account == args.from_account and source_id == target_id:
        raise PortalError("Source and target are the same plan")
    print()
    _import(target, folder, target_id, target_name, args)


def cmd_compare_plans(args: argparse.Namespace) -> None:
    to_account = args.to_account or args.from_account
    source, source_api = _portal(args, args.from_account)
    target, target_api = _portal(args, to_account)
    source_id, source_name = poc.resolve_plan(args.plan, source, source_api)
    target_id, target_name = poc.resolve_plan(args.target, target, target_api)
    if to_account == args.from_account and source_id == target_id:
        raise PortalError("Source and target are the same plan")
    print(f"Comparing '{source_name}' ({args.from_account}) with '{target_name}' ({to_account})")
    report = compare.compare_plans(
        source, source_id, source_name, target, target_id, target_name,
        _plan_metadata(source, source_api, source_id), _plan_metadata(target, target_api, target_id),
    )
    print(compare.format_report(report))
    found = len(report["differences"]) + len(report["problems"])
    if found:
        raise PortalError(f"{found} differences or problems found")


def cmd_compare_exports(args: argparse.Namespace) -> None:
    print(f"Comparing saved exports {args.source} and {args.target}")
    report = compare.compare_exports(Path(args.source), Path(args.target))
    print(compare.format_report(report))
    found = len(report["differences"]) + len(report["problems"])
    if found:
        raise PortalError(f"{found} differences or problems found")


def cmd_session(args: argparse.Namespace) -> None:
    account = load_account(args.account, Path(args.config))
    signed_in = PortalClient(account).signed_in_account()
    check_portal_account(account, signed_in)
    print(f"Portal session for '{account.name}' is valid: logged in to '{signed_in}'.")


def cmd_get(args: argparse.Namespace) -> None:
    _print_json(_client(args).get(args.path))


def cmd_visio_inspect(args: argparse.Namespace) -> None:
    """Show how vccflow reads a Visio design: per page, its applets, connections and detail boxes."""
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(f"{path} not found")
    pages = visio.read_pages(path)
    if args.page:
        pages = [p for p in pages if p.name == args.page]
        if not pages:
            raise ConfigError(f"No page '{args.page}' in {path}")
    for page in pages:
        applets, notes = visio.page_applets(page)
        print(f"=== page '{page.name}': {len(applets)} applets")
        for a in sorted(applets, key=lambda x: (x.type, x.name.lower())):
            print(f"  [{a.type}] {a.name}" + (f"  (jumps to '{a.core_target}')" if a.core_target else ""))
            for label, target in a.next:
                print(f"      --{label or ''}--> {target}")
            for d in a.details:
                d = d.replace("\n", " / ")
                print(f"      | {d[:args.width]}{'…' if len(d) > args.width else ''}")
        for n in notes:
            print(f"  NOTE: {n}")


def cmd_visio_preview(args: argparse.Namespace) -> None:
    """A rough PNG of a Visio page, to check a drawing where Visio is not installed."""
    from vccflow import visio_preview  # Pillow only when needed
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(f"{path} not found")
    crop = None
    if args.crop:
        try:
            crop = tuple(float(v) for v in args.crop.split(","))
        except ValueError:
            crop = ()
        if len(crop) != 4:
            raise ConfigError("--crop takes left,top,right,bottom in inches, e.g. 10,20,30,35")
    out = Path(args.out) if args.out else path.with_name(f"{path.stem} - {args.page or 'page 1'}.png")
    try:
        name, (w, h) = visio_preview.render(path, out, args.page, args.dpi, crop)
    except ValueError as e:
        raise ConfigError(str(e))
    print(f"Page '{name}' -> {out} ({w} x {h} px). An approximation: open the file in Visio for the real look.")


def _account_names(args: argparse.Namespace) -> dict[str, str] | None:
    """The account's data source names (key -> friendly), read-only, to read a design's friendly names and
    Salesforce labels as the account names them; None (with a warning) without an account or when unreadable."""
    if not getattr(args, "account", None):
        return None
    try:
        names = PortalClient(load_account(args.account, Path(args.config))).data_source_names()
    except (PortalError, MissingPortalAccount) as e:
        print(f"WARNING: the data source names of '{args.account}' could not be read ({e}): the design's labels are "
              "read by the built-in rules")
        return None
    if names:
        print(f"Data source names of '{args.account}': {len(names)} (friendly names and Salesforce labels are read "
              "as the account names them)")
    return names


def _design(args: argparse.Namespace, names: dict[str, str] | None = None) -> "visio_plan.Design":
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(f"{path} not found")
    pages = [p for p in visio.read_pages(path) if p.name == args.page]
    if not pages:
        raise ConfigError(f"No page '{args.page}' in {path}")
    applets, notes = visio.page_applets(pages[0])
    return visio_plan.convert(pages[0], applets, notes, names)


def _write_design(design: "visio_plan.Design", out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(design.doc, indent=2, ensure_ascii=False), encoding="utf-8")
    rest = {"page": design.page, "plan": design.plan_name, "properties": design.properties, "skills": design.skills,
            "groups": design.groups, "numbers": design.numbers, "todo": design.todo, "notes": design.notes}
    (out / "design.json").write_text(json.dumps(rest, indent=2, ensure_ascii=False), encoding="utf-8")


def _check_library(design: "visio_plan.Design", account) -> None:
    """Warn about the audio files the plan names that the account's Library Manager lacks."""
    from vccflow.audio_library import AudioLibraryClient, AudioLibraryError
    try:
        files = AudioLibraryClient(account).paths()
    except AudioLibraryError as e:
        design.todo.append(f"the Library Manager cannot be read ({e}): the audio files are not checked")
        return
    visio_plan.check_audio_library(design, files)


def _copy_media(design: "visio_plan.Design", media: Path, out: Path) -> None:
    """The ACD audio of the media folder (visio_plan.use_media_folder), copied next to plan.json."""
    for target, source in visio_plan.use_media_folder(design, media):
        (out / target).parent.mkdir(parents=True, exist_ok=True)
        (out / target).write_bytes(source.read_bytes())


def _print_design(design: "visio_plan.Design") -> None:
    types: dict[str, int] = {}
    for a in design.doc["applets"]:
        types[a["kind"]] = types.get(a["kind"], 0) + 1
    print(f"Interaction Plan '{design.plan_name}' from page '{design.page}': "
          f"{importer.count(len(design.doc['applets']), 'applet')} ("
          + ", ".join(f"{n} {k}" for k, n in sorted(types.items())) + ")")
    print(f"  initial applet: {design.doc['plan'].get('initialApplet')}")
    print("  plan data sources: " + (", ".join(f"{k} = {v}" for k, v in design.properties.items()) or "none"))
    print(f"  reporting group: {design.reporting_group}")
    print("  skills: " + (", ".join(design.skills) or "none listed"))
    print("  groups: " + ", ".join(f"{g['groupName']} ({g['groupDisplayId']})" for g in design.groups))
    print("  schedules: " + ", ".join(s["name"] for s in design.doc["requires"]["schedules"]))
    for n in design.numbers:
        props = ", ".join(f"{k} = {v}" for k, v in n["properties"].items())
        print(f"  number +{n['address']} ({n['account'] or '?'} account): {props}")


def _print_design_lists(design: "visio_plan.Design") -> None:
    if design.notes:
        print(f"\nHow the design was read ({importer.count(len(design.notes), 'note')}):")
        for n in design.notes:
            print(f"  NOTE: {n}")
    if design.todo:
        print(f"\nNot set: {importer.count(len(design.todo), 'setting')} the design does not give (set them in the portal):")
        for t in design.todo:
            print(f"  WARNING: {t}")


def cmd_visio_to_plan(args: argparse.Namespace) -> None:
    """Convert a design page into plan.json (for import-plan) and design.json (offline; with --account, its data
    source names are read, read-only)."""
    design = _design(args, _account_names(args))
    out = Path(args.out) if args.out else Path("exports") / "visio" / design.plan_name
    _copy_media(design, Path(args.media), out)
    _write_design(design, out)
    _print_design(design)
    _print_design_lists(design)
    print(f"\nSaved {out / 'plan.json'} and {out / 'design.json'}")


def cmd_visio_import(args: argparse.Namespace) -> None:
    """Create (or complete) an Interaction Plan from a Visio design page in an account."""
    from vccflow.plan_admin import PlanAdmin, merge_properties

    design = _design(args, _account_names(args))
    account = load_account(args.account, Path(args.config))
    portal = PortalClient(account)
    admin = PlanAdmin(account)
    created: list[str] = []
    plans = admin.list_plans()
    visio_plan.match_core_plans(design, [p["name"] for p in plans])
    if args.leave_out_salesforce:
        for a in design.doc["applets"]:
            if a["type"] == "DataRetriever" and a["settings"].get("DataProvider") == "Salesforce":
                a["type"] = "LeftOutSalesforce"
                design.todo.append(f"'{a['name']}': Salesforce Data Connector left out (--leave-out-salesforce)")
    out = Path(args.out) if args.out else Path("exports") / account.name / "visio" / design.plan_name
    if any(a["type"] == "ACD" for a in design.doc["applets"]):
        music = portal.download_recording(visio_plan.DEFAULT_MUSIC)
        (out / "media").mkdir(parents=True, exist_ok=True)
        (out / "media" / "Easylife.wav").write_bytes(music)
        visio_plan.use_default_music(design, music)
    _copy_media(design, Path(args.media), out)
    _check_library(design, account)
    _write_design(design, out)
    _print_design(design)
    print()
    dry = args.dry_run
    # 1. The plan and its data sources.
    plan = next((p for p in plans if p.get("name") == design.plan_name), None)
    if args.numbers_only:  # only the phone numbers: destinations' data sources and mappings
        if plan is None:
            raise PortalError(f"Interaction Plan '{design.plan_name}' does not exist in '{account.name}'")
        _visio_numbers(admin, design, plan, account, dry, not args.skip_mapping)
        _print_design_lists(design)
        if dry:
            print("\nDry run: nothing was changed.")
        return
    if plan is None:
        what = ", ".join(f"{k} = {v}" for k, v in design.properties.items()) or "no data sources"
        if dry:
            print(f"Interaction Plan '{design.plan_name}' does not exist in '{account.name}': it would be created "
                  f"({what})")
        else:
            plan = admin.create_plan(design.plan_name, design.properties, reporting_group=design.reporting_group)
            created.append(f"Interaction Plan '{design.plan_name}' ({what}; reporting group {design.reporting_group!r})")
            print(f"NEW INTERACTION PLAN: '{design.plan_name}' is created in '{account.name}' ({what}; reporting group "
                  f"{design.reporting_group!r})")
    else:
        props, changes = merge_properties(plan.get("interactionProperties"), design.properties)
        changes = [f"data source {c}" for c in changes]
        update = {"interactionProperties": props} if changes else {}
        if design.reporting_group and plan.get("reportingGroup") != design.reporting_group:
            changes.append(f"reporting group changed from {plan.get('reportingGroup')!r} to {design.reporting_group!r}")
            update["reportingGroup"] = design.reporting_group
        if update and not dry:
            plan = admin.update_plan(plan, **update)
        for c in changes:
            print(f"Plan '{design.plan_name}': {c}" + (" (dry run: not saved)" if dry else ""))
        if not changes:
            print(f"Interaction Plan '{design.plan_name}' exists with the design's data sources and reporting group")
    # 2. The skills the design lists (dynamic skills name them through data sources: import-plan cannot
    # see them).
    if design.skills:
        skills_api = SkillsClient(account)
        have = {s.lower() for s in skills_api.names()}
        missing = [s for s in design.skills if s.lower() not in have]
        for s in missing:
            if dry:
                print(f"Skill '{s}' does not exist in '{account.name}': it would be created")
            else:
                skills_api.create(s)
                created.append(f"skill '{s}'")
                print(f"NEW SKILL: '{s}' is created in '{account.name}'")
    # 3. The applets, with the groups and schedule they need (import-plan creates and reports them).
    if plan is None:
        print("\nDry run: the plan does not exist yet, so its applets are not checked against it.")
        _visio_missing(account, design)
    else:
        lines: list[str] = []

        def log(m: str) -> None:
            lines.append(m)
            print(m)
        diffs = importer.import_plan(portal, out, plan["id"], design.plan_name, dry_run=dry,
                                     skip_unsupported=args.leave_out_salesforce, log=log,
                                     skills=SkillsClient(account), groups=GroupsClient(account),
                                     schedules=SchedulesClient(account))
        created += [m.strip()[len("NEW "):] for m in lines if m.strip().startswith("NEW ") and not dry]
        if diffs:
            print("WARNING: the plan read back differs from the design's plan.json:")
            for d in diffs:
                print(f"  {d}")
    # 4. The phone numbers: destinations and mappings.
    _visio_numbers(admin, design, plan, account, dry, not args.skip_mapping)
    _print_design_lists(design)
    if created:
        print(f"\nCreated in '{account.name}':")
        for c in created:
            print(f"  {c}")
    print("\nDry run: nothing was changed." if dry else f"\nSaved the converted plan in {out}")


def _visio_missing(account, design: "visio_plan.Design") -> None:
    """On a dry run without the plan: which groups and schedules the import would create."""
    groups = {(g["groupDisplayId"], g["groupName"]) for g in GroupsClient(account).list()}
    names = {g[1] for g in groups}
    for g in design.groups:
        if (g["groupDisplayId"], g["groupName"]) not in groups:
            how = "exists with another ID" if g["groupName"] in names else "would be created"
            print(f"Group '{g['groupName']}' ({g['groupDisplayId']}) {how}")
    have = {s["name"] for s in SchedulesClient(account).list()}
    for s in design.doc["requires"]["schedules"]:
        if s["name"] not in have:
            print(f"Schedule '{s['name']}' would be created ({', '.join(s['targets'])})")


def _visio_numbers(admin, design: "visio_plan.Design", plan: dict | None, account, dry: bool,
                   map_numbers: bool = True) -> None:
    """The design's phone numbers: they must be PSTN destinations of the account. Their data sources are set
    on the destination where the plan does not already set the same value (user, 2026-11-30). Unless
    map_numbers is off (--skip-mapping), one mapping named after the plan takes the numbers (by default, user
    2026-11-30; see plan_admin.plan_mappings)."""
    from vccflow.plan_admin import merge_properties, plan_mappings

    if not design.numbers:
        return
    pstn = {d.get("address"): d for d in admin.list_destinations("pstn")}
    mapped = {}
    for m in admin.list_mappings():
        for c in ((m.get("rules") or {}).get("toAddress") or {}).get("channelAddresses") or []:
            mapped.setdefault(c.get("address"), []).append(m.get("name"))
    for n in design.numbers:
        number = f"+{n['address']} ({n['account'] or '?'} account)"
        dest = pstn.get(n["address"])
        if dest is None:
            design.todo.append(f"number {number} is not a PSTN destination of '{account.name}': its data sources "
                               f"({', '.join(f'{k} = {v}' for k, v in n['properties'].items())}) and its mapping "
                               "are not set")
            continue
        wanted = {k: v for k, v in n["properties"].items() if design.properties.get(k) != v}
        props, changes = merge_properties(dest.get("interactionProperties"), wanted)
        changes = [f"data source {c}" for c in changes]
        # The name in brackets next to the number is the destination's name (user, 2026-12-01).
        if n["label"] and n["label"] != dest.get("name"):
            changes.insert(0, f"name changed from {dest.get('name')!r} to {n['label']!r}")
            dest = {**dest, "name": n["label"]}
        if changes and not dry:
            admin.update_destination(dest, props)
        for c in changes:
            print(f"Destination {number}: {c}" + (" (dry run: not saved)" if dry else ""))
        if not map_numbers:
            design.todo.append(f"destination {number} is mapped to {', '.join(mapped.get(n['address']) or ['nothing'])}: "
                               f"map it to '{design.plan_name}' (not mapped: --skip-mapping)")
    there = [n["address"] for n in design.numbers if n["address"] in pstn]
    if not map_numbers or not there:
        return
    if plan is None:
        print(f"Mapping: numbers {', '.join('+' + a for a in there)} would be mapped to '{design.plan_name}'")
        return
    mappings = admin.list_mappings()
    actions, notes = plan_mappings(there, mappings, plan["id"], design.plan_name)
    for note in notes:
        print(f"Mapping: {note}")
    if not actions:
        print(f"Mapping: the design's numbers go to '{design.plan_name}'")
    verb = "would be" if dry else "is"
    for act in actions:
        numbers = ", ".join("+" + a for a in act["addresses"])
        m = act.get("mapping")
        if act["op"] == "create":
            if not dry:
                admin.create_mapping(act["name"], plan["id"], [("Pstn", a) for a in act["addresses"]],
                                     description=f"From the Visio design, page '{design.page}'")
            print(f"NEW MAPPING: '{act['name']}' {verb} created in '{account.name}': {numbers} -> '{design.plan_name}'")
        elif act["op"] == "add":
            if not dry:
                admin.set_mapping_numbers(m, _mapping_numbers(m) + act["addresses"])
            print(f"Mapping '{m['name']}' (to '{design.plan_name}'): {numbers} {'would be' if dry else 'are'} added")
        elif act["op"] == "repoint":
            changes = {"interactionPlan": plan["id"]}
            if act["addresses"]:
                to = dict((m.get("rules") or {}).get("toAddress") or {"type": "List"})
                to["channelAddresses"] = list(to.get("channelAddresses") or []) + [
                    {"channelType": "Pstn", "address": a} for a in act["addresses"]]
                changes["rules"] = {"toAddress": to, "fromAddress": (m.get("rules") or {}).get("fromAddress")}
            if not dry:
                admin.update_mapping(m, **changes)
            all_numbers = ", ".join("+" + a for a in _mapping_numbers(m))
            print(f"Mapping '{m['name']}' {verb} pointed at '{design.plan_name}': all its numbers ({all_numbers}) belong "
                  "to it" + (f"; {numbers} {'would be' if dry else 'are'} added" if act["addresses"] else ""))
        elif act["op"] == "remove":
            if not dry:
                admin.set_mapping_numbers(m, [a for a in _mapping_numbers(m) if a not in act["addresses"]])
            print(f"Mapping '{m['name']}' (to another plan): {numbers} {'would be' if dry else 'are'} taken out, "
                  f"now mapped to '{design.plan_name}'")
        else:
            if not dry:
                admin.delete_mapping(m)
            print(f"Mapping '{m['name']}' (to another plan) {verb} deleted: its only numbers, {numbers}, are now "
                  f"mapped to '{design.plan_name}'")


def _mapping_numbers(mapping: dict) -> list[str]:
    to = (mapping.get("rules") or {}).get("toAddress") or {}
    return [c.get("address") for c in to.get("channelAddresses") or [] if c.get("channelType") == "Pstn"]


def cmd_plan_to_visio(args: argparse.Namespace) -> None:
    """Draw an Interaction Plan as a Visio page (the reverse of visio-import), read-only on VCC."""
    from vccflow import visio_write
    from vccflow.plan_admin import PlanAdmin
    portal, api = _portal(args)
    plan_id, plan_name = poc.resolve_plan(args.plan, portal, api)
    folder = Path(args.export) if args.export else None
    if folder is None:
        folder, _ = _export(portal, api, plan_id, None)
    doc = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    account = portal.account
    admin = PlanAdmin(account)
    meta = next((p for p in admin.list_plans() if p.get("id") == plan_id), {})
    pstn = {d.get("address"): d for d in admin.list_destinations("pstn")}
    numbers = []
    for m in admin.list_mappings():
        if m.get("interactionPlan") != plan_id:
            continue
        for c in ((m.get("rules") or {}).get("toAddress") or {}).get("channelAddresses") or []:
            if c.get("channelType") == "Pstn" and c.get("address") not in {n["address"] for n in numbers}:
                dest = pstn.get(c["address"], {})
                numbers.append({"address": c["address"], "name": dest.get("name"),
                                "properties": {p["key"]: p["value"] for p in dest.get("interactionProperties") or []}})
    kind = "PROD" if "prod" in account.name.lower() else "TEST"
    page = args.page or plan_name
    drawing = visio_write.draw(doc, meta, numbers, kind, page)
    template = Path(args.template)
    if args.add_to:
        base, out = Path(args.add_to), Path(args.out or args.add_to)
    else:
        base, out = template, Path(args.out) if args.out else Path("exports") / account.name / "visio" / f"{plan_name}.vsdx"
    if not base.exists():
        raise ConfigError(f"{base} not found")
    visio_write.write(drawing, base, out, add_page=bool(args.add_to))
    print(f"Drew '{plan_name}' ({len(doc['applets'])} applets, {len(drawing.links)} connectors) on page '{page}' of {out}")
    if drawing.gaps:
        print(f"\nNot in the drawing: {importer.count(len(drawing.gaps), 'item')} (the conventions do not hold them):")
        for g in drawing.gaps:
            print(f"  WARNING: {g}")
    diffs = visio_write.round_trip(doc, out, page)
    print(f"\nRead back as visio-import would: {importer.count(len(diffs), 'difference')} from the plan"
          + (":" if diffs else ""))
    for x in diffs:
        print(f"  {x}")
    print("\nThe layout is automatic: move the shapes as you like; connectors stay glued.")


def cmd_uat_tests(args: argparse.Namespace) -> None:
    """Excel UAT test sheet from a design page and its plan (read-only on VCC)."""
    from vccflow import uat_tests
    path = Path(args.file)
    if not path.exists():
        raise ConfigError(f"{path} not found")
    doc = None
    if args.export:
        doc = json.loads((Path(args.export) / "plan.json").read_text(encoding="utf-8"))
    elif args.account:
        plan = args.plan
        if not plan:
            pages = [p for p in visio.read_pages(path) if p.name == args.page]
            if not pages:
                raise ConfigError(f"No page '{args.page}' in {path}")
            plan = _design(args).plan_name
        portal, api = _portal(args)
        folder, _ = _export(portal, api, plan, None)
        doc = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    settings = uat_tests.load_settings([Path(x) for x in args.settings or []])
    try:
        src = uat_tests.load(path, args.page, doc, settings, _account_names(args))
    except ValueError as e:
        raise ConfigError(str(e)) from e
    name = (doc or src.design.doc)["plan"].get("name") or src.design.plan_name
    out = Path(args.out) if args.out else Path("exports") / "uat" / f"{name} UAT TestSheet.xlsx"
    builder = uat_tests.Builder(src)
    builder.build()
    r = uat_tests.write(builder, out)
    print(f"Saved {out}: {r['cases']} test cases, {r['steps']} steps, from "
          + (src.live or "the design only (no plan exported: the design's settings)"))
    for sheet, n in r["sheets"].items():
        print(f"  {sheet}: {n}")
    print(f"Coverage: {r['connections']} connections and queue outcomes, "
          + ("all covered or explained." if not r["uncovered"] else f"{len(r['uncovered'])} not covered:"))
    for a, k in r["uncovered"]:
        print(f"  WARNING: '{a}' {k}")
    print(f"Open questions: {r['questions']}; IVR flow pictures: {r['pictures']}")


def cmd_har(args: argparse.Namespace) -> None:
    har_path = Path(args.file)
    if not har_path.exists():
        raise ConfigError(f"{har_path} not found")
    clean_path, bodies_dir, calls, leftovers, n_bodies = har.process(har_path, keep_static=args.keep_static)
    print(har.format_summary(calls))
    print(f"\nSanitized HAR: {clean_path}")
    print(f"Bodies ({n_bodies} files): {bodies_dir}")
    if leftovers:
        print("\nWARNING: possible secrets still present, check before sharing:", file=sys.stderr)
        for s in leftovers:
            print(f"  {s}", file=sys.stderr)


def cmd_login(args: argparse.Namespace) -> None:
    from vccflow.portal_login import login_and_check

    # The one command that works without portal_account: it is how the name is found out.
    account = load_account(args.account, Path(args.config), require_portal_account=False)
    signed_in, path = login_and_check(account, args.browser)
    print(f"You have been logged in to '{signed_in}'. Session saved to {path}")


def cmd_ui(args: argparse.Namespace) -> int:
    """The desktop app. PySide6 is an optional dependency, needed only here."""
    try:
        from vccflow.ui.window import run
    except ModuleNotFoundError as e:
        if not (e.name or "").startswith(("PySide6", "shiboken6")):
            raise
        raise ConfigError('The desktop app needs PySide6. Install it with: pip install -e ".[ui]"') from e
    return run(Path(args.config))


def cmd_applets(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    plan_id, _ = poc.resolve_plan(args.plan, portal, api)
    _print_json(portal.list_applets(plan_id))


def cmd_applet(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    plan_id, _ = poc.resolve_plan(args.plan, portal, api)
    state = portal.get_applet_state(plan_id, portal.find_applet(plan_id, args.name))
    _print_json(state["appletProperties"])


def cmd_initial_applet(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    plan_id, plan_name = poc.resolve_plan(args.plan, portal, api)
    if args.set:
        portal.find_applet(plan_id, args.set)  # fail early on a typo
        portal.set_initial_applet(plan_id, args.set)
    current = portal.get_initial_applet(plan_id)
    if args.set and current != args.set:
        raise PortalError(f"Initial applet is still '{current}' after setting '{args.set}'")
    print(f"{plan_name}: initial applet {current!r}" if current else f"{plan_name}: no initial applet set")


def cmd_poc_announcer(args: argparse.Namespace) -> None:
    portal, api = _portal(args)
    plan_id, plan_name = poc.resolve_plan(args.plan, portal, api)
    print(f"Plan: {plan_name} ({plan_id}) in account '{args.account}'")
    poc.run_announcer_poc(portal, plan_id, args.name, args.text, voice=args.voice, keep=args.keep)
    print("POC passed.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vccflow", description=__doc__)
    parser.add_argument("--config", default="accounts.toml", help="accounts file (default: accounts.toml)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("accounts", help="list configured accounts").set_defaults(func=cmd_accounts)

    def with_account(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--account", "-a", required=True, help="account name from accounts.toml")
        return p

    p = with_account(sub.add_parser("list-plans", help="list interaction plans"))
    p.add_argument("--source", choices=("manager", "ipm", "portal"), default="manager",
                   help="manager: Interaction Manager API (default, richest); ipm: public IPM API; portal: plan page")
    p.add_argument("--archived", action="store_true", help="include archived plans (manager source)")
    p.set_defaults(func=cmd_list_plans)
    with_account(sub.add_parser("list-mappings", help="list mappings (address -> plan, with rules)")).set_defaults(
        func=cmd_list_mappings)
    with_account(sub.add_parser("list-callback-numbers", help="list callback numbers (API; admin:read)")).set_defaults(
        func=cmd_list_callback_numbers)
    p = with_account(sub.add_parser("export-callback-numbers", help="callback numbers as the bulk-rename CSV"))
    p.add_argument("--out", help="file to write (default: print it)")
    p.set_defaults(func=cmd_export_callback_numbers)
    p = with_account(sub.add_parser("rename-callback-numbers", help="rename callback numbers in bulk from a CSV (writes)"))
    p.add_argument("csv", help="CSV from export-callback-numbers with NewName filled in")
    p.add_argument("--dry-run", action="store_true", help="show the renames without sending them")
    p.set_defaults(func=cmd_rename_callback_numbers)
    p = with_account(sub.add_parser("list-data-sources", aliases=["list-datasources"],
                                    help="list the account's data source names (portal)"))
    p.add_argument("--like", action="append", help="only names containing this text, not case-sensitive (repeatable)")
    p.add_argument("--plan", help="plan ID to read the list from first (default: the first plan with a suitable applet)")
    p.set_defaults(func=cmd_list_data_sources)
    p = with_account(sub.add_parser("list-custom-configurations", aliases=["list-custom-configs"],
                                    help="list the account's Custom Configuration names, without values (portal)"))
    p.add_argument("--like", action="append", help="only names containing this text, not case-sensitive (repeatable)")
    p.add_argument("--plan", help="plan ID to read the list from first (default: the first plan with a Data Connector)")
    p.set_defaults(func=cmd_list_custom_configurations)
    p = with_account(sub.add_parser("rename-callback-number", help="rename one callback number entry (writes)"))
    p.add_argument("number", help="the entry's ID, its current name, or its number (if it has one entry only)")
    p.add_argument("name", help="new name, up to 50 characters")
    p.set_defaults(func=cmd_rename_callback_number)
    p = with_account(sub.add_parser("list-skills", help="list the account's skills (User Admin API; users:read)"))
    p.set_defaults(func=cmd_list_skills)
    p = with_account(sub.add_parser("list-schedules", help="list schedules in full (API; admin:read)"))
    p.add_argument("--summary", action="store_true", help="one line per schedule")
    p.set_defaults(func=cmd_list_schedules)
    p = sub.add_parser("copy-schedule", help="copy a schedule to another account, or clone it under another name (writes)")
    p.add_argument("schedule", help="schedule name or ID")
    p.add_argument("--from", dest="source_account", required=True, help="account to copy from")
    p.add_argument("--to", help="account to copy to (default: the same account)")
    p.add_argument("--name", help="name of the copy (default: the same; required within one account)")
    p.add_argument("--dry-run", action="store_true", help="check and show what would be copied, without writing")
    p.set_defaults(func=cmd_copy_schedule)
    p = with_account(sub.add_parser("delete-schedule", help="delete one schedule by exact name or ID (writes)"))
    p.add_argument("schedule", help="exact schedule name or ID")
    p.add_argument("--dry-run", action="store_true", help="show what would be deleted")
    p.set_defaults(func=cmd_delete_schedule)
    p = sub.add_parser("compare-schedules", help="compare two schedules, in one account or two (read-only)")
    p.add_argument("schedule", help="schedule name or ID")
    p.add_argument("--from", dest="source_account", required=True, help="account of the first schedule")
    p.add_argument("--to", help="account of the second (default: the same)")
    p.add_argument("--other", help="name or ID of the second (default: the same name)")
    p.set_defaults(func=cmd_compare_schedules)
    p = with_account(sub.add_parser("list-destinations", help="list destinations (addresses) per channel"))
    p.add_argument("--channel", action="append", choices=manager.CHANNELS, help="only this channel (repeatable)")
    p.add_argument("--source", choices=("media-channels", "manager"), default="media-channels",
                   help="media-channels: Media Channels API (default, scope admin:read); "
                        "manager: Interaction Manager API (falls back to the portal login)")
    p.set_defaults(func=cmd_list_destinations)

    p = with_account(sub.add_parser("export-plan", help="export a plan with all applets and audio files (portal)"))
    p.add_argument("plan", help="plan ID or name")
    p.add_argument("--out", help="output folder (default: exports/<account>/plans/<plan name>)")
    p.set_defaults(func=cmd_export_plan)

    p = with_account(sub.add_parser("import-plan", help="copy an exported plan into an existing plan (portal, writes)"))
    p.add_argument("source", help="export folder with plan.json, e.g. \"exports/JPlana/plans/DISH Web Services\"")
    p.add_argument("target", help="target plan ID or name (in --account)")
    p.add_argument("--dry-run", action="store_true", help="only run the checks")
    p.add_argument("--skip-unsupported", action="store_true",
                   help="leave out applets that cannot be imported yet; connections to them stay unset")
    p.add_argument("--require-data-sources", action="store_true",
                   help="stop before writing if the target account lacks data sources the plan reads "
                        "(default: warn and import anyway)")
    p.set_defaults(func=cmd_import_plan)

    p = sub.add_parser("copy-plan", help="export a plan and import it into another plan (portal, writes)")
    p.add_argument("plan", help="source plan ID or name")
    p.add_argument("target", help="target plan ID or name; it must exist")
    p.add_argument("--from", dest="from_account", required=True, help="source account from accounts.toml")
    p.add_argument("--to", dest="to_account", help="target account (default: the --from account)")
    p.add_argument("--out", help="export folder (default: exports/<from account>/plans/<plan name>)")
    p.add_argument("--dry-run", action="store_true", help="export, then only run the import checks")
    p.add_argument("--skip-unsupported", action="store_true",
                   help="leave out applets that cannot be imported yet; connections to them stay unset")
    p.add_argument("--require-data-sources", action="store_true",
                   help="stop before writing if the target account lacks data sources the plan reads "
                        "(default: warn and import anyway)")
    p.set_defaults(func=cmd_copy_plan)

    p = sub.add_parser("compare-plans", help="compare two plans, also across accounts (portal, read-only)")
    p.add_argument("plan", help="source plan ID or name")
    p.add_argument("target", help="target plan ID or name")
    p.add_argument("--from", dest="from_account", required=True, help="source account from accounts.toml")
    p.add_argument("--to", dest="to_account", help="target account (default: the --from account)")
    p.set_defaults(func=cmd_compare_plans)

    p = sub.add_parser("compare-exports", help="compare two saved export folders (offline)")
    p.add_argument("source", help="export folder with plan.json")
    p.add_argument("target", help="export folder with plan.json")
    p.set_defaults(func=cmd_compare_exports)

    with_account(sub.add_parser("session", help="check that the account's portal login is still valid")).set_defaults(
        func=cmd_session)

    p = with_account(sub.add_parser("get", help="raw GET on any IPM path, for exploring the API"))
    p.add_argument("path", help="path under /ipm, e.g. mappings")
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("visio-inspect", help="show the applets a Visio design describes, per page (offline)")
    p.add_argument("file", help="a .vsdx file, e.g. \"exports/Visio-Viessmann/VCC Interaction Plan FR.vsdx\"")
    p.add_argument("--page", help="only this page")
    p.add_argument("--width", type=int, default=160, help="characters shown of each detail box (default 160)")
    p.set_defaults(func=cmd_visio_inspect)
    p = sub.add_parser("visio-preview", help="a rough PNG of a Visio page, without Visio (offline)")
    p.add_argument("file", help="a .vsdx file, e.g. one plan-to-visio wrote")
    p.add_argument("--page", help="the page (default: the first)")
    p.add_argument("--out", help="PNG to write (default: next to the file, \"<file> - <page>.png\")")
    p.add_argument("--dpi", type=int, default=60, help="pixels per inch (default 60; 100+ to read the text)")
    p.add_argument("--crop", help="only this part: left,top,right,bottom in inches from the page's top left")
    p.set_defaults(func=cmd_visio_preview)
    p = sub.add_parser("visio-to-plan", help="convert a Visio design page into plan.json for import-plan (offline)")
    p.add_argument("file", help="a .vsdx file")
    p.add_argument("--page", required=True, help="the page to convert")
    p.add_argument("--out", help="output folder (default: exports/visio/<plan name>)")
    p.add_argument("--media", default="Media", help="folder of Silence.wav and Ringing_<RoutingCountry>.wav (default: Media)")
    p.add_argument("--account", "-a", help="read this account's data source names (read-only) to resolve friendly "
                                           "names and Salesforce labels")
    p.set_defaults(func=cmd_visio_to_plan)
    p = with_account(sub.add_parser("visio-import", help="create an Interaction Plan from a Visio design page "
                                                         "(writes: plan, data sources, skills, groups, schedules)"))
    p.add_argument("file", help="a .vsdx file")
    p.add_argument("--page", required=True, help="the page to convert")
    p.add_argument("--dry-run", action="store_true", help="show what would be created, without writing")
    p.add_argument("--leave-out-salesforce", action="store_true",
                   help="leave out the Salesforce Data Connectors (accounts without Salesforce access)")
    p.add_argument("--media", default="Media", help="folder of Silence.wav and Ringing_<RoutingCountry>.wav (default: Media)")
    p.add_argument("--skip-mapping", action="store_true",
                   help="do not map the design's phone numbers to the plan (by default one new mapping takes them)")
    p.add_argument("--numbers-only", action="store_true",
                   help="only the phone numbers of an existing plan: destinations' data sources and mapping")
    p.add_argument("--out", help="folder for the converted plan (default: exports/<account>/visio/<plan name>)")
    p.set_defaults(func=cmd_visio_import)

    p = with_account(sub.add_parser("plan-to-visio", help="draw an Interaction Plan as a Visio page (read-only on VCC)"))
    p.add_argument("plan", help="plan ID or name")
    p.add_argument("--template", default="exports/Visio-Viessmann/VCC Interaction Plan FR.vsdx",
                   help="a design .vsdx whose stencils, styles and legend the new file takes (its pages are left out)")
    p.add_argument("--add-to", help="add the page to this existing .vsdx instead (refused if it has a page of that name)")
    p.add_argument("--page", help="page name (default: the plan's name)")
    p.add_argument("--out", help="file to write (default: exports/<account>/visio/<plan>.vsdx; with --add-to, that file)")
    p.add_argument("--export", help="draw from this export folder instead of exporting the plan now")
    p.set_defaults(func=cmd_plan_to_visio)

    p = sub.add_parser("uat-tests", help="Excel UAT test sheet from a Visio design page and its plan "
                                         "(read-only on VCC)")
    p.add_argument("file", help="a .vsdx file")
    p.add_argument("--page", required=True, help="the design page")
    p.add_argument("--account", "-a", help="export the plan from this account first (read-only); without it and "
                                           "--export, the design's own settings are used")
    p.add_argument("--plan", help="the plan's name in the account (default: the design's plan name)")
    p.add_argument("--export", help="use this export folder (export-plan) instead of exporting now")
    p.add_argument("--settings", action="append", help="settings file (TOML): texts not in the design, answers to "
                                                       "questions, test system access; may be repeated")
    p.add_argument("--out", help="the .xlsx to write (default: exports/uat/<plan> UAT TestSheet.xlsx)")
    p.set_defaults(func=cmd_uat_tests)

    p = sub.add_parser("har", help="sanitize a browser HAR recording and list its API calls (offline)")
    p.add_argument("file", help="HAR file, e.g. exports/HAR/architect.har")
    p.add_argument("--keep-static", action="store_true", help="keep scripts, styles, images and fonts")
    p.set_defaults(func=cmd_har)

    p = with_account(sub.add_parser("login", help="sign in to the portal in a browser and save the session"))
    p.add_argument("--browser", default="chrome", help="browser channel: chrome (default) or msedge")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("ui", help="open the desktop app: two accounts side by side (read-only on VCC)")
    p.set_defaults(func=cmd_ui)

    p = with_account(sub.add_parser("applets", help="list the applets of a plan (portal)"))
    p.add_argument("plan", help="plan ID, or plan name if the account has API credentials")
    p.set_defaults(func=cmd_applets)

    p = with_account(sub.add_parser("applet", help="show one applet's settings (portal)"))
    p.add_argument("plan", help="plan ID or name")
    p.add_argument("name", help="applet name")
    p.set_defaults(func=cmd_applet)

    p = with_account(sub.add_parser("initial-applet", help="show or set the applet a plan starts with (portal)"))
    p.add_argument("plan", help="plan ID or name")
    p.add_argument("--set", metavar="APPLET", help="set it to this applet (writes)")
    p.set_defaults(func=cmd_initial_applet)

    p = with_account(sub.add_parser("poc-announcer", help="create, verify and delete an Announcer (portal, writes)"))
    p.add_argument("plan", help="plan ID or name")
    p.add_argument("--name", default="ANN Claude POC", help="applet name")
    p.add_argument("--text", default="This is a test announcement created by vccflow.")
    p.add_argument("--voice", default="Amy")
    p.add_argument("--keep", action="store_true", help="keep the applet instead of deleting it")
    p.set_defaults(func=cmd_poc_announcer)

    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except MissingPortalAccount as e:
        print(f"error: {e}", file=sys.stderr)
        if remove_session(e.account):
            print(f"The saved login for '{e.account.name}' was removed.", file=sys.stderr)
        return 1
    except (ConfigError, AuthError, IpmError, ManagerError, MediaChannelsError, PortalError, CallbackNumbersError, SchedulesError, SkillsError, GroupsError, TimeoutError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
