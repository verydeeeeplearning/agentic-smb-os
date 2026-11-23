"""LangChain tools built from a tool pack declaration.

A read tool and a draft tool of a pack on the generic runtime need no worker code. Each one calls the generic server
route of the run, which runs the pack's own handler, freezes the result and checks it. A pack that needs another kind of
tool adds worker code for that kind only; the reads and the draft stay here.
"""

from typing import Annotated, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, create_model

ROUTE = 'packs/runs'


class NoArguments(BaseModel):
    model_config = ConfigDict(extra='forbid')


class DraftArguments(BaseModel):
    model_config = ConfigDict(extra='forbid')
    payload: dict


def _reader(client, run_ref, key, *, arguments, route, action):
    def read(**args) -> dict:
        body = {'tool_key': key}
        if arguments is not None:
            body['args'] = {name: value.model_dump() if isinstance(value, BaseModel) else value for name, value in args.items()}
        return client.request(route, run_ref, action, body)
    return read


def _drafter(client, run_ref, key):
    def draft(payload: dict) -> dict:
        return client.request(ROUTE, run_ref, 'draft', {'tool_key': key, 'payload': payload})
    return draft


_DATE = Annotated[StrictStr, Field(pattern=r'^\d{4}-\d{2}-\d{2}$')]
_PERIOD = create_model('ReadPeriod', __config__=ConfigDict(extra='forbid'), **{key: (_DATE, ...) for key in ('from', 'to')})
_REF = Annotated[StrictStr, Field(pattern=r'^[A-Za-z0-9_.:-]{1,64}$')]


def _argument_type(rules):
    kind = rules['type']
    if kind == 'date':
        return _DATE
    if kind == 'period':
        return _PERIOD
    if kind == 'refs':
        return Annotated[list[_REF], Field(max_length=rules['count'])]
    if kind == 'choice':
        return Literal.__getitem__(tuple(rules['choices']))
    if kind == 'integer':
        return Annotated[StrictInt, Field(ge=rules['min'], le=rules['max'])]
    raise ValueError('read_schema_invalid')


def argument_schema(key, arguments):
    return create_model(key + '_arguments', __config__=ConfigDict(extra='forbid'),
                        **{name: (_argument_type(rules), ...) for name, rules in arguments.items()})


def build(client, run_ref, pack, *, route=ROUTE, read_action='tool'):
    """``pack`` is the declaration the server sends with the run (``ToolPack.to_dict``). Returns tools by key."""
    tools = {}
    for declared in pack['tools']:
        key, kind = declared['key'], declared['kind']
        if kind == 'read':
            arguments = declared.get('arguments')
            schema = NoArguments if arguments is None else argument_schema(key, arguments)
            tools[key] = StructuredTool.from_function(
                func=_reader(client, run_ref, key, arguments=arguments, route=route, action=read_action), name=key,
                                                      description=declared['summary'], args_schema=schema)
        elif kind == 'action' and declared['effect'] == 'draft':
            tools[key] = StructuredTool.from_function(func=_drafter(client, run_ref, key), name=key,
                                                      description=declared['summary'], args_schema=DraftArguments)
        elif kind == 'action' and declared['effect'] == 'external':
            # A send tool is not a tool of the model. The owner approves it and the executor sends it after the run.
            continue
        else:
            raise RuntimeError('pack_tool_kind_unsupported')
    return tools
