#!/usr/bin/env bash
#
# OpenSAM local CI parity script (zero hosted GitHub Actions required).
#
# Runs lint, JS syntax check, automated tests, conditional 3-gate scientific
# validation (when data/processed/ is built), and privacy / path-leak / secret
# / hosted-CI hygiene checks.
#
# Usage:
#   bash scripts/verify.sh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

step() { printf '\n==> %s\n' "$*"; }

step "1/5 ruff lint (src/, tests/, scripts/, examples/)"
uv run --extra dev ruff check src/ tests/ scripts/ examples/

step "2/5 node syntax check (web/app.js)"
if command -v node >/dev/null 2>&1; then
    node --check web/app.js
    echo "web/app.js syntax OK"
else
    echo "node not found -- skipping web/app.js syntax check"
fi

step "3/5 pytest"
uv run --extra dev pytest -q

step "4/5 scientific validation suite"
if [ -f "data/processed/national_io_2025.npz" ] && [ -f "data/processed/county_macro_nc_2025.parquet" ]; then
    tmp_report="$(mktemp -t opensam-validation.XXXXXX.md)"
    trap 'rm -f "$tmp_report"' EXIT
    uv run opensam validate --report "$tmp_report"
else
    echo "SKIP: data/processed/ federal artifacts not built yet."
    echo "      Run 'uv run opensam build --state NC' to execute the 3-gate federal validation suite."
fi

step "5/5 privacy, path-leak, secret & hosted-CI hygiene"
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "not inside a git work tree -- skipping hygiene check"
else
    # Patterns live in this file, so exclude it to avoid self-matching.
    SELF_EXCLUDE=':(exclude)scripts/verify.sh'
    LOCK_EXCLUDE=':(exclude)uv.lock'
    LOCAL_PATH_RE='/Users/|/home/'
    PRIVACY_RE='@gmail\.com|~/dotfiles|deluairbb|mddeluair'
    SECRET_RE='sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN (RSA|OPENSSH|EC|PGP) PRIVATE KEY-----|ANTHROPIC_API_KEY|OPENAI_API_KEY'

    fail=0
    if git grep -nE "$LOCAL_PATH_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >/dev/null 2>&1; then
        echo "ERROR: local absolute paths found in tracked files:" >&2
        git grep -nE "$LOCAL_PATH_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >&2 || true
        fail=1
    fi
    if git grep -nE "$PRIVACY_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >/dev/null 2>&1; then
        echo "ERROR: personal email or local dotfile reference found in tracked files:" >&2
        git grep -nE "$PRIVACY_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >&2 || true
        fail=1
    fi
    if git grep -nE "$SECRET_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >/dev/null 2>&1; then
        echo "ERROR: suspected secrets found in tracked files:" >&2
        git grep -nE "$SECRET_RE" -- . "$SELF_EXCLUDE" "$LOCK_EXCLUDE" >&2 || true
        fail=1
    fi
    if [ -d ".github/workflows" ]; then
        for wf in .github/workflows/*.yml .github/workflows/*.yaml; do
            [ -e "$wf" ] || continue
            if grep -Eq 'runs-on:[[:space:]]*(ubuntu|macos|windows)-' "$wf" \
                && grep -Eq '^[[:space:]]*(push|pull_request|schedule):' "$wf"; then
                echo "ERROR: billable hosted workflow trigger detected in $wf" >&2
                fail=1
            fi
        done
    fi
    if [ "$fail" -ne 0 ]; then
        exit 1
    fi
    echo "hygiene check passed (0 path leaks, 0 privacy leaks, 0 secrets, 0 hosted CI triggers)"
fi

echo
echo "verify.sh: all checks passed"
