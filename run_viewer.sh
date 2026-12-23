#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
python=python3
if [[ -x .venv/bin/python ]]; then
  python=.venv/bin/python
elif [[ -x ../.venv-viewer/bin/python ]]; then
  python=../.venv-viewer/bin/python
fi
model="$HOME/.cache/huggingface/hub/models--google--cellgemma-e4b/snapshots/6212145e0131d3744171739ea5232afc6aaa7c76"
if [[ -z "${TITAN_CELLGEMMA_DIR:-}" && -d "$model" ]]; then
  export TITAN_CELLGEMMA_DIR="$model"
fi
exec "$python" app.py "$@"
