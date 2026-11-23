"""Register and find capabilities contributed by installed addons."""

from ..config_contract import config_validator
from ..build_request_contract import register_build_purpose
from ..bundle_setup import setup_chart_of_accounts_kr, step_chart_of_accounts_kr
from ..flow_events import flow_effect, notify_flow_events, register_flow_effect, register_flow_events
from ..bundle_contract import BundleError, REGISTRY as BUNDLES, register_module_bundle as _register_module_bundle
from ..decision_card_contract import (
    ALERT_ACTIONS, APPROVAL_ACTIONS, LATE_DECISION, REOPEN_MONITOR, DecisionCard, DecisionLine, local_date, next_notice_times, notice_change,
)
from ..models.decision_source import DecisionSource, decision_source, decision_source_names, decision_sources, get_decision_source
from ..models.agent_proposal import register_proposal
from ..models.pack_handlers import draft_handler, evaluator, read_handler, send_handler, subject_check, subject_names
from ..models.pack_compiler import template as pack_template
from ..models.pack_runtime import check_pack_admission
from ..models.read_handlers import read_business_tool
from ..models.tool_pack import enabled_packs, installed_modules, pack_for_compiler, require_pack
from ..provider_registry import register_module_providers
from ..proposal_contract import deadline as proposal_deadline, validate as validate_proposal
from ..tool_pack_contract import register_module_packs
from ..workflow_contract import register_module_workflows
from ..widget_contract import REGISTRY as WIDGETS, Widget, register_module_widgets
from ..widget_contract import HOME_NUMBERS, NUMBERS, HomeNumber, register_home_numbers
from . import API_VERSION


def widgets_for(env):
    return WIDGETS.installed(installed_modules(env))


def emit_flow_event(env, store, name, subject):
    notify_flow_events(installed_modules(env), env, store, name, subject)


def home_numbers_for(env):
    return NUMBERS.installed(installed_modules(env))


def register_module_bundle(module_file, *, facts=(), setup=None):
    _register_module_bundle(module_file, core_api=API_VERSION, facts=facts, setup=setup)


def bundles_for(env):
    installed = installed_modules(env)
    bundles = BUNDLES.enabled(installed)
    for bundle in bundles:
        declared = {name for row in bundle.declarations for name in row.decision_sources}
        if declared != decision_source_names(bundle.module):
            raise BundleError('bundle_decision_source_registration_invalid')
        for row in bundle.declarations:
            if set(row.modules) <= installed and set(row.widgets) != WIDGETS.installed(row.modules).keys():
                raise BundleError('bundle_widget_registration_invalid')
    return bundles


__all__ = ('ALERT_ACTIONS', 'APPROVAL_ACTIONS', 'DecisionCard', 'DecisionLine', 'DecisionSource', 'config_validator', 'decision_source',
           'bundles_for', 'decision_sources', 'draft_handler', 'enabled_packs', 'evaluator', 'get_decision_source', 'local_date',
           'next_notice_times', 'notice_change', 'pack_for_compiler', 'read_handler', 'register_module_bundle', 'register_module_packs',
           'register_module_providers', 'register_module_workflows', 'require_pack', 'send_handler', 'subject_check', 'subject_names',
           'HOME_NUMBERS', 'HomeNumber', 'LATE_DECISION', 'REOPEN_MONITOR', 'Widget', 'home_numbers_for',
           'emit_flow_event', 'flow_effect', 'register_build_purpose', 'register_flow_effect', 'register_flow_events',
           'read_business_tool', 'register_proposal', 'pack_template', 'check_pack_admission', 'proposal_deadline', 'validate_proposal',
           'setup_chart_of_accounts_kr', 'step_chart_of_accounts_kr',
           'register_home_numbers', 'register_module_widgets', 'widgets_for')
