"""Create only the two disposable databases in the explicitly selected cluster."""

import argparse
import json
import os
from pathlib import Path

import psycopg2
from psycopg2 import sql


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    connection = psycopg2.connect(
        host="127.0.0.1", port=args.port, user="smb_os", dbname="postgres",
        connect_timeout=5,
    )
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("SHOW data_directory")
            actual_path = Path(cursor.fetchone()[0]).resolve()
            if os.path.normcase(actual_path) != os.path.normcase(args.data_dir.resolve()):
                raise SystemExit("The selected port does not belong to the isolated Odoo cluster.")
            cursor.execute("SHOW listen_addresses")
            if cursor.fetchone()[0] != "127.0.0.1":
                raise SystemExit("The development database must listen on loopback only.")
            if connection.server_version < 160000:
                raise SystemExit("This Odoo source requires PostgreSQL 16 or newer.")
            for database in ("smb_os_dev", "smb_os_test"):
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,))
                if not cursor.fetchone():
                    cursor.execute(sql.SQL(
                        "CREATE DATABASE {} OWNER smb_os ENCODING 'UTF8' TEMPLATE template0"
                    ).format(sql.Identifier(database)))
            print(json.dumps({
                "host": "127.0.0.1", "port": args.port,
                "server_version": connection.server_version,
                "cluster_verified": True,
                "databases": ["smb_os_dev", "smb_os_test"],
            }))
    finally:
        connection.close()


if __name__ == "__main__":
    main()
