"""Reject successful Odoo exits that ran no agentic_smb tests."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from docker_modules import product_modules


def summarize(text, exit_code, module='agentic_smb'):
    results = re.findall(
        r"odoo\.tests\.result: (\d+) failed, (\d+) error\(s\) of (\d+) tests when loading database 'smb_os_test'",
        text,
    )
    modules = re.findall(r"odoo\.tests\.stats: " + re.escape(module) + r": (\d+) tests", text)
    failed, errors, tests = map(int, results[-1]) if results else (None, None, 0)
    module_tests = int(modules[-1]) if modules else 0
    return {
        "passed": exit_code == 0 and tests > 0 and module_tests > 0 and failed == 0 and errors == 0,
        "process_exit_code": exit_code,
        "tests": tests,
        "module_tests": module_tests,
        "failed": failed,
        "errors": errors,
        "gate": f"exit=0; framework and {module} tests>0; failed=0; errors=0",
    }


def main():
    addons = Path(__file__).resolve().parents[2] / 'custom_addons'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--exit-code", type=int, required=True)
    parser.add_argument("--module", action='append', choices=product_modules(addons))
    args = parser.parse_args()
    content = args.log.read_bytes() if args.log.exists() else b""
    text = content.decode("utf-8-sig", errors="replace")
    selected = args.module or ['agentic_smb']
    results = {module: summarize(text, args.exit_code, module) for module in selected}
    result = dict(results[selected[0]])
    result['passed'] = all(r['passed'] for r in results.values())
    if len(selected) > 1:
        result.update(selected_modules=selected, module_test_counts={module: r['module_tests'] for module, r in results.items()})
    result.update({"log": str(args.log), "log_sha256": hashlib.sha256(content).hexdigest()})
    args.summary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
