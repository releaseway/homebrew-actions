#!/usr/bin/env bash
set -euo pipefail

# An empty value means generate did not succeed; require-formula-validation.sh reports that.
generate_attempt="${GENERATE_ATTEMPT:-}"
[ -n "$generate_attempt" ] || exit 0
: "${GITHUB_RUN_ATTEMPT:?GITHUB_RUN_ATTEMPT is required}"

if ! [[ "$generate_attempt" =~ ^[1-9][0-9]*$ ]]; then
  printf '::error::Invalid Formula generation attempt: %s.\n' "$generate_attempt"
  exit 1
fi

if [ "$generate_attempt" != "$GITHUB_RUN_ATTEMPT" ]; then
  printf '::error::Formula generation attempt mismatch (generate=%s, current=%s). Native receipts must all come from one attempt: re-run this publish call'"'"'s generate job (its dependents re-run with it) or all jobs. "Re-run failed jobs" cannot complete publication.\n' "$generate_attempt" "$GITHUB_RUN_ATTEMPT"
  exit 1
fi
