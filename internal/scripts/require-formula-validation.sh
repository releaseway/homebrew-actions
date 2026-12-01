#!/usr/bin/env bash
set -euo pipefail

: "${GENERATE_RESULT:?GENERATE_RESULT is required}"
: "${VALIDATE_RESULT:?VALIDATE_RESULT is required}"

if [ "$GENERATE_RESULT" != "success" ] || [ "$VALIDATE_RESULT" != "success" ]; then
  printf '::error::Formula validation incomplete (generate=%s, validate=%s).\n' "$GENERATE_RESULT" "$VALIDATE_RESULT"
  exit 1
fi
