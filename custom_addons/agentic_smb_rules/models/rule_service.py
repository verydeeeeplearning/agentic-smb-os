from decimal import Decimal, localcontext

from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, digest, now, role

from ..rule_logic import CONFIRMED, RETIRED, convert_quantity, decimal_value, hint_date, interpret_hint, normalize


class RuleService(models.AbstractModel):
    _name = 'smb.rule.service'
    _description = '업무 규칙 읽기'

    @api.model
    def _store(self, store):
        role(self.env, 'user')
        store = store.with_env(self.env)
        store.ensure_one()
        store.check_access('read')
        if not store.active or store.company_id not in self.env.companies or self.env.user not in store.sudo().member_ids:
            raise ControlError('store_unavailable', 403)
        return store

    @api.model
    def _read_rule(self, model, store, domain, as_of=None):
        base = [('store_id', '=', store.id), *domain]
        if as_of is None:
            base.append(('status', '=', CONFIRMED))
            return self.env[model].search(base, limit=1)
        at = fields.Datetime.to_datetime(as_of)
        base += [('status', 'in', (CONFIRMED, RETIRED)), ('effective_from', '<=', at),
                 '|', ('retired_at', '=', False), ('retired_at', '>=', at)]
        # Datetime domains round their comparisons to seconds.
        return self.env[model].search(base).filtered(
            lambda record: record.effective_from <= at and (not record.retired_at or at < record.retired_at))[:1]

    @api.model
    def resolve(self, store, source_kind, raw_term, *, source_ref=False, match_kind='text', as_of=None):
        store = self._store(store)
        if match_kind not in ('code', 'text'):
            raise ControlError('rule_alias_invalid', 422)
        try:
            normalized = normalize(raw_term, code=match_kind == 'code')
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        domain = [('source_kind', '=', source_kind), ('match_kind', '=', match_kind), ('normalized_term', '=', normalized)]
        found = self.env['smb.rule.alias']
        if source_ref:
            found = self._read_rule('smb.rule.alias', store, [*domain, ('source_ref', '=', source_ref)], as_of)
        if not found:
            found = self._read_rule('smb.rule.alias', store, [*domain, ('source_ref', '=', False)], as_of)
        if not found:
            return {'value': None, 'rule_ref': None}
        target = found.product_id or found.partner_id or found.uom_id
        if not target.active or not target.has_access('read'):
            return {'value': None, 'rule_ref': None}
        return {'value': {'model': target._name, 'id': target.id, 'rate': found.rate or None},
                'rule_ref': found.public_id, 'revision': found.revision}

    @api.model
    def _confirmed_aliases(self, store, source_kind, source_ref, *, match_kind):
        if not self.env.su:
            store = self._store(store)
        rows = self.env['smb.rule.alias'].search([('store_id', '=', store.id), ('source_kind', '=', source_kind),
            ('source_ref', 'in', [source_ref, False]), ('match_kind', '=', match_kind), ('status', '=', CONFIRMED)])
        by_code = {}
        for record in rows.sorted(key=lambda item: not item.source_ref):
            by_code.setdefault(record.normalized_term, record)
        return by_code

    @api.model
    def convert(self, store, quantity, from_uom, to_uom, *, as_of=None):
        store = self._store(store)
        from_uom = from_uom.with_env(self.env)
        to_uom = to_uom.with_env(self.env)
        for unit in (from_uom, to_uom):
            unit.ensure_one()
            unit.check_access('read')
            if not unit.active:
                raise ControlError('rule_unit_invalid', 422)
        found = self._read_rule('smb.rule.unit', store, [('rule_key', '=', digest([from_uom.id, to_uom.id]))], as_of)
        try:
            if found:
                return {'value': convert_quantity(quantity, found.rate), 'rule_ref': found.public_id, 'revision': found.revision}
            if from_uom.parent_path.split('/')[0] != to_uom.parent_path.split('/')[0]:
                raise ValueError('rule_unit_unknown')
            with localcontext() as context:
                context.prec = 36
                amount = decimal_value(quantity) * Decimal(str(from_uom.factor)) / Decimal(str(to_uom.factor))
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        return {'value': format(amount, 'f'), 'rule_ref': None}

    @api.model
    def value(self, store, key, *, scope_ref=None, as_of=None):
        store = self._store(store)
        values = self.env['smb.rule.value']
        declaration = values._declaration(key)
        reference = values._validate_scope(store, declaration, scope_ref)
        found = self._read_rule('smb.rule.value', store, [('value_key', '=', key), ('scope_ref', '=', reference)], as_of)
        return {'value': found.value_data if found else declaration['default'], 'rule_ref': found.public_id or None,
                'revision': found.revision or None}

    @api.model
    def interpret(self, store, text, *, as_of=None):
        result = self.value(store, 'intake.word', as_of=as_of)
        try:
            return {**result, 'value': interpret_hint(text, result['value'] or {})}
        except ValueError:
            return {**result, 'value': None}

    @api.model
    def interpret_many(self, store, terms, today):
        result = self.value(store, 'intake.word')
        for position, text in terms:
            try:
                hint = interpret_hint(text, result['value'] or {})
            except ValueError:
                continue
            if not hint:
                continue
            if hint['kind'] == 'won':
                yield {'row': position, 'amount_minor': hint['amount_minor'], 'rule_ref': result['rule_ref'], 'revision': result['revision']}
            elif day := hint_date(hint, today):
                yield {'row': position, 'date': day.isoformat(), 'approximate': hint['kind'] == 'approximate_day',
                       'rule_ref': result['rule_ref'], 'revision': result['revision']}

    @api.model
    def explode(self, store, product_id, quantity, options=()):
        store = self._store(store)
        if type(product_id) is not int or not isinstance(options, (list, tuple)) or len(options) > 20:
            raise ControlError('rule_recipe_input_invalid', 422)
        try:
            requested = decimal_value(quantity, positive=True)
            selected = {normalize(option) for option in options}
        except ValueError as error:
            raise ControlError('rule_recipe_input_invalid', 422) from error
        recipe = self.value(store, 'recipe.components', scope_ref=str(product_id))
        if not recipe['value']:
            raise ControlError('rule_recipe_unavailable', 422)
        lines = recipe['value']['lines']
        self.env['smb.rule.value']._recipe_components(store, lines)
        known = {normalize(line['option']) for line in lines if 'option' in line}
        if selected - known:
            raise ControlError('rule_recipe_option_unknown', 422)
        with localcontext() as context:
            context.prec = 48
            yield_qty = decimal_value(recipe['value']['yield'], positive=True)
            amounts = {}
            for line in lines:
                if 'option' in line and normalize(line['option']) not in selected:
                    continue
                key = line['product_id'], line['uom_id']
                amounts[key] = amounts.get(key, Decimal(0)) + decimal_value(line['quantity']) * requested / yield_qty
        return {'rows': [{'product_id': product, 'uom_id': unit, 'quantity': format(amount, 'f')}
                         for (product, unit), amount in sorted(amounts.items())],
                'rule_ref': recipe['rule_ref'], 'revision': recipe['revision']}

    @api.model
    def save_import_hint(self, store, raw, meaning, key):
        store = self._store(store)
        values = self.value(store, 'intake.word')['value'] or {}
        proposal = self.env['smb.rule.value']._propose(store, {'value_key': 'intake.word',
            'value_data': {**values, normalize(raw): meaning}}, key, via='import')
        return self._confirm_import_rule(proposal)

    @api.model
    def save_import_alias(self, store, raw, partner, key):
        store = self._store(store)
        partner.ensure_one()
        proposal = self.env['smb.rule.alias']._propose(store, {'source_kind': 'import_value', 'match_kind': 'text',
            'raw_term': raw, 'partner_id': partner.id}, key, via='import')
        return self._confirm_import_rule(proposal)

    def _confirm_import_rule(self, proposal):
        if self.env.user.has_group('agentic_smb.group_smb_manager'):
            if proposal._requires_owner():
                raise ControlError('rule_owner_required', 403)
            proposal._confirm()
        return proposal

    @api.model
    def _record_use(self, record):
        record = record.sudo()
        record._lock()
        record._set({'last_used_at': now(self.env), 'application_count': record.application_count + 1})
