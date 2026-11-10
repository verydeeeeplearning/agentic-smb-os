#!/bin/bash
# Run the agentic_smb and agentic_smb_replenishment regression on a clone of a plan template.
# Usage: run_regression.sh <database> <tag>      e.g. run_regression.sh smb_os_p0_r4_full1 phase1-final2-full
#
# MSYS_NO_PATHCONV stops Git Bash from rewriting "/agentic_smb" into a Windows path.
# The gate is read from Odoo's own result line. dev/smb_os/verify_test_log.py is not used because it only
# recognises the database name smb_os_test and reports "0 tests" for any other database.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../../../.." || exit 1
mkdir -p .local/smb-os/p0
DB="$1"; TAG="$2"
LOG=".local/smb-os/p0/regression-$TAG.log"
start=$(date +%s)
.venv-smb/Scripts/python.exe odoo-bin -c .local/smb-os/odoo.conf --http-port 8070 --without-demo=true \
  -d "$DB" --db-filter "^$DB\$" -u agentic_smb,agentic_smb_replenishment \
  --test-tags /agentic_smb,/agentic_smb_replenishment --stop-after-init --logfile "$LOG"
code=$?
echo "odoo exit=$code seconds=$(( $(date +%s) - start ))"

# A tag rewritten by Git Bash is reported as "Invalid tag" and silently removes that module's tests.
invalid=$(grep -c "Invalid tag" "$LOG")
echo "invalid_tags=$invalid"
# Requests whose response was lost to a Windows TCP reset and repeated by SmbHttpCase (custom_addons/agentic_smb/tests/http_case.py).
echo "http_reset_retries=$(grep -c 'HTTP reset retried' "$LOG")"

result=$(grep -oE "[0-9]+ failed, [0-9]+ error\(s\) of [0-9]+ tests" "$LOG" | tail -n 1)
echo "result=${result:-none}"
read -r failed _ errors _ _ total _ <<< "$(echo "$result" | tr -d ',()' | sed 's/error s//')"
if [ "$code" -eq 0 ] && [ "$invalid" -eq 0 ] && [ "${failed:-1}" -eq 0 ] && [ "${errors:-1}" -eq 0 ] && [ "${total:-0}" -gt 0 ]; then
  echo "gate=PASS"
  exit 0
fi
echo "gate=FAIL"
exit 1
