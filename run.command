#!/bin/zsh
set -eu
cd "${0:A:h}"
python="${SO101_PYTHON:-$PWD/.venv/bin/python}"
if [[ ! -x "$python" ]]; then
  echo "Create .venv in the project root or set SO101_PYTHON to a Python executable." >&2
  exit 1
fi
case "${1:-sim-space}" in
  sim-space)
    if (( $# )); then shift; fi
    exec "$python" -m ruasim.space_service "$@" ;;
  live-space)
    shift
    exec "$python" -u space_live.py "$@" ;;
  *)
    echo 'Usage: ./run.command [sim-space | live-space --manual [--iphone]]' >&2
    exit 2 ;;
esac
