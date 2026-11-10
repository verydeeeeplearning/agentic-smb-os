"""LangChain tools built from a tool pack declaration.

A read tool and a draft tool of a pack on the generic runtime need no worker code. Each one calls the generic server
route of the run, which runs the pack's own handler, freezes the result and checks it. A pack that needs another kind of
tool adds worker code for that kind only; the reads and the draft stay here.
"""

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict

ROUTE = 'packs/runs'


class NoArguments(BaseModel):
    model_config = ConfigDict(extra='forbid')


class DraftArguments(BaseModel):
    model_config = ConfigDict(extra='forbid')
    payload: dict


def _reader(client, run_ref, key):
    def read() -> dict:
        return client.request(ROUTE, run_ref, 'tool', {'tool_key': key})
    return read


def _drafter(client, run_ref, key):
    def draft(payload: dict) -> dict:
        return client.request(ROUTE, run_ref, 'draft', {'tool_key': key, 'payload': payload})
    return draft


def build(client, run_ref, pack):
    """``pack`` is the declaration the server sends with the run (``ToolPack.to_dict``). Returns tools by key."""
    tools = {}
    for declared in pack['tools']:
        key, kind = declared['key'], declared['kind']
        if kind == 'read':
            tools[key] = StructuredTool.from_function(func=_reader(client, run_ref, key), name=key,
                                                      description=declared['summary'], args_schema=NoArguments)
        elif kind == 'action' and declared['effect'] == 'draft':
            tools[key] = StructuredTool.from_function(func=_drafter(client, run_ref, key), name=key,
                                                      description=declared['summary'], args_schema=DraftArguments)
        elif kind == 'action' and declared['effect'] == 'external':
            # A send tool is not a tool of the model. The owner approves it and the executor sends it after the run.
            continue
        else:
            raise RuntimeError('pack_tool_kind_unsupported')
    return tools
