#!/usr/bin/env bash
# Sequential backend recount: one command, one stamp.
# See scripts/recount/README.md. Extra args pass through, e.g.
#   bash ./infra/recount.sh --expect-passed 11116
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/scripts/recount/recount.py" "$@"
