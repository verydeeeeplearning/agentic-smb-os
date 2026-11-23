"""Command line entry for the SaaS control plane.

Usage (repo root, .venv-smb-agent):
  python -m saas.infrastructure.cli plan-closure --plan starter --country KR
  python -m saas.infrastructure.cli plan-tool-packs --plan growth --country KR
  python -m saas.infrastructure.cli build-template --plan starter --database smb_os_tpl_starter
  python -m saas.infrastructure.cli build-template --bundles platform.core --database smb_os_tpl_core
  python -m saas.infrastructure.cli bundles                                          (what can be sold, with the checks each bundle asks for)
  python -m saas.infrastructure.cli package-draft --tenant cafe1 --bundles pos.toss_sales --out customers/cafe1.json
                                                                                     (a package file from the bundles a customer asked for)
  python -m saas.infrastructure.cli package-validate --file customers/cafe1.json     (what the package installs; changes nothing)
  python -m saas.infrastructure.cli init-control                                     (once more after an update: the tenants table gets its cell column)
  python -m saas.infrastructure.cli cells                                            (the cells of the deployment and the customers of each)
  python -m saas.infrastructure.cli --cell cafe1cell <command> ...                   (run a command in a dedicated cell; the shared cell is the default)
  python -m saas.infrastructure.cli provision --tenant cafe1 --plan starter --request-key <unique text>
  python -m saas.infrastructure.cli provision --package customers/cafe1.json --request-key <unique text>   (revision 1 of a package)
  python -m saas.infrastructure.cli package-apply --file customers/cafe1.json        (the next revision of the package of a tenant)
  python -m saas.infrastructure.cli package-show --tenant cafe1                      (every stored revision, oldest first)
  python -m saas.infrastructure.cli acceptance --tenant cafe1                        (check the applied package; reads only; keeps the result)
  python -m saas.infrastructure.cli acceptances --tenant cafe1                       (every kept acceptance result, oldest first)
  python -m saas.infrastructure.cli secret-key-new --out <folder outside the secrets>/secret-store.key
                                                                                     (the key of the encrypted secret store; then set SMB_OS_SECRET_KEY_FILE)
  python -m saas.infrastructure.cli secrets-encrypt                                  (move the secrets of the plain development store into the encrypted one)
  python -m saas.infrastructure.cli secrets-rekey --new-key-file <key file made with secret-key-new> [--dry-run]
                                                                                     (seal every secret again under the new key; then point every process at the new key file)
  python -m saas.infrastructure.cli connector-register --tenant cafe1 --store <store id> --provider toss_place --merchant-ref <id> --name <text>
        [--fulfilment immediate|deferred] [--owner-login <manager>] < keys.json      (the provider keys are read from standard input, never from an option)
  python -m saas.infrastructure.cli connectors --tenant cafe1                        (the names under which provider keys are kept; never a value)
  python -m saas.infrastructure.cli custom-module-check --tenant cafe1 --path custom_addons/customer_cafe1_loyalty
                                                                                     (the rules for a module made for one customer; reads only; exit code 4 when one is broken)
  python -m saas.infrastructure.cli trial-run --tenant cafe1 --store <store id> --workflow pos.daily_close --connection <connection id> --date 2026-11-10
        [--owner-login <manager>]                                                  (request one trial run of a delivered workflow; a worker executes it)
  python -m saas.infrastructure.cli replenishment-register --tenant cafe1 --store <store id> --warehouse WH --product <internal reference>
        --supplier <name> [--supplier-email <address>] --unit-price 15000 --reorder-point 3 --target-qty 12 --budget 200000
        [--interval-seconds 60] [--max-tasks 100] [--deadline-hours 168] [--name <text>] [--owner-login <manager>]
                                                                                     (bind one product, supplier and warehouse of a customer store and switch on its monitor)
  python -m saas.infrastructure.cli change-plan --tenant cafe1 --plan growth
  python -m saas.infrastructure.cli suspend|resume|rotate-keys|backup|show --tenant cafe1
  python -m saas.infrastructure.cli backup --tenant cafe1 --kind dump          (pg_dump of a tenant in service; the default is a snapshot of a suspended one)
  python -m saas.infrastructure.cli backups --tenant cafe1
  python -m saas.infrastructure.cli restore --tenant cafe1 [--as smb_os_bk_copy1] [--location cafe1/20261201093015] [--test]
  python -m saas.infrastructure.cli scheduled-backups [--interval-hours 24] [--verify]
  python -m saas.infrastructure.cli prune-backups [--dry-run] [--keep-last 7] [--keep-days 14] [--deleted-days 30]
  python -m saas.infrastructure.cli upgrade-plan --from <ref> --to <ref> [--out <file>]
  python -m saas.infrastructure.cli upgrade-cell [--plan <file> | --module agentic_smb] [--tenants a,b] [--rehearse] [--max-failures 1] [--no-templates]
  python -m saas.infrastructure.cli services-render --cell shared --target systemd|windows --out <folder> --root <path> --python <path> --run-as <user>
  python -m saas.infrastructure.cli monitor [--gateway-url http://127.0.0.1:8090] [--format json|prometheus]
  python -m saas.infrastructure.cli export-usage [--period 2026-11] [--format json|csv]
  python -m saas.infrastructure.cli delete --tenant cafe1 --confirm cafe1
  python -m saas.infrastructure.cli list
  python -m saas.infrastructure.cli leases
  python -m saas.infrastructure.cli schedule-assignments
  python -m saas.infrastructure.cli monitor-assignments
  python -m saas.infrastructure.cli model-usage --tenant cafe1 [--period 2026-11]
  python -m saas.infrastructure.cli issue-build-token --tenant cafe1
  python -m saas.infrastructure.cli set-build-limits --tenant cafe1 --allowance 1000000 --cap 2000000
  python -m saas.infrastructure.cli set-model-budget --tenant cafe1 --micro-usd 2000000
  python -m saas.infrastructure.cli gateway [--host 127.0.0.1] [--port 8090]
  python -m saas.infrastructure.cli delivery-console [--host 127.0.0.1] [--port 8095]
  python -m saas.infrastructure.cli reveal-secret --tenant cafe1 --name admin_password

Exit codes: 0 done, 1 a database or Odoo process failed, 2 a rule refused the request, 3 secret not found,
4 the command ran and printed its result, but something in it needs an operator (a failed backup, an upgrade that had to
roll a tenant back, a critical alert, an acceptance that is not accepted, a custom module that breaks a rule), so a scheduler can raise an alarm on it.
Tenant commands print the tenant as JSON. They never print a secret; only reveal-secret does, and only the one asked for.
connector-register reads one JSON object from standard input, for example {"access_key": "...", "secret_key": "..."}: the
credential fields of the provider. It is refused while the secret store is not encrypted (SMB_OS_SECRET_KEY_FILE is not set).
The gateway command serves model calls for the tenants until it is interrupted; it is the only process that reads the provider key.
The delivery-console command prints its temporary login token once to the starting terminal.
"""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import TextIO

from saas.application.cell_health import prometheus_text
from saas.application.dtos import (AcceptanceRequest, BuildTemplateRequest, CellHealthRequest, ChangeFeatureRequestStatusRequest,
                                   CollectFeatureRequestsRequest, ListFeatureRequestsRequest, ShowFeatureRequestRequest,
                                   ChangeModelBudgetRequest, ChangePackageRequest,
                                   ChangeTenantPlanRequest, CheckCustomModuleRequest, DeleteTenantRequest, DraftPackageRequest, ExportUsageRequest, ModelUsageRequest, ModuleVersionsRequest,
                                   PackageClosureRequest, PlanClosureRequest, PlanToolPacksRequest, ProvisionPackageRequest,
                                   ProvisionTenantRequest, ProvisionTenantResult, PruneBackupsRequest, RegisterConnectorRequest,
                                   RegisterReplenishmentRequest, RenderServicesRequest, RequestTrialRunRequest, RestoreBackupRequest, ScheduledBackupRequest, TenantRequest, UpgradeCellRequest,
                                   SetBuildLimitsRequest, upgrade_plan_payload)
from saas.application.errors import ExternalSystemError
from saas.application.usage_export import usage_csv
from saas.domain.acceptance import ACCEPTED
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.cell import DEFAULT_CELL
from saas.domain.errors import DomainError
from saas.domain.intake import InvalidIntakeError, baseline
from saas.domain.monitoring import MonitorThresholds
from saas.domain.replenishment import DEFAULT_INTERVAL_SECONDS
from saas.domain.retention import RetentionPolicy
from saas.domain.secret import Secret
from saas.domain.upgrade import FAILURES, UpgradeOutcome
from saas.infrastructure.composition import (KEY_FILE_VARIABLE, ROOT, ControlPlane, ControlPlaneSettings, module_versions_checker,
                                             read_upgrade_plan, write_upgrade_plan)

TENANT_COMMANDS = ('change-plan', 'suspend', 'resume', 'rotate-keys', 'backup', 'delete', 'show')
KINDS = {'snapshot': SNAPSHOT, 'dump': PG_DUMP}


def _comma_separated(text: str) -> tuple[str, ...]:
    return tuple(item for item in text.split(',') if item)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--control-database', default='smb_os_control')
    parser.add_argument('--pg-port', type=int, default=54329)
    parser.add_argument('--runtime-database', default='smb_os_runtime_dev')
    parser.add_argument('--cell', default=DEFAULT_CELL, help='the cell the command runs in (see the cells command); '
                        'it sees the customers of that cell only')
    parser.add_argument('--backup-dir', type=Path, default=ControlPlaneSettings().backup_dir, help='where pg_dump backups are written and read')
    parser.add_argument('--provider-addons', type=Path, action='append', default=[],
                        help='one more folder of Odoo addons whose providers may be registered (a test provider), repeatable')
    parser.add_argument('--cells-file', type=Path, help='the file that lists the cells; saas/config/cells.json when missing')
    commands = parser.add_subparsers(dest='command', required=True)
    version_check = commands.add_parser('module-versions-check', help='check addon versions and migration files between Git revisions')
    version_check.add_argument('--base', required=True)
    version_check.add_argument('--head', default='HEAD')
    closure = commands.add_parser('plan-closure', help='print the modules a plan installs')
    closure.add_argument('--plan', required=True)
    closure.add_argument('--country', action='append', default=[], help='company country code, repeatable')
    packs = commands.add_parser('plan-tool-packs', help='print the tool packs a plan switches on')
    render_packs = commands.add_parser('tool-packs-render', help='render the control-plane catalog from addon declarations')
    render_packs.add_argument('--check', action='store_true')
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
    commands.add_parser('cells', help='list the cells of the deployment with the customers of each; sees every cell')
    provision = commands.add_parser('provision', help='create a tenant from a plan or from a package file (safe to repeat with the same key)')
    provision.add_argument('--tenant', help='needed with --plan; with --package it may be left out and must otherwise match the file')
    provision.add_argument('--plan')
    provision.add_argument('--package', type=Path, help='a package file (JSON) at revision 1, instead of --plan')
    provision.add_argument('--request-key', required=True, help='any text; the same key returns the same result')
    commands.add_parser('bundles', help='list the feature bundles a package may hold')
    intake = commands.add_parser('intake-validate', help='업무 진단 양식을 검사합니다.')
    intake.add_argument('--file', type=Path, required=True)
    draft = commands.add_parser('package-draft', help='draft the package of a customer from the bundles asked for; changes nothing')
    draft.add_argument('--tenant', required=True)
    draft.add_argument('--bundles', type=_comma_separated, default=(), help='comma separated bundle ids; what they require is added')
    draft.add_argument('--intake', type=Path, help='업무 진단 양식에서 제안한 묶음을 추가합니다.')
    draft.add_argument('--revision', type=int, default=1, help='1 for a new customer; the applied revision plus 1 for a change')
    draft.add_argument('--model-budget-micro-usd', type=int, help='monthly model budget; the default of the deployment when missing')
    draft.add_argument('--out', type=Path, help='write the draft to this new file; an existing file is never replaced')
    validate = commands.add_parser('package-validate', help='check a package file and print what it installs; changes nothing')
    validate.add_argument('--file', type=Path, required=True)
    validate.add_argument('--country', default='KR', help='company country to compute for; a tenant is always created with KR')
    apply = commands.add_parser('package-apply', help='move a tenant to the next revision of its package')
    apply.add_argument('--file', type=Path, required=True)
    show_package = commands.add_parser('package-show', help='the package revisions of a tenant, oldest first')
    show_package.add_argument('--tenant', required=True)
    acceptance = commands.add_parser('acceptance', help='run the acceptance checks of the applied package and keep the result; '
                                                        'exit code 4 unless accepted')
    acceptance.add_argument('--tenant', required=True)
    acceptances = commands.add_parser('acceptances', help='the kept acceptance results of a tenant, oldest first')
    acceptances.add_argument('--tenant', required=True)
    new_key = commands.add_parser('secret-key-new', help='write the key file of the encrypted secret store; never replaces a file')
    new_key.add_argument('--out', type=Path, required=True, help='a new file outside the secrets folder')
    commands.add_parser('secrets-encrypt', help='move every secret of the plain development store into the encrypted store')
    rekey = commands.add_parser('secrets-rekey', help='seal every secret again under the key of a new key file; the key in use is not edited')
    rekey.add_argument('--new-key-file', type=Path, required=True, help='a key file made with secret-key-new, outside the secrets folder')
    rekey.add_argument('--dry-run', action='store_true', help='check that every secret opens and reads back under the new key, and change nothing')
    connector = commands.add_parser('connector-register', help='register the provider keys of one store of a tenant; the keys are read '
                                                               'from standard input as one JSON object')
    connector.add_argument('--tenant', required=True)
    connector.add_argument('--store', required=True, help='the public id of the store in the customer database')
    connector.add_argument('--provider', required=True)
    connector.add_argument('--merchant-ref', required=True, help='how the provider names the store')
    connector.add_argument('--name', required=True, help='the name of the connection on the customer screen')
    connector.add_argument('--mode', required=True, help='mock_contract: a controlled mock store on this computer (its keys are sent '
                                                         'there); live_readonly: the real store of the provider')
    connector.add_argument('--fulfilment', default='immediate', help='immediate: the goods leave the stock with the sale; deferred: they wait')
    connector.add_argument('--owner-login', help='the manager who receives the alerts; the first manager of the store when missing')
    connectors = commands.add_parser('connectors', help='the names under which the provider keys of a tenant are kept')
    connectors.add_argument('--tenant', required=True)
    custom = commands.add_parser('custom-module-check', help='check the folder of a module made for one customer against the rules; '
                                                              'exit code 4 when a rule is broken')
    custom.add_argument('--tenant', required=True)
    custom.add_argument('--path', required=True, help='the folder of the module, named like the module (customer_<tenant>_<name>)')
    trial = commands.add_parser('trial-run', help='request one trial run of a workflow the package delivers; a worker executes the run')
    trial.add_argument('--tenant', required=True)
    trial.add_argument('--store', required=True, help='the public id of the store in the customer database')
    trial.add_argument('--workflow', required=True, help='the id of the delivered workflow')
    trial.add_argument('--connection', required=True, help='the public id of the connection whose data the run reads')
    trial.add_argument('--date', required=True, help='the business day, YYYY-MM-DD')
    trial.add_argument('--owner-login', help='the manager in whose name the run is requested; the first manager of the store when missing')
    replenishment = commands.add_parser('replenishment-register', help='bind one product, one supplier and one warehouse of a customer store '
                                                                        'as a replenishment environment and switch on the monitor that watches it')
    replenishment.add_argument('--tenant', required=True)
    replenishment.add_argument('--store', required=True, help='the public id of the store in the customer database')
    replenishment.add_argument('--warehouse', required=True, help='the code of the warehouse')
    replenishment.add_argument('--product', required=True, help='the internal reference of the product')
    replenishment.add_argument('--supplier', required=True, help='the exact name of the supplier; it is made when the customer has none of that name')
    replenishment.add_argument('--supplier-email', help='the address of a supplier that is made; a supplier that is found keeps its own')
    replenishment.add_argument('--unit-price', type=int, required=True, help='the price of one piece, in the smallest unit of the currency')
    replenishment.add_argument('--reorder-point', type=int, required=True, help='start replenishing when the available stock is below this many pieces')
    replenishment.add_argument('--target-qty', type=int, required=True, help='replenish up to this many pieces')
    replenishment.add_argument('--budget', type=int, required=True, help='the most one purchase may cost, in the smallest unit of the currency')
    replenishment.add_argument('--interval-seconds', type=int, default=DEFAULT_INTERVAL_SECONDS, help='how often the monitor looks at the stock')
    replenishment.add_argument('--max-tasks', type=int, help='how many tasks the monitor may start in all')
    replenishment.add_argument('--deadline-hours', type=int, help='how long a goal has once the monitor starts it; must outlast approval')
    replenishment.add_argument('--name', help='the name of the environment; made from the product when missing')
    replenishment.add_argument('--owner-login', help='the replenishment manager who owns it; the first one of the store when missing')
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
    upgrade_plan = commands.add_parser('upgrade-plan', help='compare deployed revisions and plan database updates for this cell')
    upgrade_plan.add_argument('--from', dest='base', required=True)
    upgrade_plan.add_argument('--to', dest='head', required=True)
    upgrade_plan.add_argument('--out', type=Path, help='write the plan to a new file')
    upgrade = commands.add_parser('upgrade-cell', help='update the Odoo modules of the templates and of every tenant of the cell; a tenant of a '
                                  'package also gets the modules made for it that its package lists')
    upgrade_source = upgrade.add_mutually_exclusive_group()
    upgrade_source.add_argument('--module', action='append', default=[], help='an Odoo module to update, repeatable; the product modules when missing')
    upgrade_source.add_argument('--plan', type=Path, help='apply a reviewed plan from upgrade-plan')
    upgrade.add_argument('--tenants', type=_comma_separated, default=(), help='comma separated tenant ids; every tenant when missing')
    upgrade.add_argument('--rehearse', action='store_true', help='update restored copies only; nothing real is changed')
    upgrade.add_argument('--max-failures', type=int, default=1, help='stop the rollout when this many tenants failed')
    upgrade.add_argument('--no-templates', action='store_true',
                         help='leave the templates alone; a dedicated cell must say so, because every cell copies the templates')
    services = commands.add_parser('services-render', help='write service definitions for the cell')
    services.add_argument('--cell', dest='render_cell')
    services.add_argument('--target', choices=('systemd', 'windows'), required=True)
    services.add_argument('--out', type=Path, required=True)
    services.add_argument('--root', required=True, help='absolute project path on the destination machine')
    services.add_argument('--python', required=True, help='absolute Python executable path on the destination machine')
    services.add_argument('--run-as', required=True)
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
    commands.add_parser('schedule-assignments', help='list the tenants whose delivered workflows a schedule service has to run')
    commands.add_parser('monitor-assignments', help='list the tenants whose replenishment monitors a monitor service has to watch')
    usage = commands.add_parser('model-usage', help='show the model budget and use of a tenant for a month')
    issue_build = commands.add_parser('issue-build-token', help='issue a build token for an existing tenant without displaying it')
    issue_build.add_argument('--tenant', required=True)
    build_limits = commands.add_parser('set-build-limits', help='set the included build allowance and hard cap in micro USD')
    build_limits.add_argument('--tenant', required=True)
    build_limits.add_argument('--allowance', type=int, required=True)
    build_limits.add_argument('--cap', type=int, required=True)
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
    console = commands.add_parser('delivery-console', help='이 컴퓨터에서 납품 화면을 시작하고 로그인 토큰을 한 번 표시합니다.')
    console.add_argument('--host', default='127.0.0.1')
    console.add_argument('--port', type=int, default=8095)
    feature_collect = commands.add_parser('feature-requests-collect', help='수집한 고객 기능 요청을 제어 DB에 저장합니다.')
    feature_collect.add_argument('--tenant')
    feature_list = commands.add_parser('feature-requests', help='기능 요청 목록을 봅니다.')
    feature_list.add_argument('--tenant')
    feature_list.add_argument('--status')
    feature_show = commands.add_parser('feature-request-show', help='기능 요청과 변경 이력을 봅니다.')
    feature_show.add_argument('--id', type=int, required=True)
    feature_status = commands.add_parser('feature-request-status', help='기능 요청의 처리 상태를 바꿉니다.')
    feature_status.add_argument('--id', type=int, required=True)
    for field in ('status', 'expected', 'request-key'):
        feature_status.add_argument(f'--{field}', required=True)
    feature_status.add_argument('--note', default='')
    feature_status.add_argument('--resolved-by', default='')
    reveal = commands.add_parser('reveal-secret', help='print one stored secret of a tenant (the only command that does)')
    reveal.add_argument('--tenant', required=True)
    reveal.add_argument('--name', required=True, help='admin_password or service/<role>')
    return parser


def _settings(args) -> ControlPlaneSettings:
    options = dict(control_database=args.control_database, pg_port=args.pg_port, runtime_database=args.runtime_database,
                   backup_dir=args.backup_dir, cell=args.cell, cells_file=args.cells_file)
    if args.provider_addons:
        options.update(provider_addon_dirs=(*ControlPlaneSettings().provider_addon_dirs, *args.provider_addons))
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


def _read_credentials(stream: TextIO) -> dict[str, Secret]:
    """The credential fields of one connection, from one JSON object on a stream. An error never repeats what was read."""
    try:
        values = json.loads(stream.read())
    except ValueError:
        values = None
    if not isinstance(values, dict) or not values or any(not isinstance(value, str) for value in values.values()):
        raise ValueError('the credentials are read from standard input as one JSON object of text values, '
                         'for example {"access_key": "...", "secret_key": "..."}')
    return {name: Secret(value) for name, value in values.items()}


def _register_connector(args: argparse.Namespace, plane: ControlPlane):
    if not plane.secrets_encrypted:
        raise ValueError(f'provider credentials are kept in the encrypted secret store only: create a key file with secret-key-new, '
                         f'name it in {KEY_FILE_VARIABLE} and run secrets-encrypt')
    return plane.register_connector.execute(RegisterConnectorRequest(
        tenant_id=args.tenant, store_ref=args.store, provider=args.provider, merchant_ref=args.merchant_ref, name=args.name,
        credentials=_read_credentials(sys.stdin), mode=args.mode, fulfilment=args.fulfilment, owner_login=args.owner_login))


def _run(args, plane):
    if args.command == 'secret-key-new':
        plane.new_secret_key(args.out)
        return {'key_file': str(args.out)}
    if args.command == 'secrets-encrypt':
        return plane.encrypt_secrets()
    if args.command == 'secrets-rekey':
        return plane.rekey_secrets(args.new_key_file, dry_run=args.dry_run)
    if args.command == 'connector-register':
        return _register_connector(args, plane)
    if args.command == 'connectors':
        return {'tenant_id': args.tenant, 'credentials': list(plane.list_connectors.execute(TenantRequest(args.tenant)))}
    if args.command == 'custom-module-check':
        return plane.check_custom_module.execute(CheckCustomModuleRequest(tenant_id=args.tenant, path=args.path))
    if args.command == 'trial-run':
        return plane.request_trial_run.execute(RequestTrialRunRequest(
            tenant_id=args.tenant, store_ref=args.store, workflow=args.workflow, connection_ref=args.connection, business_date=args.date,
            owner_login=args.owner_login))
    if args.command == 'replenishment-register':
        return plane.register_replenishment.execute(RegisterReplenishmentRequest(
            tenant_id=args.tenant, store_ref=args.store, warehouse_code=args.warehouse, product_code=args.product, supplier_name=args.supplier,
            unit_price_minor=args.unit_price, reorder_point=args.reorder_point, target_qty=args.target_qty, budget_minor=args.budget,
            supplier_email=args.supplier_email, interval_seconds=args.interval_seconds, max_tasks=args.max_tasks, name=args.name,
            owner_login=args.owner_login, deadline_hours=args.deadline_hours))
    if args.command == 'cells':
        return list(plane.list_cells.execute())
    if args.command == 'plan-closure':
        return plane.compute_plan_closure.execute(PlanClosureRequest(args.plan, frozenset(args.country)))
    if args.command == 'tool-packs-render':
        return plane.render_tool_packs(check=args.check)
    if args.command == 'plan-tool-packs':
        return plane.show_plan_tool_packs.execute(PlanToolPacksRequest(args.plan, frozenset(args.country)))
    if args.command == 'build-template':
        return plane.build_plan_template.execute(BuildTemplateRequest(args.plan, args.database, args.country, args.bundles))
    if args.command == 'bundles':
        return list(plane.list_bundles.execute())
    if args.command == 'intake-validate':
        intake = _validated_intake(plane, args.file)
        return {'valid': True, 'weekly_baseline_minutes': baseline(intake)}
    if args.command == 'package-draft':
        intake = _validated_intake(plane, args.intake) if args.intake else None
        draft = plane.draft_package.execute(DraftPackageRequest(args.tenant, args.bundles, args.revision, args.model_budget_micro_usd,
                                                               intake=intake))
        if args.out:
            plane.write_package(args.out, draft.spec)
        result = {'file': str(args.out) if args.out else None, 'added_bundles': list(draft.added_bundles), 'package': draft.spec.as_record()}
        if draft.intake_suggestion:
            result['intake'] = asdict(draft.intake_suggestion)
        return result
    if args.command == 'package-validate':
        return plane.compute_package_closure.execute(PackageClosureRequest(plane.read_package(args.file), frozenset({args.country})))
    if args.command == 'package-apply':
        return plane.change_package.execute(ChangePackageRequest(plane.read_package(args.file)))
    if args.command == 'package-show':
        return plane.show_package_revisions.execute(TenantRequest(args.tenant)).as_payload()
    if args.command == 'acceptance':
        return plane.run_acceptance.execute(AcceptanceRequest(args.tenant))
    if args.command == 'acceptances':
        return list(plane.list_acceptance_runs.execute(TenantRequest(args.tenant)))
    if args.command == 'init-control':
        plane.registry.ensure_schema()
        plane.runtime_store.ensure_database()
        return {'control_database': args.control_database, 'ready': True}
    if args.command == 'leases':
        return list(plane.leases.list_all())
    if args.command == 'model-usage':
        return plane.report_model_usage.execute(ModelUsageRequest(args.tenant, args.period))
    if args.command == 'issue-build-token':
        return {'tenant_id': args.tenant, 'created': plane.issue_build_token.execute(TenantRequest(args.tenant))}
    if args.command == 'set-build-limits':
        return plane.set_build_limits.execute(SetBuildLimitsRequest(args.tenant, args.allowance, args.cap))
    if args.command == 'feature-requests-collect':
        return list(plane.collect_feature_requests.execute(CollectFeatureRequestsRequest(args.tenant)))
    if args.command == 'feature-requests':
        return list(plane.list_feature_requests.execute(ListFeatureRequestsRequest(args.tenant, args.status)))
    if args.command == 'feature-request-show':
        return plane.show_feature_request.execute(ShowFeatureRequestRequest(args.id))
    if args.command == 'feature-request-status':
        return plane.change_feature_request_status.execute(ChangeFeatureRequestStatusRequest(
            args.id, args.status, args.expected, args.request_key, args.note, args.resolved_by))
    if args.command == 'set-model-budget':
        return plane.change_model_budget.execute(ChangeModelBudgetRequest(args.tenant, args.micro_usd))
    if args.command == 'gateway':
        return _serve_gateway(plane, args)
    if args.command == 'delivery-console':
        server = plane.delivery_console(args.host, args.port)
        host, port = server.address
        address = f'[{host}]' if ':' in host else host
        print(json.dumps({'listening': f'http://{address}:{port}', 'login_token': server.login_token}), flush=True)
        return _serve(server)
    if args.command == 'provision':
        return _provision(args, plane)
    if args.command == 'list':
        return list(plane.list_tenants.execute())
    if args.command == 'scheduled-backups':
        return plane.scheduled_backups.execute(ScheduledBackupRequest(args.interval_hours, args.verify))
    if args.command == 'prune-backups':
        return plane.prune_backups.execute(PruneBackupsRequest(args.dry_run))
    if args.command == 'upgrade-plan':
        payload = upgrade_plan_payload(plane.upgrade_planner.execute(args.base, args.head))
        if args.out:
            write_upgrade_plan(args.out, payload)
        return payload
    if args.command == 'upgrade-cell':
        plan = read_upgrade_plan(args.plan) if args.plan else None
        return plane.upgrade_cell.execute(UpgradeCellRequest(
            modules=tuple(args.module),
            tenants=args.tenants, rehearse=args.rehearse, max_failures=args.max_failures, include_templates=not args.no_templates,
            plan=plan, use_catalog=plan is None and not args.module))
    if args.command == 'services-render':
        request = RenderServicesRequest(args.render_cell or args.cell, args.target, args.out, args.root, args.python,
                                        args.run_as, args.control_database, args.runtime_database, args.pg_port)
        return {'cell': request.cell, 'target': request.target, 'files': plane.render_services.execute(request)}
    if args.command == 'schedule-assignments':
        return list(plane.schedule_assignments.execute())
    if args.command == 'monitor-assignments':
        return list(plane.monitor_assignments.execute())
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
        'backups': lambda: list(plane.list_backups.execute(request)),
        'restore': lambda: plane.restore_backup.execute(RestoreBackupRequest(
            args.tenant, location=args.location, kind=KINDS[args.kind], target_database=args.target, keep=not args.test)),
        'delete': lambda: plane.delete_tenant.execute(DeleteTenantRequest(args.tenant, getattr(args, 'confirm', ''))),
        'show': lambda: plane.show_tenant.execute(request),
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


def _validated_intake(plane, path):
    validation = plane.validate_intake.execute(path)
    if validation.intake is None:
        raise InvalidIntakeError(validation.errors)
    return validation.intake


def _serve_gateway(plane, args) -> None:
    server = plane.model_gateway_server(args.host, args.port)
    print(json.dumps({'listening': f'{server.address[0]}:{server.address[1]}'}), flush=True)
    return _serve(server)


def _serve(server) -> None:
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
    if command == 'upgrade-plan':
        return not result['ok']
    if command == 'tool-packs-render':
        return not result['matches']
    if command == 'monitor':
        return any(alert.severity == 'critical' for alert in result.alerts)
    if command == 'acceptance':
        return result.outcome != ACCEPTED
    if command in ('custom-module-check', 'module-versions-check'):
        return not result.passed
    return False


def main(argv=None, plane_factory=ControlPlane) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == 'module-versions-check':
            result = module_versions_checker().execute(ModuleVersionsRequest(args.base, args.head))
        else:
            plane = plane_factory(_settings(args))
            if args.command == 'reveal-secret':
                secret = plane.secrets.get(args.tenant, args.name)
                if secret is None:
                    print(json.dumps({'error': 'SecretNotFound', 'message': f'{args.tenant}/{args.name}'}), file=sys.stderr)
                    return 3
                print(secret.reveal())
                return 0
            result = _run(args, plane)
    except InvalidIntakeError as error:
        print(json.dumps({'error': type(error).__name__, 'message': str(error), 'errors': error.errors}, ensure_ascii=False), file=sys.stderr)
        return 2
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
    if args.command == 'feature-requests-collect' and any(item.error for item in result):
        return 1 if all(item.error for item in result) else 4
    return 4 if _needs_attention(args.command, result) else 0


if __name__ == '__main__':
    raise SystemExit(main())
