#!/usr/bin/env bash
# Prove the secret scan still bites (issue #274): seed a fake key in a fixture
# of a throwaway folder, expect gitleaks to fail, remove the key, and
# expect it to pass. Usage: secret_scan_selftest.sh <path to .gitleaks.toml>
set -euo pipefail

config="${1:?usage: secret_scan_selftest.sh <config>}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/tests/fixtures"

# Built from two halves so this script itself never holds a whole key.
fake_key="ghp_""Zx9Qw3Er5Ty7Ui9Op1As3Df5Gh7Jk9Lz2Xc4V"
printf 'GITHUB_TOKEN = "%s"\n' "$fake_key" > "$work/tests/fixtures/settings.py"

if gitleaks dir --no-banner --redact --config "$config" "$work/tests"; then
    echo "FAIL: the scan passed a fixture holding a fake key" >&2
    exit 1
fi
echo "ok: the scan fails on the seeded key"

printf 'GITHUB_TOKEN = "read from the environment"\n' > "$work/tests/fixtures/settings.py"
if ! gitleaks dir --no-banner --redact --config "$config" "$work/tests"; then
    echo "FAIL: the scan still fails once the key is removed" >&2
    exit 1
fi
echo "ok: the scan passes once the key is removed"
