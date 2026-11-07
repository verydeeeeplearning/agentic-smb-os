"""Read-only, bounded evaluation observer; caller may stop its own Studio after the exact checkpoint."""

import json
from pathlib import Path
import time

from verify_replenishment import database

folder = Path(__file__).resolve().parents[2] / '.local/smb-os/studio-expression'
fixture = json.loads((folder / 'fixture.json').read_text(encoding='utf-8'))
assert fixture['company_id'] == 5 and fixture['store_id'] == 7
started = time.monotonic()
with database() as db:
    while time.monotonic() - started < 120:
        task = db.execute('SELECT t.public_id,t.workflow_timer_count,t.workflow_loop_frames,t.status '
            'FROM smb_replenishment_task t JOIN smb_agent_definition d ON d.id=t.studio_definition_id '
            'WHERE d.public_id=%s AND NOT t.studio_trial AND t.initial_onhand::integer < t.target_qty::integer '
            'ORDER BY t.id DESC LIMIT 1', [fixture['definition_ref']]).fetchone()
        if task and task['workflow_timer_count'] == 2 and task['status'] == 'waiting':
            assert task['workflow_loop_frames'] == {'outer_loop': 1, 'inner_loop': 2}
            (folder / 'pause-before-rollover.json').write_text(json.dumps(task, indent=2) + '\n', encoding='utf-8')
            print(json.dumps({'observed_second_recheck': True, **task}), flush=True)
            break
        if task and (task['workflow_timer_count'] > 2 or task['status'] not in ('active', 'waiting')):
            raise SystemExit('The expected pause point was missed; do not alter or replay the Task')
        time.sleep(0.15)
    else:
        raise SystemExit('No matching pause point was observed within the evaluation bound')
