#!/usr/bin/env bash
#
# OpenSAM local CI parity script.
#
# Runs the same checks as CI, strictly in order; each step must pass before
# the next runs. Uses already-built artifacts under data/ (no network fetch).
#
# Usage:
#   bash scripts/verify.sh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

step() { printf '\n==> %s\n' "$*"; }

step "1/5 ruff lint"
uv run ruff check src/ tests/

step "2/5 node syntax check (web/app.js)"
if command -v node >/dev/null 2>&1; then
    node --check web/app.js
else
    echo "node not found -- skipping web/app.js syntax check"
fi

step "3/5 pytest"
uv run pytest -q

step "4/5 validation suite"
uv run opensam validate --report VALIDATION_REPORT.md

step "5/5 clean-room / secret / local-path hygiene"
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "not inside a git work tree -- skipping hygiene check"
else
    # Patterns live in this file, so exclude it to avoid self-matching.
    SELF_EXCLUDE=':(exclude)scripts/verify.sh'
    LOCAL_PATH_RE='/Users/|/home/'
    SECRET_RE='sk-[A-Za-z0-9]{20,}|-----BEGIN (RSA|OPENSSH|EC|PGP) PRIVATE KEY-----|ANTHROPIC_API_KEY|OPENAI_API_KEY'

    fail=0
    if git grep -nE "$LOCAL_PATH_RE" -- . "$SELF_EXCLUDE" >/dev/null 2>&1; then
        echo "ERROR: local absolute paths found in tracked files:" >&2
        git grep -nE "$LOCAL_PATH_RE" -- . "$SELF_EXCLUDE" >&2 || true
        fail=1
    fi
    if git grep -nE "$SECRET_RE" -- . "$SELF_EXCLUDE" >/dev/null 2>&1; then
        echo "ERROR: suspected secrets found in tracked files:" >&2
        git grep -nE "$SECRET_RE" -- . "$SELF_EXCLUDE" >&2 || true
        fail=1
    fi
    if [ "$fail" -ne 0 ]; then
        exit 1
    fi
    echo "hygiene check passed"
fi

echo
echo "verify.sh: all checks passed"
