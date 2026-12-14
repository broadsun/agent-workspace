#!/usr/bin/env bash
# Full recovery: bash scripts/bootstrap.sh [--dry-run]
# Client setup: bash scripts/bootstrap.sh --agent CLIENT [--project DIR] [--dry-run]
set -euo pipefail
exec python3 -B "$(cd "$(dirname "$0")" && pwd)/workspace.py" bootstrap "$@"
