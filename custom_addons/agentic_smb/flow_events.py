"""Callbacks for trusted workflow trigger events published by installed addons."""

_EVENTS = {}
_EFFECTS = {}


def register_flow_events(module, notify):
    if module in _EVENTS and _EVENTS[module] != notify:
        raise ValueError(f'workflow event callback already registered for {module}')
    _EVENTS[module] = notify


def notify_flow_events(installed, env, store, name, subject):
    for module in sorted(installed & _EVENTS.keys()):
        _EVENTS[module](env, store, name, subject)


def register_flow_effect(name, module, preview, live):
    value = (module, preview, live)
    if name in _EFFECTS and _EFFECTS[name] != value:
        raise ValueError(f'workflow effect callback already registered for {name}')
    _EFFECTS[name] = value


def flow_effect(name, installed):
    entry = _EFFECTS.get(name)
    return entry[1:] if entry and entry[0] in installed else None
