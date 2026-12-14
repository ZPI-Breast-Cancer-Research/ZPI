#!/usr/bin/env bash
# Wszystkie opcje trafiają do study-run, np.: ./uruchom.sh --limit 2 --out proba
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUTF8=1
if [ ! -x .venv/bin/python ]; then
  PY=$(command -v python3.12 || command -v python3.11 || true)
  [ -n "$PY" ] || { echo "Brak Pythona 3.11 lub 3.12"; exit 1; }
  "$PY" -m venv .venv
fi
PIP=(.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt)
if ! "${PIP[@]}" --retries 0 2>/dev/null; then
  echo "Druga próba, z certyfikatami systemu..."
  .venv/bin/python certyfikaty.py .venv/ca.pem
  "${PIP[@]}" --cert .venv/ca.pem
fi
.venv/bin/python -m workers.extraction study-models
.venv/bin/python -m workers.extraction study-run --data-root data --out wyniki "$@"
echo "GOTOWE. Odeślij folder wyniki, zaszyfrowany (patrz CZYTAJ_NAJPIERW.md)."
