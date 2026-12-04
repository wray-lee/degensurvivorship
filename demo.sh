#!/usr/bin/env bash
# Three-minute demo: verify, run, then open the UI.
set -euo pipefail
cd "$(dirname "$0")"
echo "1/3 Tests: survivorship and slippage checks"
python -m pytest -q
echo "2/3 CLI: run the saved CoinGecko snapshot"
python cli.py --demo --output report.json
echo "3/3 UI: open http://127.0.0.1:8765 in a browser"
python server.py
