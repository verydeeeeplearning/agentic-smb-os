"""Initialize the official SDK checkpointer only in the isolated runtime database."""

import json
from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver

ROOT = Path(__file__).resolve().parents[2]
DSN = 'postgresql://smb_os@127.0.0.1:54329/'
DATABASE = 'smb_os_runtime_dev'


def main():
    with psycopg.connect(DSN + 'postgres', autocommit=True) as connection:
        actual = connection.execute('SHOW data_directory').fetchone()[0]
        if Path(actual).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        if not connection.execute('SELECT 1 FROM pg_database WHERE datname=%s', [DATABASE]).fetchone():
            connection.execute('CREATE DATABASE smb_os_runtime_dev OWNER smb_os TEMPLATE template0')
    with PostgresSaver.from_conn_string(DSN + DATABASE) as checkpointer:
        checkpointer.setup()
    print(json.dumps({'database': DATABASE, 'official_checkpointer_setup': True, 'model_called': False}))


if __name__ == '__main__':
    main()
