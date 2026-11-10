"""Phase 0 / M3: time template-style cloning (PostgreSQL TEMPLATE + filestore copy).

Usage (repo root, .venv-smb-agent):
  .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase0/clone_timing.py \
      --source smb_os_p0_full --prefix smb_os_p0_t --start 1 --count 3 --label cold

Creates smb_os_p0_t<N> databases (kept for the memory probe). The source must have no open connections.
Refuses any name that does not start with smb_os_p0_ or any target that already exists.
"""
import argparse, json, shutil, time
from pathlib import Path
import psycopg

ROOT = Path(__file__).resolve().parents[4]
FILESTORE = ROOT / ".local" / "smb-os" / "odoo-data" / "filestore"
DSN = "host=127.0.0.1 port=54329 user=smb_os dbname={db} connect_timeout=5"


def folder_bytes(path):
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--prefix", default="smb_os_p0_t")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--label", default="cold")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.source.startswith(("smb_os_p0_", "smb_os_tpl_")) or not args.prefix.startswith("smb_os_p0_"):
        raise SystemExit("Sources must be smb_os_p0_ or smb_os_tpl_ databases and targets must start with smb_os_p0_")
    rows = []
    with psycopg.connect(DSN.format(db="postgres"), autocommit=True) as admin:
        busy = admin.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = %s", [args.source]).fetchone()[0]
        if busy:
            raise SystemExit(f"Source has {busy} open connection(s); stop the Odoo server first")
        for n in range(args.start, args.start + args.count):
            target = f"{args.prefix}{n}"
            if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [target]).fetchone():
                raise SystemExit(f"{target} already exists")
            t0 = time.monotonic()
            admin.execute(f'CREATE DATABASE "{target}" OWNER smb_os TEMPLATE "{args.source}"')
            t1 = time.monotonic()
            src, dst = FILESTORE / args.source, FILESTORE / target
            if dst.exists():
                raise SystemExit(f"{dst} already exists")
            if src.exists():
                shutil.copytree(src, dst)
            t2 = time.monotonic()
            rows.append({"target": target, "label": args.label, "db_clone_s": round(t1 - t0, 2), "filestore_copy_s": round(t2 - t1, 2),
                         "total_s": round(t2 - t0, 2),
                         "db_bytes": admin.execute("SELECT pg_database_size(%s)", [target]).fetchone()[0],
                         "filestore_bytes": folder_bytes(dst)})
            print(json.dumps(rows[-1]), flush=True)
    out = args.out or Path(__file__).with_name(f"result-clone-{args.label}.json")
    out.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
