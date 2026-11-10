"""Phase 0 / M2: build a plan-tier database from an empty DB and time each step.

Usage (from repo root, with .venv-smb-agent for psycopg):
  .venv-smb-agent/Scripts/python.exe docs/implementation/saas-agent-platform/phase0/build_tier_db.py --db smb_os_p0_full --tier full

Safety: the DB name must start with smb_os_p0_ and must not exist yet. Nothing else is touched.
"""
import argparse, json, subprocess, time
from pathlib import Path
import psycopg

ROOT = Path(__file__).resolve().parents[4]
PY = ROOT / ".venv-smb" / "Scripts" / "python.exe"
CONF = ROOT / ".local" / "smb-os" / "odoo.conf"
STARTER = ["contacts","mail","calendar","project_todo","project","sale_management","purchase","stock","account","point_of_sale","agentic_smb","agentic_smb_replenishment"]
GROWTH = ["hr_skills","crm","hr","hr_attendance","hr_holidays","hr_expense","mass_mailing","mass_mailing_sms","survey","website","website_sale","im_livechat","pos_restaurant"]
FULL = ["mrp","repair","maintenance","fleet","hr_recruitment","website_hr_recruitment","lunch","website_event","website_slides","marketing_card","data_recycle"]
TIERS = {"starter": STARTER, "growth": STARTER + GROWTH, "full": STARTER + GROWTH + FULL}
DSN = "host=127.0.0.1 port=54329 user=smb_os dbname=postgres connect_timeout=5"


def odoo(db, extra, log):
    cmd = [str(PY), str(ROOT / "odoo-bin"), "-c", str(CONF), "-d", db, "--db-filter", "^" + db + "$",
           "--without-demo=true", "--stop-after-init", "--logfile", str(log)] + extra
    started = time.monotonic()
    code = subprocess.run(cmd, cwd=ROOT).returncode
    return code, round(time.monotonic() - started, 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--tier", required=True, choices=sorted(TIERS))
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("result-build-{db}.json"))
    args = parser.parse_args()
    if not args.db.startswith("smb_os_p0_"):
        raise SystemExit("DB name must start with smb_os_p0_")
    steps, log_dir = {}, ROOT / ".local" / "smb-os" / "p0"
    log_dir.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(DSN, autocommit=True) as c:
        if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", [args.db]).fetchone():
            raise SystemExit("Database already exists; refusing to reuse it")
        t = time.monotonic()
        c.execute(f'CREATE DATABASE "{args.db}" OWNER smb_os ENCODING \'UTF8\' TEMPLATE template0')
        steps["create_db_s"] = round(time.monotonic() - t, 1)
    code, secs = odoo(args.db, ["-i", "base"], log_dir / f"{args.db}-1-base.log")
    steps["init_base"] = {"exit": code, "seconds": secs}
    if code:
        raise SystemExit("base init failed")
    with psycopg.connect(DSN.replace("dbname=postgres", f"dbname={args.db}"), autocommit=True) as c:
        c.execute("UPDATE res_partner SET country_id = (SELECT id FROM res_country WHERE code='KR') "
                  "WHERE id = (SELECT partner_id FROM res_company WHERE id = 1)")
    code, secs = odoo(args.db, ["-i", ",".join(TIERS[args.tier])], log_dir / f"{args.db}-2-apps.log")
    steps["install_apps"] = {"exit": code, "seconds": secs, "selected": len(TIERS[args.tier])}
    with psycopg.connect(DSN.replace("dbname=postgres", f"dbname={args.db}"), autocommit=True) as c:
        steps["installed_modules"] = c.execute("SELECT count(*) FROM ir_module_module WHERE state='installed'").fetchone()[0]
        steps["l10n_installed"] = [r[0] for r in c.execute("SELECT name FROM ir_module_module WHERE state='installed' AND name LIKE 'l10n%%' ORDER BY 1")]
        steps["db_size_bytes"] = c.execute("SELECT pg_database_size(%s)", [args.db]).fetchone()[0]
    steps["tier"] = args.tier
    out = Path(str(args.out).format(db=args.db))
    out.write_text(json.dumps(steps, indent=1), encoding="utf-8")
    print(json.dumps(steps))


if __name__ == "__main__":
    main()
