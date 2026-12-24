#!/usr/bin/env bash
# Read-only view of the LungCancer WSI research data. No browser upload needed.
set -eu
cd "$(dirname "$0")"
export TITAN_ROOT="${LUNG_CANCER_WSI_ROOT:-$HOME/workspace/research/AIMedGroup3/LungCancer_WSI}"
export TITAN_CACHE="${TITAN_CACHE:-$PWD/.lungcancer_cache}"
if [[ ! -d "$TITAN_ROOT/results" ]]; then
  echo "No results under TITAN_ROOT=$TITAN_ROOT. Set LUNG_CANCER_WSI_ROOT to the research root." >&2
  exit 1
fi
exec ./run_viewer.sh "$@"
