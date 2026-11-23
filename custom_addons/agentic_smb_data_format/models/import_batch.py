from odoo import fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.agentic_smb.api.records import atomic, digest, now
from odoo.addons.agentic_smb.api.registries import emit_flow_event

from ..data_format_rules import TARGETS, undo_plan

_OPERATIONS = frozenset(('purchase.order', 'purchase.order.line', 'sale.order', 'sale.order.line', 'account.move', 'account.move.line',
                        'stock.picking', 'stock.move', 'stock.move.line', 'stock.quant', 'pos.order', 'pos.order.line', 'res.users',
                        'res.partner', 'product.supplierinfo', 'product.product', 'product.template', 'smb.rule.alias',
                        'smb.pos.sales.mapping', 'smb.replenishment.environment', 'smb.provider.connection'))


class DataImportBatch(models.Model):
    _name = 'smb.data.import.batch'
    _inherit = 'smb.control.record'
    _description = '업로드한 자료 묶음'
    _rec_name = 'filename'
    _order = 'id desc'

    filename = fields.Char(required=True, readonly=True)
    file_sha256 = fields.Char(required=True, readonly=True)
    target_model = fields.Char(required=True, readonly=True)
    imported_at = fields.Datetime(required=True, readonly=True)
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    session_ref = fields.Char(required=True, readonly=True)
    format_id = fields.Many2one('smb.data.format', readonly=True, ondelete='restrict', check_company=True)
    status = fields.Selection([('imported', '가져옴'), ('undone', '되돌림')], required=True, readonly=True, default='imported')
    line_ids = fields.One2many('smb.data.import.line', 'batch_id', readonly=True)
    undo_result = fields.Json(readonly=True)

    @atomic
    def _record(self, session, rows):
        batch = self._make(session.store_id, {'filename': session.filename, 'file_sha256': session.file_sha256,
            'target_model': session.target_model, 'imported_at': now(self.env), 'owner_id': self.env.uid,
            'session_ref': str(session.id), 'format_id': session.recognized_format_id.id, 'status': 'imported'})
        lines = self.env['smb.data.import.line']
        for row in rows:
            lines._make(session.store_id, dict(row, batch_id=batch.id))
        batch._event('data_import.applied', {'batch_ref': batch.public_id, 'rows': len(rows)})
        emit_flow_event(self.env, batch.store_id, 'data_format.batch_imported', batch.public_id)
        return batch

    def _undo_scope(self):
        self._scope(active=True)
        if (self.owner_id != self.env.user and not self.env.user.has_group('agentic_smb.group_smb_manager')
                and not self.env['smb.role.assignment']._has_function(self.env.user, self.company_id, 'R13', store=self.store_id)):
            raise AccessError(self.env._('본인이 가져온 자료이거나 이 사업장의 관리 권한이 필요합니다.'))
        name = self.target_model
        if name not in self.env or not (name in TARGETS or name.startswith('x_smb_')):
            raise UserError(self.env._('자료 종류를 찾을 수 없습니다.'))
        return self.env[name].with_context(allowed_company_ids=[self.company_id.id], active_test=False,
                                           mail_create_nosubscribe=True, mail_notify_force_send=False, tracking_disable=True)

    def _mentioned(self, target, ids, *, skip_variants=False):
        blocked = set()
        if not ids:
            return blocked
        links = self.env['ir.model.fields'].sudo().search([('relation', '=', target), ('model', 'in', sorted(_OPERATIONS)),
            ('ttype', 'in', ('many2one', 'many2many')), ('store', '=', True)])
        for link in links:
            if link.model not in self.env or (skip_variants and link.model == 'product.product' and link.name == 'product_tmpl_id'):
                continue
            model = self.env[link.model].sudo().with_context(active_test=False)
            domain = [(link.name, 'in', list(ids))]
            if model._name == target:
                domain.append(('id', 'not in', list(ids)))
            related = model.search(domain).mapped(link.name)
            blocked.update(ids & set(related.ids))
        return blocked

    def _undo_preview(self, *, locked=False):
        target = self._undo_scope()
        if self.status == 'undone':
            return self.undo_result
        lines = self.sudo().line_ids
        ids = set(lines.mapped('record_id'))
        records = target.browse(sorted(ids)).exists()
        if locked and records:
            records.lock_for_update()
            records.invalidate_recordset()
        new_ids = {line.record_id for line in lines if line.operation == 'created'}
        external = self._mentioned(target._name, new_ids, skip_variants=target._name == 'product.template')
        if target._name == 'product.template' and new_ids:
            variants = self.env['product.product'].sudo().with_context(active_test=False).search([('product_tmpl_id', 'in', list(new_ids))])
            if locked and variants:
                variants.lock_for_update()
            linked = self._mentioned('product.product', set(variants.ids))
            external.update(variants.browse(sorted(linked)).mapped('product_tmpl_id').ids)
        later = self.env['smb.data.import.line'].sudo().search([('batch_id', '!=', self.id), ('batch_id.status', '=', 'imported'),
            ('batch_id.target_model', '=', target._name), ('record_id', 'in', list(new_ids))])
        external.update(later.mapped('record_id'))
        blockers = {}
        by_id = {record.id: record for record in records}
        session_model = self.env['smb.data.import.session']
        for line in lines:
            record = by_id.get(line.record_id)
            if line.record_id in external:
                blockers[line.record_id] = '다른 업무에서 쓰고 있습니다.'
            elif not record:
                blockers[line.record_id] = '기록을 찾을 수 없습니다.'
            elif not record.has_access('read') or not record.has_access('unlink' if line.operation == 'created' else 'write'):
                blockers[line.record_id] = '현재 권한으로 되돌릴 수 없습니다.'
            elif session_model._snapshot(record, line.written or {}) != (line.written or {}):
                blockers[line.record_id] = '가져온 뒤 바뀐 값이 있습니다.'
            elif line.operation == 'created' and record.write_date and record.write_date.isoformat() != line.record_updated_at:
                blockers[line.record_id] = '가져온 뒤 수정된 기록입니다.'
        # A referenced row is kept. It may in turn need a second row in this same batch.
        kept = new_ids & blockers.keys()
        while kept:
            dependent = self._mentioned(target._name, new_ids - blockers.keys())
            if not dependent:
                break
            blockers.update(dict.fromkeys(dependent, '다른 업무에서 쓰고 있습니다.'))
            kept = dependent
        return undo_plan([{'record_id': line.record_id, 'row': line.row_number, 'operation': line.operation} for line in lines], blockers)

    @atomic
    def _undo(self, expected):
        target = self._undo_scope()
        self._lock()
        plan = self._undo_preview(locked=True)
        if self.status == 'undone':
            return plan
        if expected != digest(plan):
            raise UserError(self.env._('기록의 사용 상태가 바뀌었습니다. 되돌릴 내용을 다시 확인하세요.'))
        lines = {line.record_id: line for line in self.sudo().line_ids}
        for item in plan:
            if item['action'] == 'restore' and lines[item['record_id']].previous:
                target.browse(item['record_id']).write(lines[item['record_id']].previous)
        removing = [item['record_id'] for item in plan if item['action'] == 'delete']
        if removing:
            target.browse(removing).unlink()
        self.env['smb.data.schema.service']._hide_views(self.store_id, self.session_ref)
        self._set({'status': 'undone', 'undo_result': plan})
        self._event('data_import.undone', {'batch_ref': self.public_id, 'removed': len(removing), 'kept': sum(item['action'] == 'keep' for item in plan)})
        return plan

    def action_open_records(self):
        self._scope()
        return {'type': 'ir.actions.act_window', 'res_model': self.target_model, 'views': [(False, 'list'), (False, 'form')],
                'domain': [('id', 'in', self.sudo().line_ids.mapped('record_id'))], 'name': self.filename}

    def action_preview_undo(self):
        plan = self._undo_preview()
        preview = self.env['smb.data.import.undo'].create({'batch_id': self.id, 'proof': digest(plan),
            'summary': '\n'.join(f'{item["row"]}행 · {self._undo_label(item)}' for item in plan)})
        return {'type': 'ir.actions.act_window', 'res_model': preview._name, 'res_id': preview.id,
                'views': [(False, 'form')], 'target': 'new'}

    def _undo_label(self, item):
        return item['reason'] if item['action'] == 'keep' else '새 기록 삭제' if item['action'] == 'delete' else '이전 값 복원'


class DataImportLine(models.Model):
    _name = 'smb.data.import.line'
    _inherit = 'smb.control.record'
    _description = '가져온 한 행의 변경'
    _order = 'row_number'

    batch_id = fields.Many2one('smb.data.import.batch', required=True, readonly=True, ondelete='restrict', check_company=True)
    row_number = fields.Integer(required=True, readonly=True)
    record_id = fields.Integer(required=True, readonly=True)
    operation = fields.Selection([('created', '새로 만듦'), ('updated', '수정함')], required=True, readonly=True)
    previous = fields.Json(readonly=True)
    written = fields.Json(readonly=True)
    record_updated_at = fields.Char(readonly=True)


class DataImportUndo(models.TransientModel):
    _name = 'smb.data.import.undo'
    _description = '가져온 자료 되돌리기 확인'

    batch_id = fields.Many2one('smb.data.import.batch', required=True, readonly=True, ondelete='cascade')
    proof = fields.Char(required=True, readonly=True)
    summary = fields.Text(readonly=True)

    def action_undo(self):
        self.ensure_one()
        self.check_access('read')
        self.batch_id._undo(self.proof)
        return {'type': 'ir.actions.act_window_close'}
