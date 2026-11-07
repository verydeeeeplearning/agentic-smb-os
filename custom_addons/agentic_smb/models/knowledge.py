import hashlib
import unicodedata
from pathlib import PurePath

from lxml import html

from odoo import Command, fields, models
from odoo.tools import SQL, html2plaintext
from odoo.tools.binary import BinaryBytes

from .control_record import ControlError, atomic, digest, identifier, lookup, now, remember, role

CONVERTER = 'utf8-html-text-1'
CHUNK_PROFILE = 'chars-800-overlap-80@1'
RETRIEVAL_PROFILE = 'pg-simple-fts@1'


def text_hash(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def normalized_text(value):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 128000 or any(ord(c) < 32 and c not in '\n\r\t' for c in value):
        raise ControlError('invalid_document_text', 422)
    return unicodedata.normalize('NFC', value.replace('\r\n', '\n').replace('\r', '\n')).strip()


class KnowledgeDocument(models.Model):
    _name = 'smb.knowledge.document'
    _inherit = 'smb.control.record'
    _description = 'Store-scoped original knowledge source'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='자료 이름')
    filename = fields.Char(required=True, readonly=True, string='원문 파일')
    raw_bytes = fields.Binary(required=True, readonly=True, attachment=False, groups='agentic_smb.group_smb_manager')
    raw_hash = fields.Char(required=True, readonly=True, string='원문 hash')
    withdrawn = fields.Boolean(readonly=True, string='새 사용 철회')
    revision = fields.Integer(required=True, readonly=True)
    current_rendition_id = fields.Many2one('smb.knowledge.rendition', readonly=True, check_company=True, ondelete='restrict', string='현재 검수본')
    current_index_id = fields.Many2one('smb.knowledge.index', readonly=True, check_company=True, ondelete='restrict', string='현재 색인')
    rendition_ids = fields.One2many('smb.knowledge.rendition', 'document_id', readonly=True)

    @atomic
    def _register_source(self, store, name, filename, raw, key):
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.check_access('read')
        if not store.active or self.env.user not in store.sudo().member_ids or store.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not isinstance(filename, str) or len(filename) > 160:
            raise ControlError('invalid_document', 422)
        if PurePath(filename).suffix.lower() not in ('.txt', '.md', '.html', '.htm'):
            raise ControlError('unsupported_document_format', 422)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= 128000:
            raise ControlError('invalid_document_bytes', 422)
        try:
            normalized_text(raw.decode('utf-8-sig'))
        except UnicodeDecodeError as exc:
            raise ControlError('document_requires_utf8', 422) from exc
        raw_hash = hashlib.sha256(raw).hexdigest()
        cached, kh, rh = lookup(self.env, 'knowledge.register', key, [store.public_id, name, filename, raw_hash])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['document_ref'])], limit=1)._scope()
        document = self._make(store, {'name': name.strip(), 'filename': filename, 'raw_bytes': BinaryBytes(raw),
                                      'raw_hash': raw_hash, 'revision': 1})
        document._event('knowledge.registered', {'document_ref': document.public_id, 'raw_hash': raw_hash})
        remember(self.env, store, 'knowledge.register', kh, rh, {'document_ref': document.public_id})
        return document

    def _available(self):
        document = self._scope(active=True)
        document._lock()
        if document.withdrawn:
            raise ControlError('knowledge_withdrawn', 403)
        return document

    @atomic
    def action_convert(self):
        role(self.env, 'manager')
        document = self._available()
        if document.current_rendition_id:
            rendition = document.current_rendition_id
        else:
            raw = document.sudo().raw_bytes.content
            if hashlib.sha256(raw).hexdigest() != document.raw_hash:
                raise ControlError('source_hash_mismatch')
            text = raw.decode('utf-8-sig')
            if PurePath(document.filename).suffix.lower() in ('.html', '.htm'):
                tree = html.fromstring(text, parser=html.HTMLParser(no_network=True))
                for node in tree.xpath('//script|//style|//iframe|//object|//svg'):
                    node.drop_tree()
                text = html2plaintext(html.tostring(tree, encoding='unicode'), include_references=False)
            text = normalized_text(text)
            rendition = self.env['smb.knowledge.rendition']._make(document.store_id, {
                'document_id': document.id, 'text': text, 'text_hash': text_hash(text), 'converter_version': CONVERTER,
                'review_status': 'pending', 'revision': 1, 'reason': '원문 변환',
                'conversion_report': {'raw_hash': document.raw_hash, 'characters': len(text), 'converter': CONVERTER,
                                      'semantic_accuracy': 'requires_review'},
            })
            document._set({'current_rendition_id': rendition.id, 'revision': document.revision + 1})
        return rendition._form_action()

    @atomic
    def action_withdraw(self):
        role(self.env, 'manager')
        document = self._scope()
        document._lock()
        document._set({'withdrawn': True, 'revision': document.revision + 1})
        document._event('knowledge.withdrawn', {'document_ref': document.public_id})
        return True


class KnowledgeRendition(models.Model):
    _name = 'smb.knowledge.rendition'
    _inherit = 'smb.control.record'
    _description = 'Versioned conversion, correction and review'
    _rec_name = 'public_id'

    document_id = fields.Many2one('smb.knowledge.document', required=True, readonly=True, check_company=True, ondelete='restrict', string='자료')
    parent_id = fields.Many2one('smb.knowledge.rendition', readonly=True, check_company=True, ondelete='restrict')
    text = fields.Text(required=True, readonly=True, string='검수 본문')
    text_hash = fields.Char(required=True, readonly=True)
    converter_version = fields.Char(required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True, string='본문 버전')
    reason = fields.Char(required=True, readonly=True, string='변환·교정 이유')
    conversion_report = fields.Json(required=True, readonly=True)
    review_status = fields.Selection([('pending', '검수 대기'), ('approved', '검수 승인'), ('rejected', '사용 거절')], required=True, readonly=True)
    reviewed_by = fields.Many2one('res.users', readonly=True)
    reviewed_at = fields.Datetime(readonly=True)

    _document_revision = models.Constraint('UNIQUE(document_id, revision)', 'A rendition version already exists.')

    def _set(self, values):
        if set(values) - {'review_status', 'reviewed_by', 'reviewed_at'}:
            raise ControlError('rendition_is_immutable')
        return super()._set(values)

    def _form_action(self):
        return {'type': 'ir.actions.act_window', 'name': '변환 검수·교정', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form'}

    @atomic
    def _correct(self, text, reason, expected_revision):
        role(self.env, 'manager')
        rendition = self._scope()
        document = rendition.document_id._available()
        if type(expected_revision) is not int or document.revision != expected_revision or document.current_rendition_id != rendition:
            raise ControlError('document_revision_conflict')
        text = normalized_text(text)
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200:
            raise ControlError('correction_reason_required', 422)
        corrected = self._make(document.store_id, {'document_id': document.id, 'parent_id': rendition.id,
            'text': text, 'text_hash': text_hash(text), 'converter_version': rendition.converter_version,
            'revision': rendition.revision + 1, 'reason': reason.strip(), 'review_status': 'pending',
            'conversion_report': {'parent_ref': rendition.public_id, 'characters': len(text), 'semantic_accuracy': 'requires_review'}})
        document._set({'current_rendition_id': corrected.id, 'current_index_id': False, 'revision': document.revision + 1})
        return corrected

    @atomic
    def _review(self, approved):
        role(self.env, 'manager')
        rendition = self._scope()
        document = rendition.document_id._available()
        if document.current_rendition_id != rendition or rendition.review_status != 'pending' or text_hash(rendition.text) != rendition.text_hash:
            raise ControlError('review_target_changed')
        rendition._set({'review_status': 'approved' if approved else 'rejected', 'reviewed_by': self.env.uid, 'reviewed_at': now(self.env)})
        rendition._event('knowledge.reviewed', {'rendition_ref': rendition.public_id, 'approved': approved, 'text_hash': rendition.text_hash})
        return rendition

    def action_approve(self):
        self._review(True)
        return True

    def action_reject(self):
        self._review(False)
        return True

    def action_correct(self):
        self._scope()
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.knowledge.correction', 'view_mode': 'form', 'target': 'new',
                'context': {'default_rendition_id': self.id, 'default_text': self.text, 'default_expected_revision': self.document_id.revision}}

    @atomic
    def action_index(self):
        role(self.env, 'manager')
        rendition = self._scope()
        document = rendition.document_id._available()
        if rendition.review_status != 'approved' or text_hash(rendition.text) != rendition.text_hash or document.current_rendition_id != rendition:
            raise ControlError('approved_current_rendition_required')
        index = self.env['smb.knowledge.index'].search([('rendition_id', '=', rendition.id)], limit=1)
        if not index:
            text = rendition.text
            parts = [(start, min(start + 800, len(text)), text[start:start + 800]) for start in range(0, len(text), 720)]
            if len(parts) > 180:
                raise ControlError('document_chunk_limit')
            index = self.env['smb.knowledge.index']._make(document.store_id, {
                'name': document.name + ' · 본문 ' + str(rendition.revision),
                'rendition_id': rendition.id, 'chunk_profile': CHUNK_PROFILE,
                'fingerprint': digest([[a, b, text_hash(c)] for a, b, c in parts]), 'indexed_at': now(self.env),
            })
            for ordinal, (start, end, content) in enumerate(parts):
                self.env['smb.knowledge.chunk']._make(document.store_id, {'index_id': index.id, 'ordinal': ordinal,
                    'start': start, 'end': end, 'content': content, 'content_hash': text_hash(content)})
        document._set({'current_index_id': index.id, 'revision': document.revision + 1})
        return {'type': 'ir.actions.act_window', 'res_model': index._name, 'res_id': index.id, 'view_mode': 'form'}


class KnowledgeIndex(models.Model):
    _name = 'smb.knowledge.index'
    _inherit = 'smb.control.record'
    _description = 'Immutable lexical index generation'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='색인 이름')
    rendition_id = fields.Many2one('smb.knowledge.rendition', required=True, readonly=True, check_company=True, ondelete='restrict', string='승인 본문')
    chunk_profile = fields.Char(required=True, readonly=True)
    fingerprint = fields.Char(required=True, readonly=True)
    indexed_at = fields.Datetime(required=True, readonly=True)
    chunk_ids = fields.One2many('smb.knowledge.chunk', 'index_id', readonly=True)

    _rendition_unique = models.Constraint('UNIQUE(rendition_id)', 'This rendition already has an index.')

    def _set(self, values):
        raise ControlError('index_is_immutable')

    def _validate(self, fresh=False):
        index = self._scope()
        rendition = index.rendition_id._scope()
        document = rendition.document_id._available()
        if rendition.review_status != 'approved' or text_hash(rendition.text) != rendition.text_hash:
            raise ControlError('approved_rendition_required')
        if fresh and document.current_index_id != index:
            raise ControlError('knowledge_head_changed')
        chunks = index.chunk_ids.sorted('ordinal')
        if not chunks or digest([[c.start, c.end, c.content_hash] for c in chunks]) != index.fingerprint:
            raise ControlError('index_fingerprint_mismatch')
        if any(c.content_hash != text_hash(c.content) or rendition.text[c.start:c.end] != c.content for c in chunks):
            raise ControlError('chunk_content_mismatch')
        return index

    def action_search(self):
        self._scope()
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.knowledge.preview', 'view_mode': 'form', 'target': 'new',
                'context': {'default_index_id': self.id}}


class KnowledgeChunk(models.Model):
    _name = 'smb.knowledge.chunk'
    _inherit = 'smb.control.record'
    _description = 'Immutable source-located lexical chunk'

    index_id = fields.Many2one('smb.knowledge.index', required=True, readonly=True, check_company=True, ondelete='restrict')
    ordinal = fields.Integer(required=True, readonly=True)
    start = fields.Integer(required=True, readonly=True)
    end = fields.Integer(required=True, readonly=True)
    content = fields.Text(required=True, readonly=True)
    content_hash = fields.Char(required=True, readonly=True)

    _ordinal_unique = models.Constraint('UNIQUE(index_id, ordinal)', 'This chunk position already exists.')
    _lexical_index = models.Index("USING gin (to_tsvector('simple', content))")

    def _set(self, values):
        raise ControlError('chunk_is_immutable')


class KnowledgeSnapshot(models.Model):
    _name = 'smb.knowledge.snapshot'
    _inherit = 'smb.control.record'
    _description = 'Immutable selection of reviewed index generations'

    index_ids = fields.Many2many('smb.knowledge.index', readonly=True)
    fingerprint = fields.Char(required=True, readonly=True)
    retrieval_profile = fields.Char(required=True, readonly=True)

    def _set(self, values):
        raise ControlError('knowledge_snapshot_is_immutable')

    @atomic
    def _capture(self, indices):
        role(self.env, 'manager')
        if not 1 <= len(indices) <= 4:
            raise ControlError('knowledge_index_count', 422)
        indices = indices.with_env(self.env).sorted('public_id')
        for index in indices:
            index._validate(fresh=True)
        if len(indices.store_id) != 1:
            raise ControlError('knowledge_store_mismatch', 403)
        return self._make(indices.store_id, {'index_ids': [Command.set(indices.ids)],
            'fingerprint': digest([[i.public_id, i.fingerprint] for i in indices]), 'retrieval_profile': RETRIEVAL_PROFILE})

    def _validate(self, fresh=False):
        snapshot = self._scope()
        for index in snapshot.index_ids.sorted('public_id'):
            index._validate(fresh=fresh)
        if snapshot.fingerprint != digest([[i.public_id, i.fingerprint] for i in snapshot.index_ids.sorted('public_id')]):
            raise ControlError('knowledge_snapshot_mismatch')
        return snapshot

    @atomic
    def _retrieve(self, query, top_k, key, goal=None, run=None, node_id='preview'):
        snapshot = self._scope()
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200 or type(top_k) is not int or not 1 <= top_k <= 3:
            raise ControlError('invalid_search', 422)
        if run:
            run._owned()
            if run.goal_id != goal or goal.store_id != snapshot.store_id:
                raise ControlError('search_goal_scope', 403)
        else:
            role(self.env, 'manager')
        snapshot._validate()
        route = 'knowledge.search:' + snapshot.public_id
        body = [query, top_k, goal.public_id if goal else None, run.public_id if run else None, node_id]
        cached, kh, rh = lookup(self.env, route, key, body)
        if cached:
            return self.env['smb.knowledge.query'].search([('public_id', '=', cached.response_payload['query_ref'])], limit=1)._payload()
        if run and self.env['smb.knowledge.query'].search_count([('run_id', '=', run.id)]) >= 4:
            raise ControlError('retrieval_call_limit')
        chunks = self.env['smb.knowledge.chunk'].search([('index_id', 'in', snapshot.index_ids.ids)])
        self.env.flush_all()
        self.env.cr.execute(SQL("""SELECT id, ts_rank_cd(to_tsvector('simple', content), websearch_to_tsquery('simple', %s))
            FROM smb_knowledge_chunk WHERE id=ANY(%s) AND to_tsvector('simple', content) @@ websearch_to_tsquery('simple', %s)
            ORDER BY 2 DESC, id LIMIT %s""", query, chunks.ids, query, top_k))
        matches = self.env.cr.fetchall()
        receipt = self.env['smb.knowledge.query']._make(snapshot.store_id, {
            'snapshot_id': snapshot.id, 'query_text': query, 'top_k': top_k, 'node_id': identifier(node_id),
            'goal_id': goal.id if goal else False, 'run_id': run.id if run else False, 'searched_at': now(self.env),
        })
        for chunk_id, rank in matches:
            chunk = self.env['smb.knowledge.chunk'].browse(chunk_id)
            self.env['smb.knowledge.hit']._make(snapshot.store_id, {'query_id': receipt.id, 'chunk_id': chunk.id, 'rank': rank})
        remember(self.env, snapshot.store_id, route, kh, rh, {'query_ref': receipt.public_id})
        return receipt._payload()


class KnowledgeQuery(models.Model):
    _name = 'smb.knowledge.query'
    _inherit = 'smb.control.record'
    _description = 'Immutable retrieval receipt'

    snapshot_id = fields.Many2one('smb.knowledge.snapshot', required=True, readonly=True, check_company=True, ondelete='restrict')
    goal_id = fields.Many2one('smb.goal', readonly=True, check_company=True, ondelete='restrict')
    run_id = fields.Many2one('smb.agent.run', readonly=True, check_company=True, ondelete='restrict')
    query_text = fields.Char(required=True, readonly=True)
    top_k = fields.Integer(required=True, readonly=True)
    node_id = fields.Char(required=True, readonly=True)
    searched_at = fields.Datetime(required=True, readonly=True)
    hit_ids = fields.One2many('smb.knowledge.hit', 'query_id', readonly=True)

    def _set(self, values):
        raise ControlError('query_is_immutable')

    def _payload(self):
        query = self._scope()
        query.snapshot_id._validate()
        return {'query_ref': query.public_id, 'snapshot_ref': query.snapshot_id.public_id,
                'retrieval_profile': query.snapshot_id.retrieval_profile, 'query': query.query_text, 'node_id': query.node_id,
                'status': 'ok' if query.hit_ids else 'no_results', 'hits': [hit._payload() for hit in query.hit_ids]}


class KnowledgeHit(models.Model):
    _name = 'smb.knowledge.hit'
    _inherit = 'smb.control.record'
    _description = 'Immutable retrieved passage and citation source'

    query_id = fields.Many2one('smb.knowledge.query', required=True, readonly=True, check_company=True, ondelete='restrict')
    chunk_id = fields.Many2one('smb.knowledge.chunk', required=True, readonly=True, check_company=True, ondelete='restrict')
    rank = fields.Float(required=True, readonly=True)
    preview_text = fields.Text(related='chunk_id.content', string='검색 본문')
    source_name = fields.Char(related='chunk_id.index_id.rendition_id.document_id.name', string='자료 이름')

    def _set(self, values):
        raise ControlError('hit_is_immutable')

    def _payload(self):
        hit = self._scope()
        chunk = hit.chunk_id
        chunk.index_id._validate()
        rendition = chunk.index_id.rendition_id
        return {'hit_ref': hit.public_id, 'chunk_ref': chunk.public_id, 'text': chunk.content, 'text_hash': chunk.content_hash,
                'document_ref': rendition.document_id.public_id, 'document_name': rendition.document_id.name,
                'rendition_ref': rendition.public_id, 'rendition_revision': rendition.revision,
                'index_ref': chunk.index_id.public_id, 'start': chunk.start, 'end': chunk.end, 'score': hit.rank}
