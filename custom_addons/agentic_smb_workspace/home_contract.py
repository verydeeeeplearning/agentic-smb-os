"""The public Today response shape, independent of Odoo."""

KINDS = frozenset({'count', 'list', 'number', 'decision_cards'})


def section(key, title, kind, items, **metadata):
    if kind not in KINDS or not isinstance(items, (list, tuple)) or any(not isinstance(item, dict) for item in items):
        raise ValueError('home_section_invalid')
    if kind == 'number' and len(items) != 3:
        raise ValueError('home_number_count_invalid')
    if kind == 'decision_cards':
        count = metadata.get('count')
        if type(count) is not int or count < len(items) or len(items) > 3:
            raise ValueError('home_decision_count_invalid')
    return {'key': key, 'title': title, 'kind': kind, 'items': list(items), **metadata}
