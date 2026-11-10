"""Phase 0 / M4: load several tenant databases into ONE Odoo process and record memory and latency.

Usage (repo root, .venv-smb, which has psutil and requests; .venv-smb-agent has no psutil):
  .venv-smb/Scripts/python.exe docs/implementation/saas-agent-platform/phase0/memory_probe.py \
      --tenants smb_os_p0_t1,smb_os_p0_t2,smb_os_p0_t3 --label cold

Starts a private Odoo (threaded mode, port 8070, dbfilter ^%d$) and selects the database by the first label
of the Host header, as a subdomain-routed SaaS would. Windows cannot run prefork workers, so the numbers
describe registry cost in a threaded process only. Compare private_mb, not working_set_mb. Stops early when
host swap use exceeds --max-swap-percent. Latencies are unreliable while the host is short of RAM.
"""
import argparse, json, re, socket, subprocess, time
from pathlib import Path
import psutil, requests

ROOT = Path(__file__).resolve().parents[4]
PY = ROOT / ".venv-smb" / "Scripts" / "python.exe"
BASE_CONF = ROOT / ".local" / "smb-os" / "odoo.conf"
RUN_DIR = ROOT / ".local" / "smb-os" / "p0"
PORT = 8070


def write_conf():
    lines = []
    for line in BASE_CONF.read_text(encoding="utf-8").splitlines():
        if re.match(r"\s*(db_name|dbfilter|http_port|list_db)\s*=", line):
            continue
        lines.append(line)
    lines += ["db_name =", "dbfilter = ^%d$", f"http_port = {PORT}", "list_db = False"]
    path = RUN_DIR / "odoo-p0.conf"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def usage(proc):
    """Return (working set, private bytes) summed over the server and its children.

    Private bytes are not reduced when Windows trims the working set under memory pressure, so they are the
    value to compare across tenants. The working set is kept only for reference."""
    p = psutil.Process(proc.pid)
    everyone = [p] + p.children(recursive=True)
    infos = [x.memory_info() for x in everyone]
    return sum(i.rss for i in infos), sum(i.private for i in infos)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenants", required=True)
    parser.add_argument("--label", default="run")
    parser.add_argument("--max-swap-percent", type=float, default=50.0)
    parser.add_argument("--assets", action="store_true", help="also fetch the /web/assets bundles linked from /odoo and time them")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    tenants = args.tenants.split(",")
    if any(not t.startswith("smb_os_p0_") for t in tenants):
        raise SystemExit("Only smb_os_p0_ databases are allowed")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    conf, log = write_conf(), RUN_DIR / f"memory-probe-{args.label}.log"
    server = subprocess.Popen([str(PY), str(ROOT / "odoo-bin"), "-c", str(conf), "--without-demo=true", "--logfile", str(log)], cwd=ROOT)
    rows, stopped = [], None
    try:
        for _ in range(120):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", PORT)) == 0:
                    break
            time.sleep(1)
        else:
            raise SystemExit("server did not start")
        time.sleep(2)
        ws, private = usage(server)
        rows.append({"step": "baseline_no_tenant", "working_set_mb": round(ws / 2**20), "private_mb": round(private / 2**20)})
        for n, tenant in enumerate(tenants, 1):
            swap = psutil.swap_memory().percent
            if swap > args.max_swap_percent:
                stopped = f"stopped before {tenant}: swap use {swap:.0f}%"
                break
            host = {"Host": f"{tenant}.localhost:{PORT}"}
            base = f"http://127.0.0.1:{PORT}"
            row = {"step": f"tenant_{n}", "tenant": tenant}
            t = time.monotonic(); r = requests.get(base + "/web/login", headers=host, timeout=600)
            row["login_page_s"] = round(time.monotonic() - t, 2); row["login_status"] = r.status_code
            t = time.monotonic()
            r = requests.post(base + "/web/session/authenticate", headers=host, timeout=600,
                              json={"jsonrpc": "2.0", "method": "call", "params": {"db": tenant, "login": "admin", "password": "admin"}})
            row["authenticate_s"] = round(time.monotonic() - t, 2); row["authenticate_status"] = r.status_code
            row["authenticated"] = bool((r.json().get("result") or {}).get("uid")) if r.ok else False
            cookies = r.cookies
            t = time.monotonic(); r = requests.get(base + "/odoo", headers=host, cookies=cookies, timeout=600)
            row["webclient_s"] = round(time.monotonic() - t, 2); row["webclient_status"] = r.status_code
            if args.assets:
                urls = sorted(set(re.findall(r'(?:src|href)="(/web/assets/[^"]+)"', r.text)))
                t = time.monotonic(); total, failed = 0, 0
                for url in urls:
                    a = requests.get(base + url, headers=host, cookies=cookies, timeout=900)
                    total += len(a.content); failed += a.status_code != 200
                row.update(asset_urls=len(urls), assets_s=round(time.monotonic() - t, 2), assets_mb=round(total / 2**20, 1), assets_failed=failed)
            ws, private = usage(server)
            row["working_set_mb"], row["private_mb"] = round(ws / 2**20), round(private / 2**20)
            row["host_available_ram_gb"] = round(psutil.virtual_memory().available / 2**30, 2)
            row["host_swap_percent"] = psutil.swap_memory().percent
            rows.append(row)
            print(json.dumps(row), flush=True)
    finally:
        server.terminate()
        try:
            server.wait(timeout=60)
        except subprocess.TimeoutExpired:
            server.kill()
    out = args.out or Path(__file__).with_name(f"result-memory-{args.label}.json")
    out.write_text(json.dumps({"rows": rows, "note": stopped, "mode": "threaded (workers=0), Windows"}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
