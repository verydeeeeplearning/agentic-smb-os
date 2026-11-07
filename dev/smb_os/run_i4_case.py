"""Monitor one bounded SDK process and independently observe committed progress."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--goal', required=True)
    parser.add_argument('--mode', choices=['real', 'stub'], default='real')
    parser.add_argument('--label', default='candidate')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9_-]{1,48}', args.label):
        raise SystemExit('Invalid observation label')
    directory = ROOT / '.local/smb-os/i4'
    directory.mkdir(parents=True, exist_ok=True)
    prefix = args.label + '-' + uuid4().hex
    stdout, stderr = directory / (prefix + '.jsonl'), directory / (prefix + '.stderr.log')
    observations, previous = [], None
    with psycopg.connect('postgresql://smb_os@127.0.0.1:54329/smb_os_dev', autocommit=True, row_factory=dict_row) as db:
        if Path(db.execute('SHOW data_directory').fetchone()['data_directory']).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        with stdout.open('w', encoding='utf-8') as out, stderr.open('w', encoding='utf-8') as err:
            process = subprocess.Popen([sys.executable, '-X', 'utf8', str(ROOT / 'dev/smb_os/i3_worker.py'),
                                        '--goal', args.goal, '--mode', args.mode], cwd=ROOT, stdout=out, stderr=err)
            started = time.monotonic()
            while True:
                row = db.execute('''SELECT g.status,g.waiting_reason,r.public_id AS run_ref,r.status AS run_status,
                    (SELECT count(*) FROM smb_agent_model_call c WHERE c.run_id=r.id) AS model_calls,
                    (SELECT count(*) FROM smb_agent_model_call c WHERE c.run_id=r.id AND c.status='held') AS held_calls,
                    (SELECT count(*) FROM smb_knowledge_query q WHERE q.run_id=r.id) AS retrievals,
                    (SELECT count(*) FROM smb_operation o WHERE o.goal_id=g.id) AS operations
                    FROM smb_goal g LEFT JOIN LATERAL (SELECT id,public_id,status FROM smb_agent_run
                    WHERE goal_id=g.id ORDER BY id DESC LIMIT 1) r ON true WHERE g.public_id=%s''', [args.goal]).fetchone()
                progress = dict(row) if row else {}
                if progress != previous:
                    observation = dict(progress, observed_at=datetime.now(timezone.utc).isoformat(), process_running=process.poll() is None)
                    observations.append(observation)
                    print(json.dumps(observation), flush=True)
                    previous = progress
                code = process.poll()
                if code is not None:
                    break
                if time.monotonic() - started > 150:
                    process.kill()
                    process.wait()
                    raise SystemExit('Bounded SDK process exceeded the observation deadline')
                time.sleep(0.4)
    result = {'goal_ref': args.goal, 'mode': args.mode, 'pid': process.pid, 'exit_code': code,
              'observations': observations, 'stdout': stdout.relative_to(ROOT).as_posix(), 'stderr': stderr.relative_to(ROOT).as_posix()}
    path = directory / (prefix + '.process.json')
    path.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'process_report': path.relative_to(ROOT).as_posix(), 'exit_code': code}), flush=True)
    raise SystemExit(code)


if __name__ == '__main__':
    main()
