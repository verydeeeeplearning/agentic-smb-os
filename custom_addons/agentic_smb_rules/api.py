"""Registrations contributed by Store OS product modules."""

from .models.rule_declaration import register_rule_declarations, rule_observer

__all__ = ('register_rule_declarations', 'rule_observer')
