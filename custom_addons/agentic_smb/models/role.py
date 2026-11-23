from odoo import Command, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import SQL

from .. import function_scope_rules, role_rules
from ..config_contract import config_validator
from ..widget_contract import validate_selection
from .control_record import ControlError, atomic, digest, identifier
from .tool_pack import installed_modules


@config_validator('role_assignment')
def _validate_role_assignment(item):
    assignment = item.env['smb.role.assignment'].sudo().browse(item.source_id).exists()
    if not assignment or assignment.company_id != item.company_id:
        return ('role_source_missing',)
    if not assignment.active or not assignment.user_id.active or assignment.user_id.share:
        return ('role_user_unavailable',)
    if not assignment.template_id.active or assignment.template_id.company_id != item.company_id:
        return ('role_template_unavailable',)
    if not item.store_id.active or item.store_id not in assignment._covered_stores() or assignment.user_id not in item.store_id.sudo().member_ids:
        return ('role_store_unavailable',)
    installed = installed_modules(item.env)
    if any(xmlid.partition('.')[0] in installed and not item.env.ref(xmlid, raise_if_not_found=False)
           for function in assignment.template_id.function_ids for xmlid in function.group_xmlids):
        return ('role_group_unavailable',)
    return ()


class JobFunction(models.Model):
    _name = 'smb.job.function'
    _description = '업무 기능'
    _order = 'sequence, id'

    code = fields.Char(required=True, readonly=True)
    key = fields.Char(required=True, readonly=True)
    name = fields.Char(required=True, readonly=True, translate=True)
    custom_name = fields.Char()
    marker_group_id = fields.Many2one('res.groups', required=True, readonly=True, ondelete='restrict')
    group_xmlids = fields.Json(required=True, readonly=True)
    required_modules = fields.Json(readonly=True)
    sequence = fields.Integer(readonly=True)

    _code_unique = models.Constraint('UNIQUE(code)', 'Each job function code is unique.')
    _key_unique = models.Constraint('UNIQUE(key)', 'Each job function key is unique.')

    @api.model
    def _require(self, user, store, keys, stage):
        error = {'admit': 'requester_function_missing', 'call': 'requester_function_revoked',
                 'decide': 'decider_function_missing'}[stage]
        if not user or not store:
            raise ControlError(error, 403)
        store, user = store.sudo(), user.sudo()
        company = store.company_id
        if (not store.active or not user.active or user.share or user.login.startswith('svc_')
                or company not in user.company_ids or user not in store.member_ids):
            raise ControlError(error, 403)
        functions = self.sudo().search(['|', ('key', 'in', list(keys)), ('code', 'in', list(keys))])
        grants = self.env['smb.role.assignment']._active_roles(company, user).filtered(
            lambda row: row.template_id.active and (row.template_id.scope == 'company' or store in row.store_ids))
        groups = set(user.with_user(user)._get_group_ids())
        held = (functions & grants.template_id.function_ids).filtered(lambda fn: fn.marker_group_id.id in groups)
        if function_scope_rules.missing(keys, (*held.mapped('key'), *held.mapped('code'))):
            raise ControlError(error, 403)


    @api.model_create_multi
    def create(self, values):
        if not (self.env.su and self.env.context.get('install_mode')):
            raise AccessError(self.env._('Job functions are installed with Store OS.'))
        return super().create(values)

    def write(self, values):
        if not (self.env.su and self.env.context.get('install_mode')):
            if set(values) != {'custom_name'} or not self.env.user.has_group('agentic_smb.group_smb_role_admin'):
                raise AccessError(self.env._('Only role administrators can change the custom title.'))
        return super().write(values)

    @api.ondelete(at_uninstall=False)
    def _keep_catalog(self):
        raise AccessError(self.env._('Job functions cannot be removed.'))

    @api.depends('name', 'custom_name')
    def _compute_display_name(self):
        for function in self:
            function.display_name = function.custom_name or function.name


class RoleTemplate(models.Model):
    _name = 'smb.role.template'
    _description = '역할 템플릿'
    _check_company_auto = True
    _order = 'name, id'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company,
                                 index=True, ondelete='restrict')
    scope = fields.Selection([('company', '전체 사업장'), ('sites', '지정한 사업장')], required=True, default='sites')
    function_ids = fields.Many2many('smb.job.function', required=True)
    widget_keys = fields.Json(default=list, readonly=True)
    is_owner_template = fields.Boolean(readonly=True)
    active = fields.Boolean(default=True)

    @atomic
    def _set_functions(self, functions):
        self.ensure_one()
        assignments = self.env['smb.role.assignment']
        company = assignments._lock_company(self.company_id)
        template = self.sudo()
        functions = functions.sudo().exists()
        codes = set(template.function_ids.mapped('code')) | set(functions.mapped('code'))
        assignments._require_actor(company, codes)
        if not functions or template.is_owner_template and not role_rules.PROTECTED_CODES <= set(functions.mapped('code')):
            raise ControlError('invalid_role_functions', 422)
        active = assignments.sudo().search([('template_id', '=', template.id), ('active', '=', True)])
        if role_rules.OWNER not in functions.mapped('code'):
            assignments._guard_last_owner(company, active)
        template._check_widget_selection(template.widget_keys or [], functions)
        template.write({'function_ids': [Command.set(functions.ids)]})
        assignments._sync_users(active.user_id)

    def _check_widget_selection(self, keys, functions):
        from ..api.registries import widgets_for

        try:
            validate_selection(keys, widgets_for(self.env), functions.mapped('code'))
        except ValueError as error:
            raise ControlError(str(error), 422) from error

    @atomic
    def _set_widgets(self, keys):
        self.ensure_one()
        assignments = self.env['smb.role.assignment']
        company = assignments._lock_company(self.company_id)
        template = self.sudo()
        assignments._require_actor(company, template.function_ids.mapped('code'))
        template._check_widget_selection(keys, template.function_ids)
        template.write({'widget_keys': keys})


class RoleAssignment(models.Model):
    _name = 'smb.role.assignment'
    _description = '직원 역할 지정'
    _check_company_auto = True
    _order = 'company_id, user_id, id'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='restrict')
    user_id = fields.Many2one('res.users', required=True, readonly=True, index=True, ondelete='restrict')
    template_id = fields.Many2one('smb.role.template', required=True, readonly=True, check_company=True, ondelete='restrict')
    store_ids = fields.Many2many('smb.store', 'smb_role_assignment_store_rel', 'assignment_id', 'store_id', check_company=True,
                                 readonly=True, string='지정한 사업장')
    linked_store_ids = fields.Many2many('smb.store', 'smb_role_assignment_link_rel', 'assignment_id', 'store_id', check_company=True,
                                        readonly=True)
    granted_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    granted_at = fields.Datetime(readonly=True)
    grant_requests = fields.Json(readonly=True, groups='base.group_no_one')
    active = fields.Boolean(default=True, readonly=True)

    _assignment_unique = models.Constraint('UNIQUE(company_id, user_id, template_id)', 'This employee already has this template.')

    @api.model
    def _lock_company(self, company):
        company.ensure_one()
        if not self.env.su and company not in self.env.companies:
            raise ControlError('role_company_unavailable', 403)
        company.sudo().lock_for_update(allow_referencing=True)
        return company

    @api.model
    def _active_roles(self, company, user=None):
        domain = [('company_id', '=', company.id), ('active', '=', True)]
        if user:
            domain.append(('user_id', '=', user.id))
        return self.sudo().search(domain)

    @api.model
    def _has_function(self, user, company, code, *, store=None):
        person = user.sudo()
        if (not person.active or person.share or company not in person.company_ids
                or person.login.startswith('svc_')):
            return False
        return any(
            code in assignment.template_id.function_ids.mapped('code')
            and (assignment.template_id.scope == 'company' or (store and store in assignment.store_ids))
            for assignment in self._active_roles(company, person)
        )

    @api.model
    def _require_actor(self, company, codes, *, stores=None):
        if self.env.su:
            return
        actor_roles = self._active_roles(company, self.env.user)
        admin_roles = actor_roles.filtered(lambda role: role_rules.ROLE_ADMIN in role.template_id.function_ids.mapped('code'))
        owner_roles = actor_roles.filtered(lambda role: role_rules.OWNER in role.template_id.function_ids.mapped('code'))
        error = role_rules.check_actor(
            manages_roles=bool(admin_roles) and self.env.user.has_group('agentic_smb.group_smb_role_admin'),
            is_owner=bool(owner_roles), codes=codes,
        )
        if error:
            raise ControlError(error, 403)
        for roles in (admin_roles, owner_roles) if role_rules.PROTECTED_CODES & set(codes) else (admin_roles,):
            if 'company' not in roles.template_id.mapped('scope') and (
                    not stores or not set(stores.ids) <= set(roles.store_ids.ids)):
                raise ControlError('role_store_scope_unavailable', 403)

    @api.model
    def _guard_last_owner(self, company, removing):
        owners = self._active_roles(company).filtered(
            lambda assignment: assignment.user_id.active and role_rules.OWNER in assignment.template_id.function_ids.mapped('code'))
        if owners & removing and not owners - removing:
            raise ControlError('last_owner_role', 409)

    @api.model
    def _group_ids(self, xmlids):
        groups = self.env['res.groups'].sudo()
        for name in set(xmlids):
            group = self.env.ref(name, raise_if_not_found=False)
            if group:
                groups |= group.sudo()
        return groups

    @api.model
    def _sync_users(self, users, *, revoked=False):
        functions = self.env['smb.job.function'].sudo().search([])
        managed = self._group_ids(role_rules.MANAGED_BASE_GROUPS | {name for function in functions for name in function.group_xmlids})
        managed |= functions.marker_group_id
        forbidden = self._group_ids(role_rules.FORBIDDEN_GROUPS)
        changed = False
        for user in users.sudo().sorted('id'):
            user.lock_for_update(allow_referencing=True)
            assigned = self.sudo().search([('user_id', '=', user.id), ('active', '=', True)])
            if not assigned and not revoked:
                continue
            chosen = assigned.template_id.function_ids
            desired = self._group_ids({name for func in chosen for name in func.group_xmlids}) | chosen.marker_group_id
            if (desired | desired.all_implied_ids) & forbidden:
                raise ControlError('role_group_forbidden', 403)
            groups = role_rules.adjusted_groups(user.group_ids, desired, managed)
            if groups != user.group_ids:
                user.write({'group_ids': [Command.set(groups.ids)]})
                changed = True
        return changed

    def _covered_stores(self):
        self.ensure_one()
        if self.template_id.scope == 'company':
            return self.env['smb.store'].sudo().search([('company_id', '=', self.company_id.id)])
        return self.store_ids

    def _track_configuration(self):
        self.ensure_one()
        assignment = self.sudo()
        configs = self.env['smb.config.item'].sudo()
        rows = configs.search([('kind', '=', 'role_assignment'), ('source_model', '=', self._name), ('source_id', '=', self.id),
                               ('state', '=', 'active')])
        stores = assignment._covered_stores().sudo().filtered('active') if assignment.active else self.env['smb.store'].sudo()
        if stores:
            payload = {'model': self._name, 'id': self.id, 'user_id': assignment.user_id.id,
                       'template_id': assignment.template_id.id, 'store_ids': sorted(assignment.store_ids.ids)}
            for store in stores.sorted('id'):
                configs._track_source(store, 'role_assignment', f'role:{self.id}', payload, assignment)
        for row in rows.filtered(lambda item: item.store_id not in stores):
            row._retire()

    def _add_membership(self, stores):
        self.ensure_one()
        new = stores.sudo().filtered(lambda store: self.user_id not in store.member_ids)
        if not new:
            return False
        new.write({'member_ids': [Command.link(self.user_id.id)]})
        self.sudo().write({'linked_store_ids': [Command.link(store.id) for store in new]})
        return True

    def _remove_membership(self, stores):
        self.ensure_one()
        others = self._active_roles(self.company_id, self.user_id) - self
        for store in self.linked_store_ids & stores:
            successor = others.filtered(lambda role: store in role._covered_stores())[:1]
            if successor:
                successor.sudo().write({'linked_store_ids': [Command.link(store.id)]})
            else:
                store.sudo().write({'member_ids': [Command.unlink(self.user_id.id)]})
            self.sudo().write({'linked_store_ids': [Command.unlink(store.id)]})

    @api.model
    def _assignment(self, company, user, template, stores, requests=None):
        roles = self.sudo().with_context(active_test=False)
        added = roles.search([('company_id', '=', company.id), ('user_id', '=', user.id), ('template_id', '=', template.id)], limit=1)
        previous = added._covered_stores() if added and added.active else self.env['smb.store'].sudo()
        values = {'active': True, 'store_ids': [Command.set(stores.ids)], 'granted_by_id': self.env.uid, 'granted_at': fields.Datetime.now()}
        if requests:
            values['grant_requests'] = {**(added.grant_requests or {}), **requests} if added else requests
        if added:
            added.write(values)
        else:
            added = roles.create(dict(values, company_id=company.id, user_id=user.id, template_id=template.id))
        covered = added._covered_stores()
        added._remove_membership(previous - covered)
        added._add_membership(covered)
        self._sync_users(user)
        added.with_env(self.env)._track_configuration()
        return added.with_env(self.env)

    @atomic
    def _grant(self, user, template, stores, key):
        template = template.sudo().exists()
        user = user.sudo().exists()
        template.ensure_one()
        user.ensure_one()
        company = self._lock_company(template.company_id)
        codes = template.function_ids.mapped('code')
        error = role_rules.check_assignment(login=user.login, internal=user.active and not user.share, scope=template.scope)
        if error or company not in user.company_ids or not template.active:
            raise ControlError(error or 'role_assignment_unavailable', 403)
        stores = stores.sudo().exists()
        if (any(store.company_id != company or not store.active for store in stores)
                or (template.scope == 'company' and stores) or (template.scope == 'sites' and not stores)):
            raise ControlError('role_store_scope_invalid', 422)
        self._require_actor(company, codes, stores=stores)
        current = self._active_roles(company, user).filtered(lambda assignment: assignment.template_id == template)
        if current:
            self._require_actor(company, codes, stores=current.store_ids)

        request = digest([self.env.uid, identifier(key)])
        filed = digest([user.id, template.id, sorted(stores.ids)])
        self.flush_model(['grant_requests'])
        self.env.cr.execute(SQL(
            'SELECT id FROM smb_role_assignment WHERE company_id = %s AND grant_requests ? %s', company.id, request))
        previous = self.sudo().browse(self.env.cr.fetchone()[0]) if self.env.cr.rowcount else self.sudo()
        if previous:
            if previous.grant_requests[request] != filed:
                raise ControlError('role_request_conflict')
            return previous.with_env(self.env)
        return self._assignment(company, user, template, stores, {request: filed})

    @atomic
    def _revoke(self):
        self.ensure_one()
        record = self.sudo().exists()
        record.ensure_one()
        company = self._lock_company(record.company_id)
        self._require_actor(company, record.template_id.function_ids.mapped('code'), stores=record.store_ids)
        if not record.active:
            return record.with_env(self.env)
        self._guard_last_owner(company, record)
        record._remove_membership(record.linked_store_ids)
        record.write({'active': False})
        self._sync_users(record.user_id, revoked=True)
        record.with_env(self.env)._track_configuration()
        return record.with_env(self.env)

    @api.model
    def _link_new_stores(self, stores):
        for store in stores.sudo():
            self._lock_company(store.company_id)
            for assignment in self._active_roles(store.company_id).filtered(
                    lambda role: role.template_id.scope == 'company' and role.user_id.active):
                assignment._add_membership(store)
                assignment.with_env(self.env)._track_configuration()

    @api.model
    def _owner_template(self, company):
        templates = self.env['smb.role.template'].sudo()
        template = templates.search([('company_id', '=', company.id), ('is_owner_template', '=', True)], limit=1)
        if template:
            return template
        seed = self.env.ref('agentic_smb.role_template_owner').sudo()
        return templates.create({'company_id': company.id, 'name': seed.name, 'scope': 'company',
                                 'is_owner_template': True, 'function_ids': [Command.set(seed.function_ids.ids)]})

    @api.model
    @atomic
    def _ensure_owner(self, owner=None):
        if not self.env.su:
            raise ControlError('owner_setup_internal', 403)
        changed = False
        empty_stores = self.env['smb.store']
        companies = owner.company_ids if owner else self.env['res.company'].search([])
        for company in companies.sorted('id'):
            self._lock_company(company)
            active = self._active_roles(company)
            if any(role.user_id.active and role_rules.OWNER in role.template_id.function_ids.mapped('code') for role in active):
                changed = self._sync_users(active.user_id) or changed
                continue
            target = owner or self.env.ref('base.user_admin')
            if (not target.active or target.share or target.login.startswith('svc_') or company not in target.company_ids):
                if owner:
                    raise ControlError('owner_account_required')
                existing = self.env['res.users'].search([('company_ids', 'in', company.id), ('share', '=', False)])
                target = existing.filtered(lambda user: not user.login.startswith('svc_')
                                           and user.has_group('agentic_smb.group_smb_manager'))[:1]
            if not target:
                raise ControlError('owner_account_required')
            self._assignment(company, target, self._owner_template(company), empty_stores)
            changed = True
        return 'changed' if changed else 'unchanged'


    @api.model
    @atomic
    def _adopt_existing_users(self):
        if not self.env.su:
            raise ControlError('role_adoption_internal', 403)
        roles = self.env['smb.job.function'].sudo()
        markers = roles.search([]).marker_group_id
        templates = self.env['smb.role.template'].sudo()
        stores = self.env['smb.store'].sudo()
        root = self.env.ref('base.user_root')
        report = {'adopted': [], 'unchanged': [], 'skipped': []}
        for company in self.env['res.company'].search([], order='id'):
            self._lock_company(company)
            users = self.env['res.users'].search([('company_ids', 'in', company.id), ('share', '=', False)], order='id') - root
            for user in users:
                if user.login.startswith('svc_'):
                    continue
                if self._active_roles(company, user):
                    report['unchanged'].append((company.id, user.id))
                    continue
                code = role_rules.existing_function(
                    replenishment_manager=bool(self.env.ref('agentic_smb_replenishment.group_replenishment_manager', raise_if_not_found=False)
                                               and user.has_group('agentic_smb_replenishment.group_replenishment_manager')),
                    store_manager=user.has_group('agentic_smb.group_smb_manager'),
                )
                if not code:
                    report['skipped'].append((company.id, user.id, 'no_equivalent_role'))
                    continue
                before = user.all_group_ids - markers
                function = roles.search([('code', '=', code)], limit=1)
                name = self.env._('기존 대표 권한') if code == role_rules.OWNER else self.env._('관리 책임')
                try:
                    with self.env.cr.savepoint():
                        template = templates.search([('company_id', '=', company.id), ('name', '=', name), ('scope', '=', 'sites')])
                        template = template.filtered(lambda item: item.function_ids == function)[:1]
                        if not template:
                            template = templates.create({'company_id': company.id, 'name': name, 'scope': 'sites',
                                                         'function_ids': [Command.set(function.ids)]})
                        covered = stores.search([('company_id', '=', company.id), ('member_ids', 'in', user.id)])
                        self._assignment(company, user, template, covered)
                        if user.all_group_ids - markers != before:
                            raise ControlError('legacy_role_group_change')
                except ControlError as error:
                    if error.code != 'legacy_role_group_change':
                        raise
                    report['skipped'].append((company.id, user.id, error.code))
                else:
                    report['adopted'].append((company.id, user.id))
        return report
