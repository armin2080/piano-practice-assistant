#!/usr/bin/env bash
#
# Verify the public HTTPS endpoint that Alexa will call.
#
# Usage:
#   scripts/verify_public_endpoint.sh piano.example.com
#
# Read-only: it sends a health check and an unsigned Alexa request. It never
# writes to the database and never prints secrets. Run it after adding the
# public hostname to the Cloudflare Tunnel.

set -uo pipefail

host="${1:-}"
if [[ -z "$host" ]]; then
  echo "Usage: $0 <hostname>" >&2
  exit 1
fi
host="${host#https://}"
host="${host#http://}"
host="${host%%/*}"
base="https://${host}"

body_file="$(mktemp)"
trap 'rm -f "$body_file"' EXIT

fail=0
check() {
  local label="$1" expected="$2" actual="$3"
  if [[ "$actual" == "$expected" ]]; then
    printf '  ok    %-34s %s\n' "$label" "$actual"
  else
    printf '  FAIL  %-34s %s (expected %s)\n' "$label" "$actual" "$expected"
    fail=$((fail + 1))
  fi
}

echo "Endpoint: $base"

echo
echo "TLS"
if openssl_out=$(echo | timeout 10 openssl s_client -servername "$host" -connect "${host}:443" 2>/dev/null); then
  issuer=$(printf '%s' "$openssl_out" | openssl x509 -noout -issuer 2>/dev/null | sed 's/^issuer=//')
  expiry=$(printf '%s' "$openssl_out" | openssl x509 -noout -enddate 2>/dev/null | sed 's/^notAfter=//')
  san=$(printf '%s' "$openssl_out" | openssl x509 -noout -ext subjectAltName 2>/dev/null | tail -1 | tr -d ' ')
  verify=$(printf '%s' "$openssl_out" | grep -c 'Verify return code: 0 (ok)')
  echo "  issuer:  ${issuer:-unknown}"
  echo "  expires: ${expiry:-unknown}"
  echo "  SAN:     ${san:-unknown}"
  check "chain verifies" "1" "$verify"
else
  echo "  FAIL  could not open a TLS connection to ${host}:443"
  fail=$((fail + 1))
fi

echo
echo "HTTP"
code=$(curl -s -o "$body_file" -w '%{http_code}' --max-time 15 "$base/health")
check "/health" "200" "$code"
if [[ -s "$body_file" ]]; then
  echo "  body:    $(head -c 200 "$body_file")"
fi
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 -X POST "$base/alexa")
check "POST /alexa unsigned" "401" "$code"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$base/manage")
check "/manage unauthenticated" "401" "$code"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$base/api/v1/songs")
check "/api/v1 unauth" "401" "$code"

echo
echo "Latency (Alexa allows about 8s per request)"
time_total=$(curl -s -o /dev/null -w '%{time_total}' --max-time 15 "$base/health")
echo "  /health total: ${time_total}s"

echo
if (( fail )); then
  echo "RESULT: $fail check(s) failed."
  exit 1
fi
echo "RESULT: endpoint is ready for the Alexa console."
