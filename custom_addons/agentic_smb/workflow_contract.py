"""Delivered workflow templates: what a module ships so that a workflow can be installed for a customer.

A template names one tool pack, the instruction of its Agent and the time the workflow is meant to run. Declarations are
JSON files in a ``workflows`` folder of an Odoo module, next to the tool packs they use. A template has a version: a
customer database records which version a definition was made from, so a newer template is applied as a new revision.
This file has no Odoo import and is tested without Odoo.

The registry is shared by the whole Python process. Whether a database may install a template is decided there, from the
tool pack the template names (see ``tool_pack_contract.PackRegistry.enabled``) and the database setting that lists the
workflows of the customer's package.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .bundle_contract import REGISTRY as BUNDLES
    from .schedule_rules import BUSINESS_DAY_CLOSE, INTERVAL, RANGES
else:
    from bundle_contract import REGISTRY as BUNDLES
    from schedule_rules import BUSINESS_DAY_CLOSE, INTERVAL, RANGES

SCHEMA_VERSION = 1
FIELDS = {'schema_version', 'workflow_id', 'version', 'title', 'pack_id', 'instruction', 'schedule'}
DOTTED_ID = re.compile(r'[a-z][a-z0-9_]{1,31}\.[a-z][a-z0-9_]{1,31}')  # the form of a tool pack id
MAX_TITLE, MAX_INSTRUCTION = 100, 1200  # the instruction limit is the one of the pack compiler
# kind -> (the one item that carries its minutes, lowest, highest)
SCHEDULES = {BUSINESS_DAY_CLOSE: ('delay_minutes', *RANGES[BUSINESS_DAY_CLOSE]), INTERVAL: ('every_minutes', *RANGES[INTERVAL])}
class WorkflowError(ValueError):
    """A declaration the template rules refuse. ``code`` is a fixed identifier."""

    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(f'{code}: {detail}' if detail else code)


def _text(value, high):
    return isinstance(value, str) and 1 <= len(value.strip()) <= high


@dataclass(frozen=True)
class Schedule:
    """When a workflow is meant to run. ``business_day_close``: once per business day, ``minutes`` after the day ended in
    the time zone of the store. ``interval``: every ``minutes``."""

    kind: str
    minutes: int
    prepare: str = ''

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.get('kind') not in SCHEDULES:
            raise WorkflowError('workflow_schedule_invalid')
        name, low, high = SCHEDULES[data['kind']]
        if set(data) - {'prepare'} != {'kind', name} or type(data[name]) is not int or not low <= data[name] <= high:
            raise WorkflowError('workflow_schedule_invalid', f'{data["kind"]} needs {name} from {low} to {high}')
        if 'prepare' in data and (not isinstance(data['prepare'], str) or data['prepare'] not in BUNDLES.preparations()
                                  or data['kind'] != BUSINESS_DAY_CLOSE):
            raise WorkflowError('workflow_schedule_invalid', 'prepare')
        return cls(data['kind'], data[name], data.get('prepare', ''))

    def to_dict(self):
        data = {'kind': self.kind, SCHEDULES[self.kind][0]: self.minutes}
        return dict(data, prepare=self.prepare) if self.prepare else data


@dataclass(frozen=True)
class WorkflowTemplate:
    workflow_id: str
    version: int
    title: str
    pack_id: str
    instruction: str
    schedule: Schedule

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or set(data) != FIELDS:
            raise WorkflowError('workflow_fields_invalid')
        if type(data['schema_version']) is not int or data['schema_version'] != SCHEMA_VERSION:
            raise WorkflowError('workflow_schema_unsupported')
        if not isinstance(data['workflow_id'], str) or not DOTTED_ID.fullmatch(data['workflow_id']):
            raise WorkflowError('workflow_id_invalid')
        if not isinstance(data['pack_id'], str) or not DOTTED_ID.fullmatch(data['pack_id']):
            raise WorkflowError('workflow_pack_invalid', data['workflow_id'])
        if type(data['version']) is not int or not 1 <= data['version'] <= 1000:
            raise WorkflowError('workflow_version_invalid', data['workflow_id'])
        if not _text(data['title'], MAX_TITLE):
            raise WorkflowError('workflow_title_invalid', data['workflow_id'])
        if not _text(data['instruction'], MAX_INSTRUCTION):
            raise WorkflowError('workflow_instruction_invalid', data['workflow_id'])
        return cls(data['workflow_id'], data['version'], data['title'], data['pack_id'], data['instruction'],
                   Schedule.from_dict(data['schedule']))

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'workflow_id': self.workflow_id, 'version': self.version, 'title': self.title,
                'pack_id': self.pack_id, 'instruction': self.instruction, 'schedule': self.schedule.to_dict()}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise WorkflowError('workflow_file_invalid', f'duplicate key {key}')
        result[key] = value
    return result


def load_workflow_file(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_pairs)
    except (OSError, ValueError) as error:
        if isinstance(error, WorkflowError):
            raise
        raise WorkflowError('workflow_file_invalid', path.name) from error
    if not isinstance(data, dict):
        raise WorkflowError('workflow_file_invalid', path.name)
    workflow = WorkflowTemplate.from_dict(data)
    if path.name != workflow.workflow_id + '.json':
        raise WorkflowError('workflow_file_name_mismatch', path.name)
    return workflow


def workflow_directory(module_file):
    """The ``workflows`` folder of the Odoo module that contains ``module_file``."""
    folder = Path(module_file).resolve().parent
    while not (folder / '__manifest__.py').exists():
        if folder == folder.parent:
            raise WorkflowError('workflow_module_not_found', str(module_file))
        folder = folder.parent
    return folder / 'workflows'


class WorkflowRegistry:
    def __init__(self):
        self._workflows = {}

    def register(self, workflow):
        known = self._workflows.get(workflow.workflow_id)
        if known is not None and known != workflow:
            raise WorkflowError('workflow_already_registered', workflow.workflow_id)
        self._workflows[workflow.workflow_id] = workflow
        return workflow

    def load_directory(self, directory):
        directory = Path(directory)
        return [self.register(load_workflow_file(path)) for path in sorted(directory.glob('*.json'))] if directory.is_dir() else []

    def get(self, workflow_id):
        return self._workflows.get(workflow_id)

    def workflows(self):
        return tuple(self._workflows[key] for key in sorted(self._workflows))


REGISTRY = WorkflowRegistry()


def register_module_workflows(module_file, registry=None):
    """Register the templates declared next to the Odoo module that contains ``module_file``."""
    return (registry or REGISTRY).load_directory(workflow_directory(module_file))
