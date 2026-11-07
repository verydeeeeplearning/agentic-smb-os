"""Compare the bounded I4 fixture's source, compiled asset, retrieval, real trace and stored effect."""

import argparse
import hashlib
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from i3_worker import load_model_key
from verify_i3 import verify as verify_runtime

ROOT = Path(__file__).resolve().parents[2]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify(goal_ref, empty=False):
    report = verify_runtime(goal_ref, expected_waiting_reason='data_pending' if empty else 'budget_exhausted')
    asset = report['summary']['asset']
    manifest = asset['manifest']
    definition = manifest['definition']
    assert digest({k: v for k, v in manifest.items() if k not in ('artifact_hash', 'knowledge_snapshot_ref')}) == asset['artifact_hash']
    assert digest(definition) == manifest['definition_hash']
    assert report['profile'] == manifest['model_profile']
    trace = report['trace']
    root = next(e['payload']['sdk_run_id'] for e in trace if e['kind'] == 'checkpoint' and e['payload'].get('name') == 'LangGraph')
    executed = [e['payload']['name'] for e in trace if e['kind'] == 'checkpoint' and e['payload'].get('parent_run_id') == root]
    assert executed == [n['id'] for n in definition['nodes']], 'Runtime did not execute the authored graph'
    searches = [json.loads(e['payload']['result']['content']) for e in trace
                if e['kind'] == 'tool.end' and e['payload']['result']['name'] == 'search_knowledge']
    nodes = [n for n in definition['nodes'] if n['kind'] == 'knowledge']
    assert len(searches) == len(nodes)
    sources = []
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', row_factory=dict_row) as db:
        version = db.execute('SELECT * FROM smb_agent_version WHERE public_id=%s', [asset['version_ref']]).fetchone()
        compilation = db.execute('SELECT * FROM smb_agent_compilation WHERE public_id=%s', [asset['compilation_ref']]).fetchone()
        revision = db.execute('SELECT * FROM smb_agent_draft_revision WHERE id=%s', [compilation['revision_id']]).fetchone()
        assert version['compilation_id'] == compilation['id'] and version['definition'] == compilation['manifest'] == manifest
        assert digest(revision['definition']) == revision['definition_hash']
        snapshot = db.execute('SELECT * FROM smb_knowledge_snapshot WHERE public_id=%s', [asset['knowledge_snapshot_ref']]).fetchone()
        assert compilation['knowledge_snapshot_id'] == snapshot['id']
        indices = db.execute('''SELECT i.* FROM smb_knowledge_index i JOIN smb_knowledge_index_smb_knowledge_snapshot_rel rel
            ON rel.smb_knowledge_index_id=i.id WHERE rel.smb_knowledge_snapshot_id=%s ORDER BY i.public_id''', [snapshot['id']]).fetchall()
        assert [i['public_id'] for i in indices] == definition['knowledge_slots'][0]['index_refs']
        assert digest([[i['public_id'], i['fingerprint']] for i in indices]) == snapshot['fingerprint'] == manifest['knowledge_fingerprint']
        gin = db.execute("SELECT indexdef FROM pg_indexes WHERE indexname='smb_knowledge_chunk_lexical_index'").fetchone()
        assert gin and "USING gin (to_tsvector('simple'" in gin['indexdef']
        for index in indices:
            rendition = db.execute('SELECT * FROM smb_knowledge_rendition WHERE id=%s', [index['rendition_id']]).fetchone()
            document = db.execute('SELECT * FROM smb_knowledge_document WHERE id=%s', [rendition['document_id']]).fetchone()
            original = db.execute('SELECT * FROM smb_knowledge_rendition WHERE id=%s', [rendition['parent_id']]).fetchone()
            raw = bytes(document['raw_bytes'])
            assert hashlib.sha256(raw).hexdigest() == document['raw_hash']
            assert '100,000' in raw.decode() and 'ignored_script()' in raw.decode()
            assert original and '100,000' in original['text'] and 'ignored_script()' not in original['text']
            assert rendition['review_status'] == 'approved' and rendition['revision'] == 2 and not document['withdrawn']
            assert '10,000' in rendition['text'] and '100,000' not in rendition['text'] and rendition['reason']
            assert hashlib.sha256(rendition['text'].encode()).hexdigest() == rendition['text_hash']
            chunks = db.execute('SELECT * FROM smb_knowledge_chunk WHERE index_id=%s ORDER BY ordinal', [index['id']]).fetchall()
            assert digest([[c['start'], c['end'], c['content_hash']] for c in chunks]) == index['fingerprint']
            for chunk in chunks:
                assert rendition['text'][chunk['start']:chunk['end']] == chunk['content']
                assert hashlib.sha256(chunk['content'].encode()).hexdigest() == chunk['content_hash']
            sources.append({'document_ref': document['public_id'], 'raw_hash': document['raw_hash'],
                            'original_rendition_ref': original['public_id'], 'rendition_ref': rendition['public_id'],
                            'text_hash': rendition['text_hash'], 'index_ref': index['public_id'], 'index_fingerprint': index['fingerprint'],
                            'chunks': len(chunks), 'corrected_text': rendition['text']})
        run = db.execute('SELECT * FROM smb_agent_run WHERE public_id=%s', [report['run_ref']]).fetchone()
        for node, search in zip(nodes, searches):
            query = db.execute('SELECT * FROM smb_knowledge_query WHERE public_id=%s', [search['query_ref']]).fetchone()
            assert query['run_id'] == run['id'] and query['goal_id'] == run['goal_id'] and query['snapshot_id'] == snapshot['id']
            assert query['node_id'] == search['node_id'] == node['id'] and query['query_text'] == node['config']['query']
            assert query['top_k'] == node['config']['top_k']
            hits = db.execute('''SELECT h.public_id,c.* FROM smb_knowledge_hit h JOIN smb_knowledge_chunk c ON c.id=h.chunk_id
                WHERE h.query_id=%s ORDER BY h.id''', [query['id']]).fetchall()
            assert len(hits) == len(search['hits'])
            for hit, passage in zip(hits, search['hits']):
                assert hit['content'] == passage['text'] and hit['content_hash'] == passage['text_hash']
        if asset['publication_kind'] == 'published_asset':
            evaluation = db.execute('SELECT * FROM smb_agent_run WHERE id=%s', [version['evaluation_run_id']]).fetchone()
            assert evaluation['status'] == 'verified' and evaluation['execution_kind'] == 'real'
            assert evaluation['result']['artifact_hash'] == asset['artifact_hash']
            assert evaluation['result']['knowledge_snapshot_ref'] == asset['knowledge_snapshot_ref']
            report['publication_evaluation_run_ref'] = evaluation['public_id']
    if empty:
        assert report['run_status'] == 'stopped' and all(s['status'] == 'no_results' for s in searches)
        assert report['result']['decision']['action'] == 'wait' and report['result']['decision']['citations'] == []
        assert not report['result']['verified'] and not report['summary']['operations']
    else:
        citations = report['result']['citations']
        assert citations and report['result']['artifact_hash'] == asset['artifact_hash']
        assert report['result']['knowledge_snapshot_ref'] == asset['knowledge_snapshot_ref']
        for citation in citations:
            search = next(s for s in searches if s['query_ref'] == citation['query_ref'])
            passage = next(h for h in search['hits'] if h['hit_ref'] == citation['hit_ref'])
            assert {k: citation[k] for k in passage} == passage
            assert citation['quote'] in passage['text'] and '10,000' in citation['quote'] and '100,000' not in citation['quote']
    report.update(i4_passed=True, sources=sources, executed_definition_nodes=executed, retrievals=searches,
                  draft_revision_ref=revision['public_id'], draft_revision=revision['revision'], asset=asset,
                  semantic_review={'scope': 'Fixed synthetic 100,000-to-10,000 correction fixture',
                                   'general_semantic_accuracy_measured': False}, empty_search_case=empty)
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    assert load_model_key() not in encoded
    path = ROOT / '.local/smb-os/i4' / ('verified-' + report['run_ref'] + '.json')
    path.write_text(encoded + '\n', encoding='utf-8')
    print(json.dumps({'i4_passed': True, 'run_ref': report['run_ref'], 'file': path.relative_to(ROOT).as_posix()}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--goal', required=True)
    parser.add_argument('--empty', action='store_true')
    args = parser.parse_args()
    verify(args.goal, args.empty)
