#!/bin/bash
# Run all Locket tests. Assumes the FastAPI server is already running on port 18766.
#   cd <the Locket checkout> && bash tests/run_all.sh
set -e
cd "$(dirname "$0")/.."
VENV=~/.locket-venv/bin/python3

echo "════════════════════════════════════════════════════════════"
echo "  Locket test suite — io_flows + quality"
echo "════════════════════════════════════════════════════════════"
echo
echo "── io_flows.py (smoke + I/O) ──"
$VENV tests/test_io_flows.py
echo
echo "── test_quality.py (regressions + edge cases) ──"
$VENV tests/test_quality.py
echo
echo "── test_chat_lock.py (concurrent-send race regression) ──"
$VENV tests/test_chat_lock.py
echo
echo "════════════════════════════════════════════════════════════"
echo "  ✓ All test suites passed"
echo "════════════════════════════════════════════════════════════"
