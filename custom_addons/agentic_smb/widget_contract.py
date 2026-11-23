"""Declarations for the tiles a role can display on Today."""

from dataclasses import dataclass
import re


KINDS = frozenset({'count', 'list', 'number', 'decision_cards'})
ROLE_CODES = frozenset(f'R{number}' for number in range(1, 14))
KEY = re.compile(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+')
COMPONENT = re.compile(r'[A-Za-z][A-Za-z0-9_.]*')
SERVER_METHOD = re.compile(r'[a-z][a-z0-9_.]*\._[a-z][a-z0-9_]*')
HOME_NUMBERS = (
    ('pos.yesterday_sales', '어제 매출', '원'),
    ('replenishment.planned_today', '오늘 발주 예정', '원'),
    ('replenishment.short_items', '모자란 품목', '개'),
)


@dataclass(frozen=True)
class Widget:
    key: str
    title: str
    kind: str
    component: str
    server_method: str
    role_codes: tuple[str, ...]

    def __post_init__(self):
        if not isinstance(self.key, str) or not KEY.fullmatch(self.key):
            raise ValueError('widget_key_invalid')
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 100:
            raise ValueError('widget_title_invalid')
        if (not isinstance(self.kind, str) or self.kind not in KINDS
                or not isinstance(self.component, str) or not COMPONENT.fullmatch(self.component)
                or not isinstance(self.server_method, str) or not SERVER_METHOD.fullmatch(self.server_method)):
            raise ValueError('widget_handler_invalid')
        if (not isinstance(self.role_codes, tuple) or not self.role_codes
                or any(not isinstance(code, str) or code not in ROLE_CODES for code in self.role_codes)
                or len(set(self.role_codes)) != len(self.role_codes)):
            raise ValueError('widget_roles_invalid')


@dataclass(frozen=True)
class HomeNumber:
    key: str
    server_method: str
    role_codes: tuple[str, ...]

    def __post_init__(self):
        if not KEY.fullmatch(self.key) or not SERVER_METHOD.fullmatch(self.server_method):
            raise ValueError('home_number_invalid')
        if not self.role_codes or not set(self.role_codes) <= ROLE_CODES:
            raise ValueError('widget_roles_invalid')


class WidgetRegistry:
    def __init__(self):
        self._entries = {}

    def register(self, module, widgets):
        items = {}
        for widget in widgets:
            if widget.key in items or widget.key in self._entries:
                raise ValueError('widget_key_duplicate')
            items[widget.key] = (module, widget)
        self._entries.update(items)

    def installed(self, modules):
        return {key: widget for key, (module, widget) in self._entries.items() if module in modules}


REGISTRY = WidgetRegistry()
NUMBERS = WidgetRegistry()


def register_module_widgets(module, widgets):
    REGISTRY.register(module, widgets)


def register_home_numbers(module, numbers):
    NUMBERS.register(module, numbers)


def validate_selection(keys, widgets, codes):
    if (not isinstance(keys, (list, tuple)) or any(not isinstance(key, str) for key in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError('widget_selection_invalid')
    codes = set(codes)
    for key in keys:
        if key not in widgets or not codes.intersection(widgets[key].role_codes):
            raise ValueError('widget_unavailable_for_role')
