#!/usr/bin/env bash
# Short demo: verify, run, then open the UI.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python}
echo "1/3 Tests: cohort construction, fill timing, attribution, API validation"
"$PY" -m pytest -q
echo "2/3 CLI: four-day hold from the saved cohort"
"$PY" cli.py --demo --hold-days 4 --output report.json > /dev/null
echo "3/3 UI: open http://127.0.0.1:8765 in a browser"
"$PY" server.py
