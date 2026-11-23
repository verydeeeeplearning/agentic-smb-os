"""The Today view reads each widget only in its role's visible stores."""

from datetime import timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.addons.agentic_smb.api.display import term
from odoo.addons.agentic_smb.api.registries import (HOME_NUMBERS, Widget, home_numbers_for, register_module_widgets, widgets_for)

from ..home_contract import section


DECISIONS = 'workspace.decisions'
NUMBERS = 'workspace.numbers'
RUNS = 'workspace.runs'
TASKS = 'workspace.tasks'
OWNER_LAYOUT = (DECISIONS, NUMBERS, RUNS, TASKS)
NUMBER_KEYS = tuple(key for key, _title, _unit in HOME_NUMBERS)
ALL_ROLES = tuple(f'R{number}' for number in range(1, 14))
WIDGETS = (
    Widget(DECISIONS, '결정할 것', 'decision_cards', 'agentic_smb_workspace.Today', 'smb.home._decisions', ('R1', 'R2', 'R12', 'R13')),
    Widget(NUMBERS, '아침 숫자', 'number', 'agentic_smb_workspace.Today', 'smb.home._numbers', ('R1', 'R2', 'R3', 'R4', 'R7', 'R8', 'R10', 'R13')),
    Widget(RUNS, 'Agent가 한 일', 'list', 'agentic_smb_workspace.Today', 'smb.home._runs', ('R1', 'R2', 'R12', 'R13')),
    Widget(TASKS, '내 할 일', 'list', 'agentic_smb_workspace.Today', 'smb.home._tasks', ALL_ROLES),
)
register_module_widgets('agentic_smb_workspace', WIDGETS)

_PACK_RESULTS = {'verified': '결과를 확인했습니다.', 'failed': '완료하지 못했습니다.', 'stopped': '실행을 중지했습니다.',
                 'cancelled': '실행을 취소했습니다.'}
_REPLEN_RESULTS = {'verified': '재고를 확인했습니다.', 'blocked': '보호 조건에 따라 중지했습니다.',
                   'failed': '재고 보충을 끝내지 못했습니다.'}


def _form(model, record_id):
    return {'type': 'ir.actions.act_window', 'res_model': model, 'res_id': record_id,
            'views': [(False, 'form')], 'target': 'current'}


def _time(at, zone):
    return at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).strftime('%m/%d %H:%M') if at else ''


class Home(models.AbstractModel):
    _name = 'smb.home'
    _description = '오늘 업무'

    @api.model
    def _for_user(self):
        company = self.env.company
        stores = self.env['smb.store'].search([('company_id', '=', company.id)])
        roles = self.env['smb.role.assignment'].search([
            ('user_id', '=', self.env.uid), ('company_id', '=', company.id),
            ('active', '=', True), ('template_id.active', '=', True),
        ])
        widgets = widgets_for(self.env)
        plans = {}
        for assignment in roles.sorted(lambda row: ('R1' not in row.template_id.function_ids.mapped('code'), row.id)):
            template = assignment.template_id
            codes = set(template.function_ids.mapped('code'))
            scope = stores if template.scope == 'company' else stores & assignment.store_ids
            for key in template.widget_keys or ():
                widget = widgets.get(key)
                if widget and codes.intersection(widget.role_codes):
                    plans.setdefault(key, []).append((scope, codes, template.home_number_keys))

        result = []
        stamp = fields.Datetime.now()
        inbox_stores = {store.id for scope, _codes, _numbers in plans.get(DECISIONS, ()) for store in scope}
        home_env = self.with_context(home_inbox_stores=tuple(inbox_stores)).env
        for key, roles_by_widget in plans.items():
            widget = widgets[key]
            covered = stores.browse()
            for scope, _codes, _numbers in roles_by_widget:
                covered |= scope
            model, method = widget.server_method.rsplit('.', 1)
            values = getattr(home_env[model], method)(covered, roles_by_widget, stamp)
            result.append(section(key, self.env._(widget.title), widget.kind, **values))
        site = term(self.env, 'site')
        heading = (self.env._('%(name)s %(site)s', name=stores.name, site=site) if len(stores) == 1 else
                   self.env._('%(site)s %(count)s곳', site=site, count=len(stores)))
        return {'site_label': heading, 'sections': result}

    def _decisions(self, stores, _roles, stamp):
        domain = [('user_id', '=', self.env.uid), ('store_id', 'in', stores.ids), ('activity_ids', '!=', False),
                  ('acknowledged_at', '=', False), '|', ('snoozed_until', '=', False), ('snoozed_until', '<=', stamp)]
        rows = []
        count = 0
        notices = self.env['smb.decision.notice'].search(domain, order='id desc')
        for notice in notices:
            card = notice._source_card()
            if not card or card.status not in ('open', 'pending', 'expired'):
                continue
            count += 1
            if len(rows) < 3:
                due = self.env._('%(time)s까지', time=_time(card.expires_at, card.timezone)) if card.expires_at else ''
                text = ' · '.join(part for part in (due, card.expiry_text or card.impact or card.reason) if part)
                action = {'type': 'ir.actions.act_window', 'name': self.env._('결정함'), 'res_model': notice._name,
                          'domain': [('id', '=', notice.id)], 'views': [(False, 'kanban'), (False, 'form')],
                          'target': 'current'}
                rows.append({'id': notice.id, 'title': card.question, 'detail': text,
                             'action': action})
        return {'items': rows, 'count': count, 'action': 'agentic_smb_workspace.decision_notice_action'}

    def _numbers(self, stores, roles, stamp):
        handlers = home_numbers_for(self.env)
        labels = {key: (title, unit) for key, title, unit in HOME_NUMBERS}
        rows = []
        selected = roles[0][2] or NUMBER_KEYS
        for key in selected:
            title, unit = labels[key]
            provider = handlers.get(key)
            covered = stores.browse()
            if provider:
                for scope, codes, _numbers in roles:
                    if codes.intersection(provider.role_codes):
                        covered |= scope
            row = {'id': key, 'title': self.env._(title), 'value': None, 'unit': self.env._(unit)}
            if covered:
                model, method = provider.server_method.rsplit('.', 1)
                try:
                    row.update(getattr(self.env[model], method)(covered, stamp))
                except AccessError:
                    pass
            rows.append(row)
        return {'items': rows}

    def _runs(self, stores, _roles, _stamp):
        pack_runs = self.env['smb.pack.run'].search([
            ('store_id', 'in', stores.ids), ('finished_at', '!=', False)], order='finished_at desc, id desc', limit=4)
        rows = [(run.finished_at, f'pack:{run.id}', run.version_id.name or run.pack_ref,
                 _PACK_RESULTS.get(run.status, '실행을 마쳤습니다.'), run) for run in pack_runs]
        if 'smb.replenishment.run' in self.env:
            repl = self.env['smb.replenishment.run'].search([
                ('store_id', 'in', stores.ids), ('finished_at', '!=', False)], order='finished_at desc, id desc', limit=4)
            rows.extend((run.finished_at, f'stock:{run.id}', run.task_id.name,
                         _REPLEN_RESULTS.get(run.status, '재고 확인을 마쳤습니다.'), run) for run in repl)
        rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return {'items': [{'id': key, 'title': title, 'detail': f'{_time(at, run.store_id.timezone)} · {self.env._(text)}',
                           'action': _form(run._name, run.id)} for at, key, title, text, run in rows[:4]]}

    def _tasks(self, stores, _roles, stamp):
        domain = [('user_id', '=', self.env.uid), ('active', '=', True)]
        activities = self.env['mail.activity'].search(domain, order='date_deadline, id')
        inbox_stores = self.env.context.get('home_inbox_stores', ())
        rows = []
        for activity in activities:
            if activity.res_model:
                document = self.env[activity.res_model].browse(activity.res_id).exists()
                if not document or not document.has_access('read'):
                    continue
                site = document if document._name == 'smb.store' else document.store_id if 'store_id' in document._fields else None
                if site and site not in stores:
                    continue
                if document._name == 'smb.decision.notice' and site.id in inbox_stores:
                    continue
                if 'company_id' in document._fields and document.company_id and document.company_id != self.env.company:
                    continue
            deadline = activity.date_deadline
            today = fields.Date.context_today(self, timestamp=stamp)
            detail = (self.env._('오늘까지') if deadline == today else
                      self.env._('%(date)s까지', date=deadline.strftime('%m/%d')) if deadline else '')
            rows.append({'id': activity.id, 'title': activity.summary or activity.activity_type_id.display_name,
                         'detail': detail, 'action': activity.action_open_document()})
            if len(rows) == 5:
                break
        return {'items': rows}
