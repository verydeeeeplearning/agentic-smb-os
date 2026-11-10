"""Command line entry for the SaaS control plane.

Usage (repo root, .venv-smb-agent):
  python -m saas.infrastructure.cli plan-closure --plan starter --country KR
  python -m saas.infrastructure.cli plan-tool-packs --plan growth --country KR
  python -m saas.infrastructure.cli build-template --plan starter --database smb_os_tpl_starter
  python -m saas.infrastructure.cli build-template --bundles platform.core --database smb_os_tpl_core
  python -m saas.infrastructure.cli package-validate --file customers/cafe1.json     (what the package installs; changes nothing)
  python -m saas.infrastructure.cli init-control
  python -m saas.infrastructure.cli provision --tenant cafe1 --plan starter --request-key <unique text>
  python -m saas.infrastructure.cli provision --package customers/cafe1.json --request-key <unique text>   (revision 1 of a package)
  python -m saas.infrastructure.cli package-apply --file customers/cafe1.json        (the next revision of the package of a tenant)
  python -m saas.infrastructure.cli package-show --tenant cafe1                      (every stored revision, oldest first)
  python -m saas.infrastructure.cli change-plan --tenant cafe1 --plan growth
  python -m saas.infrastructure.cli suspend|resume|rotate-keys|backup|show --tenant cafe1
  python -m saas.infrastructure.cli backup --tenant cafe1 --kind dump          (pg_dump of a tenant in service; the default is a snapshot of a suspended one)
  python -m saas.infrastructure.cli backups --tenant cafe1
  python -m saas.infrastructure.cli restore --tenant cafe1 [--as smb_os_bk_copy1] [--location cafe1/20261201093015] [--test]
  python -m saas.infrastructure.cli scheduled-backups [--interval-hours 24] [--verify]
  python -m saas.infrastructure.cli prune-backups [--dry-run] [--keep-last 7] [--keep-days 14] [--deleted-days 30]
  python -m saas.infrastructure.cli upgrade-cell [--module agentic_smb] [--tenants a,b] [--rehearse] [--max-failures 1] [--no-templates]
  python -m saas.infrastructure.cli monitor [--gateway-url http://127.0.0.1:8090] [--format json|prometheus]
  python -m saas.infrastructure.cli export-usage [--period 2026-11] [--format json|csv]
  python -m saas.infrastructure.cli delete --tenant cafe1 --confirm cafe1
  python -m saas.infrastructure.cli list
  python -m saas.infrastructure.cli leases
  python -m saas.infrastructure.cli model-usage --tenant cafe1 [--period 2026-11]
  python -m saas.infrastructure.cli set-model-budget --tenant cafe1 --micro-usd 2000000
  python -m saas.infrastructure.cli gateway [--host 127.0.0.1] [--port 8090]
  python -m saas.infrastructure.cli reveal-secret --tenant cafe1 --name admin_password

Exit codes: 0 done, 1 a database or Odoo process failed, 2 a rule refused the request, 3 secret not found,
4 the command ran and printed its result, but something in it needs an operator (a failed backup, an upgrade that had to
roll a tenant back, a critical alert), so a scheduler can raise an alarm on it.
Tenant commands print the tenant as JSON. They never print a secret; only reveal-secret does, and only the one asked for.
The gateway command serves model calls for the tenants until it is interrupted; it is the only process that reads the provider key.
"""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from saas.application.cell_health import prometheus_text
from saas.application.dtos import (BuildTemplateRequest, CellHealthRequest, ChangeModelBudgetRequest, ChangePackageRequest,
                                   ChangeTenantPlanRequest, DeleteTenantRequest, ExportUsageRequest, ModelUsageRequest,
                                   PackageClosureRequest, PlanClosureRequest, PlanToolPacksRequest, ProvisionPackageRequest,
                                   ProvisionTenantRequest, ProvisionTenantResult, PruneBackupsRequest, RestoreBackupRequest, ScheduledBackupRequest,
                                   TenantRequest, UpgradeCellRequest)
from saas.application.errors import ExternalSystemError
from saas.application.tenant_support import backup_view, load_tenant, to_view
from saas.application.usage_export import usage_csv
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.errors import DomainError
from saas.domain.monitoring import MonitorThresholds
from saas.domain.retention import RetentionPolicy
from saas.domain.upgrade import FAILURES, UpgradeOutcome
from saas.infrastructure.composition import ROOT, ControlPlane, ControlPlaneSettings

TENANT_COMMANDS = ('change-plan', 'suspend', 'resume', 'rotate-keys', 'backup', 'delete', 'show')
KINDS = {'snapshot': SNAPSHOT, 'dump': PG_DUMP}


def _comma_separated(text: str) -> tuple[str, ...]:
    return tuple(item for item in text.split(',') if item)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--control-database', default='smb_os_control')
    parser.add_argument('--pg-port', type=int, default=54329)
    parser.add_argument('--runtime-database', default='smb_os_runtime_dev')
    parser.add_argument('--backup-dir', type=Path, default=ControlPlaneSettings().backup_dir, help='where pg_dump backups are written and read')
    commands = parser.add_subparsers(dest='command', required=True)
    closure = commands.add_parser('plan-closure', help='print the modules a plan installs')
    closure.add_argument('--plan', required=True)
    closure.add_argument('--country', action='append', default=[], help='company country code, repeatable')
    packs = commands.add_parser('plan-tool-packs', help='print the tool packs a plan switches on')
    packs.add_argument('--plan', required=True)
    packs.add_argument('--country', action='append', default=[], help='company country code, repeatable')
    build = commands.add_parser('build-template', help='install a plan or a set of bundles into a new database and warm its assets')
    build.add_argument('--plan', default='')
    build.add_argument('--bundles', type=_comma_separated, default=(), help='comma separated bundle ids, instead of --plan')
    build.add_argument('--database', required=True)
    build.add_argument('--country', default='KR')
    build.add_argument('--allowed-prefix', default='smb_os_tpl_')
    build.add_argument('--http-port', type=int, default=8070)
    build.add_argument('--odoo-python', type=Path, default=ROOT / '.venv-smb' / 'Scripts' / 'python.exe')
    commands.add_parser('init-control', help='create the control-plane database and its tables if missing')
    provision = commands.add_parser('provision', help='create a tenant from a plan or from a package file (safe to repeat with the same key)')
    provision.add_argument('--tenant', help='needed with --plan; with --package it may be left out and must otherwise match the file')
    provision.add_argument('--plan')
    provision.add_argument('--package', type=Path, help='a package file (JSON) at revision 1, instead of --plan')
    provision.add_argument('--request-key', required=True, help='any text; the same key returns the same result')
    validate = commands.add_parser('package-validate', help='check a package file and print what it installs; changes nothing')
    validate.add_argument('--file', type=Path, required=True)
    validate.add_argument('--country', default='KR', help='company country to compute for; a tenant is always created with KR')
    apply = commands.add_parser('package-apply', help='move a tenant to the next revision of its package')
    apply.add_argument('--file', type=Path, required=True)
    show_package = commands.add_parser('package-show', help='the package revisions of a tenant, oldest first')
    show_package.add_argument('--tenant', required=True)
    for name in TENANT_COMMANDS:
        sub = commands.add_parser(name, help=f'{name} a tenant')
        sub.add_argument('--tenant', required=True)
        if name == 'change-plan':
            sub.add_argument('--plan', required=True)
        if name == 'delete':
            sub.add_argument('--confirm', required=True, help='must be the tenant id')
        if name == 'backup':
            sub.add_argument('--kind', choices=sorted(KINDS), default='snapshot',
                             help='snapshot: a clone in this cluster of a suspended tenant; dump: a pg_dump of a tenant in service')
    commands.add_parser('list', help='list every tenant')
    backups = commands.add_parser('backups', help='list the backups of a tenant, oldest first')
    backups.add_argument('--tenant', required=True)
    restore = commands.add_parser('restore', help='create a database from a backup and check it against the backup')
    restore.add_argument('--tenant', required=True)
    restore.add_argument('--location', help='the backup to restore; the newest of --kind when missing')
    restore.add_argument('--kind', choices=sorted(KINDS), default='dump')
    restore.add_argument('--as', dest='target', help='name of the new database; the tenant database name when that database is gone')
    restore.add_argument('--test', action='store_true', help='only prove that the backup restores: remove the copy afterwards')
    scheduled = commands.add_parser('scheduled-backups', help='take a pg_dump of every tenant in service whose newest dump is too old')
    scheduled.add_argument('--interval-hours', type=int, default=24)
    scheduled.add_argument('--verify', action='store_true', help='restore every new dump into a scratch database and compare it')
    prune = commands.add_parser('prune-backups', help='destroy the backups the retention policy no longer needs')
    prune.add_argument('--dry-run', action='store_true')
    prune.add_argument('--keep-last', type=int)
    prune.add_argument('--keep-days', type=int)
    prune.add_argument('--deleted-days', type=int, help='days the backups of a deleted tenant are kept')
    upgrade = commands.add_parser('upgrade-cell', help='update the Odoo modules of the templates and of every tenant of the cell')
    upgrade.add_argument('--module', action='append', default=[], help='an Odoo module to update, repeatable; the product modules when missing')
    upgrade.add_argument('--tenants', type=_comma_separated, default=(), help='comma separated tenant ids; every tenant when missing')
    upgrade.add_argument('--rehearse', action='store_true', help='update restored copies only; nothing real is changed')
    upgrade.add_argument('--max-failures', type=int, default=1, help='stop the rollout when this many tenants failed')
    upgrade.add_argument('--no-templates', action='store_true')
    monitor = commands.add_parser('monitor', help='the state of the cell and its alerts; exit code 4 when one is critical')
    monitor.add_argument('--gateway-url', help='check that the model gateway accepts connections at this address')
    monitor.add_argument('--period', help='YYYY-MM, the month whose model budget is read')
    monitor.add_argument('--format', choices=('json', 'prometheus'), default='json')
    monitor.add_argument('--provisioning-minutes', type=int)
    monitor.add_argument('--lease-grace-seconds', type=int)
    monitor.add_argument('--budget-warn-ratio', type=float)
    monitor.add_argument('--backup-max-age-hours', type=int)
    monitor.add_argument('--restore-check-max-age-days', type=int)
    export = commands.add_parser('export-usage', help='the model usage of every tenant for one month')
    export.add_argument('--period', help='YYYY-MM, the current month when missing')
    export.add_argument('--format', choices=('json', 'csv'), default='json')
    commands.add_parser('leases', help='list the worker leases (who serves which tenant workload)')
    usage = commands.add_parser('model-usage', help='show the model budget and use of a tenant for a month')
    usage.add_argument('--tenant', required=True)
    usage.add_argument('--period', help='YYYY-MM, the current month when missing')
    budget = commands.add_parser('set-model-budget', help='set the monthly model budget of a tenant, in micro USD')
    budget.add_argument('--tenant', required=True)
    budget.add_argument('--micro-usd', type=int, required=True)
    gateway = commands.add_parser('gateway', help='serve model calls for the tenants (reads the provider key)')
    gateway.add_argument('--host', default='127.0.0.1')
    gateway.add_argument('--port', type=int, default=8090)
    gateway.add_argument('--provider-url', default='https://api.openai.com/v1')
    gateway.add_argument('--key-file', type=Path, default=ROOT / '.local' / 'smb-os' / 'i3' / 'model.env')
    reveal = commands.add_parser('reveal-secret', help='print one stored secret of a tenant (the only command that does)')
    reveal.add_argument('--tenant', required=True)
    reveal.add_argument('--name', required=True, help='admin_password or service/<role>')
    return parser


def _settings(args) -> ControlPlaneSettings:
    options = dict(control_database=args.control_database, pg_port=args.pg_port, runtime_database=args.runtime_database,
                   backup_dir=args.backup_dir)
    if args.command == 'gateway':
        options.update(model_provider_url=args.provider_url, model_key_file=args.key_file)
    if args.command == 'build-template':
        options.update(template_prefix=args.allowed_prefix, http_port=args.http_port, odoo_python=args.odoo_python)
    if args.command == 'prune-backups':
        given = dict(keep_last=args.keep_last, keep_days=args.keep_days, deleted_tenant_days=args.deleted_days)
        options.update(retention=RetentionPolicy(**{name: value for name, value in given.items() if value is not None}))
    if args.command == 'monitor':
        given = dict(provisioning_minutes=args.provisioning_minutes, lease_grace_seconds=args.lease_grace_seconds,
                     budget_warn_ratio=args.budget_warn_ratio, backup_max_age_hours=args.backup_max_age_hours,
                     restore_check_max_age_days=args.restore_check_max_age_days)
        options.update(thresholds=MonitorThresholds(**{name: value for name, value in given.items() if value is not None}))
    return ControlPlaneSettings(**options)


def _run(args, plane):
    if args.command == 'plan-closure':
        return plane.compute_plan_closure.execute(PlanClosureRequest(args.plan, frozenset(args.country)))
    if args.command == 'plan-tool-packs':
        return plane.show_plan_tool_packs.execute(PlanToolPacksRequest(args.plan, frozenset(args.country)))
    if args.command == 'build-template':
        return plane.build_plan_template.execute(BuildTemplateRequest(args.plan, args.database, args.country, args.bundles))
    if args.command == 'package-validate':
        return plane.compute_package_closure.execute(PackageClosureRequest(plane.read_package(args.file), frozenset({args.country})))
    if args.command == 'package-apply':
        return plane.change_package.execute(ChangePackageRequest(plane.read_package(args.file)))
    if args.command == 'package-show':
        tenant = load_tenant(plane.registry, args.tenant)
        revisions = [{'revision': spec.revision, 'digest': spec.digest(), 'package': spec.as_record()}
                     for spec in plane.registry.list_package_specs(args.tenant)]
        return {'tenant_id': tenant.tenant_id, 'applied_revision': tenant.package_revision, 'revisions': revisions}
    if args.command == 'init-control':
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()
        return {'control_database': args.control_database, 'ready': True}
    if args.command == 'leases':
        return list(plane.leases.list_all())
    if args.command == 'model-usage':
        return plane.report_model_usage.execute(ModelUsageRequest(args.tenant, args.period))
    if args.command == 'set-model-budget':
        return plane.change_model_budget.execute(ChangeModelBudgetRequest(args.tenant, args.micro_usd))
    if args.command == 'gateway':
        return _serve_gateway(plane, args)
    if args.command == 'provision':
        return _provision(args, plane)
    if args.command == 'list':
        return [to_view(tenant) for tenant in plane.registry.list_all()]
    if args.command == 'scheduled-backups':
        return plane.scheduled_backups.execute(ScheduledBackupRequest(args.interval_hours, args.verify))
    if args.command == 'prune-backups':
        return plane.prune_backups.execute(PruneBackupsRequest(args.dry_run))
    if args.command == 'upgrade-cell':
        return plane.upgrade_cell.execute(UpgradeCellRequest(
            modules=tuple(args.module) or plane.settings.upgrade_modules, tenants=args.tenants, rehearse=args.rehearse,
            max_failures=args.max_failures, include_templates=not args.no_templates))
    if args.command == 'monitor':
        return plane.cell_health.execute(CellHealthRequest(gateway_url=args.gateway_url, period=args.period))
    if args.command == 'export-usage':
        return plane.export_usage.execute(ExportUsageRequest(args.period))
    request = TenantRequest(args.tenant)
    return {
        'change-plan': lambda: plane.change_plan.execute(ChangeTenantPlanRequest(args.tenant, getattr(args, 'plan', ''))),
        'suspend': lambda: plane.suspend_tenant.execute(request),
        'resume': lambda: plane.resume_tenant.execute(request),
        'rotate-keys': lambda: plane.rotate_service_keys.execute(request),
        'backup': lambda: (plane.backup_dump if args.kind == 'dump' else plane.backup_tenant).execute(request),
        'backups': lambda: [backup_view(record) for record in (load_tenant(plane.registry, args.tenant), plane.registry.list_backups(args.tenant))[1]],
        'restore': lambda: plane.restore_backup.execute(RestoreBackupRequest(
            args.tenant, location=args.location, kind=KINDS[args.kind], target_database=args.target, keep=not args.test)),
        'delete': lambda: plane.delete_tenant.execute(DeleteTenantRequest(args.tenant, getattr(args, 'confirm', ''))),
        'show': lambda: to_view(load_tenant(plane.registry, args.tenant)),
    }[args.command]()


def _provision(args: argparse.Namespace, plane: ControlPlane) -> ProvisionTenantResult:
    if bool(args.plan) == bool(args.package):
        raise ValueError('provision needs --plan or --package, exactly one of the two')
    if args.package:
        spec = plane.read_package(args.package)
        if args.tenant and args.tenant != spec.tenant_id:
            raise ValueError(f'--tenant {args.tenant} is not the tenant of the package, {spec.tenant_id}')
        return plane.provision_tenant.execute_package(ProvisionPackageRequest(args.request_key, spec))
    if not args.tenant:
        raise ValueError('provision --plan needs --tenant')
    return plane.provision_tenant.execute(ProvisionTenantRequest(args.request_key, args.tenant, args.plan))


def _serve_gateway(plane, args) -> None:
    server = plane.model_gateway_server(args.host, args.port)
    print(json.dumps({'listening': f'{server.address[0]}:{server.address[1]}'}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return None


def _needs_attention(command: str, result) -> bool:
    """Whether a command that ran fine has still printed something an operator has to look at."""
    if command == 'scheduled-backups':
        return any(item.action == 'failed' or item.verified is False for item in result)
    if command == 'prune-backups':
        return any(item.error for item in result)
    if command == 'upgrade-cell':
        return result.stopped or any(UpgradeOutcome(item.outcome) in FAILURES for item in (*result.templates, *result.tenants))
    if command == 'monitor':
        return any(alert.severity == 'critical' for alert in result.alerts)
    return False


def main(argv=None, plane_factory=ControlPlane) -> int:
    args = _parser().parse_args(argv)
    try:
        plane = plane_factory(_settings(args))
        if args.command == 'reveal-secret':
            secret = plane.secrets.get(args.tenant, args.name)
            if secret is None:
                print(json.dumps({'error': 'SecretNotFound', 'message': f'{args.tenant}/{args.name}'}), file=sys.stderr)
                return 3
            print(secret.reveal())
            return 0
        result = _run(args, plane)
    except (DomainError, ValueError) as error:  # a rule refused the request, or a value was out of range
        print(json.dumps({'error': type(error).__name__, 'message': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except ExternalSystemError as error:  # a database or an Odoo process failed; the cause is in the log named by the message
        print(json.dumps({'error': type(error).__name__, 'message': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    if result is None:  # a long-running command that printed its own status
        return 0
    if args.command == 'monitor' and args.format == 'prometheus':
        print(prometheus_text(result), end='')
    elif args.command == 'export-usage' and args.format == 'csv':
        print(usage_csv(result), end='')
    else:
        payload = [asdict(item) for item in result] if isinstance(result, list) else (asdict(result) if hasattr(result, '__dataclass_fields__') else result)
        print(json.dumps(payload, ensure_ascii=False, default=str))
    return 4 if _needs_attention(args.command, result) else 0


if __name__ == '__main__':
    raise SystemExit(main())
