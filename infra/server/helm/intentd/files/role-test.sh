#!/bin/sh
# Role checks on the internal mTLS listeners (templates/certs/role-test.yaml).
# Env: SERVER_ADDR (host:port of the servers' internal listeners), SERVER_NAME
# (the name their certificate carries), SERVER_PORT, ACCOUNTS_URL
# (https://<accounts internal Service>.<ns>.svc:<port>).
# Exits non-zero, listing every failed check, when any check fails.
set -u

SERVER="https://${SERVER_NAME}:${SERVER_PORT}"
CA=/certs/router/ca.crt
failed=0

# status <cert dir> <url> [curl args...]: the HTTP status, or 000 when no
# response came back (handshake refused, connection reset).
status() {
  dir=$1 url=$2
  shift 2
  curl --silent --output /dev/null --write-out '%{http_code}' --max-time 15 \
    --cacert "$CA" --cert "$dir/tls.crt" --key "$dir/tls.key" "$@" "$url" 2>/dev/null
}

# The server's certificate names SERVER_NAME; reach a pod through the test
# Service while verifying that name.
server() {
  status "$1" "$SERVER$2" --connect-to "${SERVER_NAME}:${SERVER_PORT}:${SERVER_ADDR}"
}

check() {
  name=$1 got=$2 want=$3
  if [ "$got" = "$want" ]; then
    echo "ok   $name (got $got)"
  else
    echo "FAIL $name: got $got, want $want"
    failed=1
  fi
}

# A response that is neither a refusal (000) nor 403: mTLS and the role passed.
check_admitted() {
  name=$1 got=$2
  case "$got" in
    000 | 403) echo "FAIL $name: got $got, want a response other than 000 or 403"; failed=1 ;;
    *) echo "ok   $name (got $got)" ;;
  esac
}

# Listeners up, and each role admitted on its own endpoints.
check "router cert reads accounts JWKS" "$(status /certs/router "$ACCOUNTS_URL/internal/v1/jwks")" 200
check_admitted "router cert on server /ws" "$(server /certs/router /ws)"
check_admitted "server cert on server /internal/forward" "$(server /certs/server /internal/forward)"

# No role SAN: refused at the handshake.
check "no-role cert refused by server"   "$(server /certs/norole /ws)" 000
check "no-role cert refused by accounts" "$(status /certs/norole "$ACCOUNTS_URL/internal/v1/jwks")" 000

# Unknown role: refused at the handshake.
check "unknown-role cert refused by server"   "$(server /certs/unknown /ws)" 000
check "unknown-role cert refused by accounts" "$(status /certs/unknown "$ACCOUNTS_URL/internal/v1/jwks")" 000

# Wrong role: authenticated, then 403 on the other role's endpoints.
check "router cert on server /internal/forward" "$(server /certs/router /internal/forward)" 403
check "server cert on server /ws"               "$(server /certs/server /ws)" 403
check "router cert on accounts tenant members"  "$(status /certs/router "$ACCOUNTS_URL/internal/v1/tenants/role-test/members")" 403

if [ "$failed" -ne 0 ]; then
  echo "role checks failed"
  exit 1
fi
echo "all role checks passed"
