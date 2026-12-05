#!/usr/bin/env bash
# Short demo: verify, run, then open the UI.
set -euo pipefail
cd "$(dirname "$0")"
echo "1/3 Tests: cohort, per-pool pricing, cash and malformed payload checks"
python3 -m pytest -q
echo "2/3 CLI: four-day hold from the saved t0 cohort"
python3 cli.py --demo --hold-days 4 --output report.json
echo "3/3 UI: open http://127.0.0.1:8765 in a browser"
python3 server.py
