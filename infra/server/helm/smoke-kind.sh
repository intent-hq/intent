#!/usr/bin/env bash
#
# kind smoke test for the intentd chart: a one-node cluster with local
# Postgres, the chart's 3-node NATS (TLS), both migrate Jobs, intentd-accounts,
# two dynamic intentd-servers and the router, all with the chart's real
# settings (internal mTLS, key files, NetworkPolicies). It then places one
# tenant and checks that the router serves it: a WebSocket upgrade through the
# router reaches the tenant's holder, whose bearer check answers 401 (the
# router itself never answers 401; it answers 404 for an unknown tenant and
# 503 while no server holds it).
#
# Usage: infra/server/helm/smoke-kind.sh [TOOLS_DIR]
#   IMAGE_SHA     intentd commit whose published images to run (default: the
#                 newest commit with a complete- marker at or before the
#                 packages/intentd pin of this checkout)
#   KEEP_CLUSTER  1: keep the cluster for debugging (kind delete cluster
#                 --name <printed name> removes it)
#   KIND_EXPERIMENTAL_PROVIDER=podman for podman instead of Docker.
#   GITHUB_TOKEN  optional, for the GitHub API's rate limit
#
# Needs Docker or podman, openssl, curl and python3.

set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
export NEED_KIND=1
# shellcheck source-path=SCRIPTDIR source=tools.sh
. "$here/tools.sh" "${1:-}"

postgres_image=docker.io/library/postgres:18-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5
ns=intentd
cluster=intentd-smoke-$$
work=$(mktemp -d)
export KUBECONFIG=$work/kubeconfig

step() { printf '\n== %s\n' "$*"; }

cleanup() {
  local status=$?
  if [ "$status" -ne 0 ] && [ -s "$KUBECONFIG" ]; then
    step "diagnostics (exit $status)"
    "$kubectl" -n "$ns" get pods,jobs -o wide 2>&1 || true
    "$kubectl" -n "$ns" get events --sort-by=.lastTimestamp 2>&1 | tail -40 || true
    for pod in $("$kubectl" -n "$ns" get pods -o name 2>/dev/null); do
      echo "--- $pod"
      "$kubectl" -n "$ns" logs "$pod" --all-containers --tail=40 2>&1 || true
    done
  fi
  if [ "${KEEP_CLUSTER:-0}" = 1 ]; then
    echo "kept cluster $cluster (KUBECONFIG=$KUBECONFIG)"
  else
    "$kind" delete cluster --name "$cluster" >/dev/null 2>&1 || true
    rm -rf "$work"
  fi
  exit "$status"
}
trap cleanup EXIT

# curl with a deadline, so a stalled registry or API call fails the run.
fetch() { curl -sSf --retry 3 --max-time 60 "$@"; }

if [ -z "${IMAGE_SHA:-}" ]; then
  # The newest commit with a complete image set at or before this checkout's
  # intentd pin (the gitlink, so no submodule checkout is needed): the
  # result follows the pin, not whatever intentd main is now.
  pin=$(git -C "$(git -C "$here" rev-parse --show-toplevel)" ls-tree HEAD packages/intentd | awk '{print $3}')
  : "${pin:?no packages/intentd gitlink in this checkout}"
  token=$(fetch "https://ghcr.io/token?scope=repository:intent-hq/intentd-server:pull" |
    python3 -I -c 'import json,sys; print(json.load(sys.stdin)["token"])')
  tags=$(fetch -H "Authorization: Bearer $token" \
    "https://ghcr.io/v2/intent-hq/intentd-server/tags/list?n=10000")
  auth=()
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    auth=(-H "Authorization: Bearer $GITHUB_TOKEN")
  fi
  # Assigned first, so a failed API call stops the run (set -e) instead of
  # looking like "no complete image set".
  history=$(fetch "${auth[@]}" "https://api.github.com/repos/intent-hq/intentd/commits?sha=$pin&per_page=100" |
    python3 -I -c 'import json,sys; [print(c["sha"]) for c in json.load(sys.stdin)]')
  for commit in $history; do
    if [[ $tags == *"\"complete-$commit\""* ]]; then
      IMAGE_SHA=$commit
      break
    fi
  done
  : "${IMAGE_SHA:?no complete- image set among the 100 intentd commits up to the pin $pin}"
fi
echo "images: $IMAGE_SHA"

step "kind cluster $cluster"
"$kind" create cluster --name "$cluster" --kubeconfig "$KUBECONFIG" --wait 120s
"$kubectl" create namespace "$ns"

step "Postgres"
"$kubectl" -n "$ns" apply -f - <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: {name: postgres}
spec:
  selector: {matchLabels: {app: postgres}}
  template:
    metadata: {labels: {app: postgres}}
    spec:
      containers:
        - name: postgres
          image: $postgres_image
          env:
            - {name: POSTGRES_PASSWORD, value: smoke}
          ports: [{containerPort: 5432}]
          # Over TCP: the image's first-start setup runs a temporary server
          # on the Unix socket only, which pg_isready on the socket would
          # report ready just before it stops.
          readinessProbe:
            exec: {command: [pg_isready, -h, 127.0.0.1, -U, postgres]}
            periodSeconds: 2
---
apiVersion: v1
kind: Service
metadata: {name: postgres}
spec:
  selector: {app: postgres}
  ports: [{port: 5432}]
EOF
"$kubectl" -n "$ns" rollout status deploy/postgres --timeout=180s
psql() { "$kubectl" -n "$ns" exec deploy/postgres -- psql -h 127.0.0.1 -v ON_ERROR_STOP=1 -U postgres "$@"; }
# The real server is the one on TCP; wait until it answers a query.
ready=
for _ in $(seq 1 60); do
  if "$kubectl" -n "$ns" exec deploy/postgres -- psql -h 127.0.0.1 -U postgres -Atc 'SELECT 1' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ -z "$ready" ]; then
  echo "smoke: Postgres did not accept TCP connections" >&2
  exit 1
fi
psql -c 'CREATE DATABASE tenants' -c 'CREATE DATABASE accounts'
pg=postgres://postgres:smoke@postgres.$ns.svc:5432

step "certificates (one internal CA, as cert-manager issues them)"
certs=$work/certs
mkdir -p "$certs"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 \
  -subj /CN=smoke-internal-ca -keyout "$certs/ca.key" -out "$certs/ca.crt" 2>/dev/null
# leaf <name> <extensions>
leaf() {
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$1" \
    -keyout "$certs/$1.key" -out "$certs/$1.csr" 2>/dev/null
  printf '%s\n' "$2" >"$certs/$1.ext"
  openssl x509 -req -in "$certs/$1.csr" -CA "$certs/ca.crt" -CAkey "$certs/ca.key" \
    -CAcreateserial -days 2 -extfile "$certs/$1.ext" -out "$certs/$1.crt" 2>/dev/null
}
leaf router-internal "subjectAltName=URI:urn:intent:peer:router
extendedKeyUsage=clientAuth"
leaf server-internal "subjectAltName=URI:urn:intent:peer:server,DNS:intentd-server.internal
extendedKeyUsage=serverAuth,clientAuth"
leaf accounts-internal "subjectAltName=DNS:intentd-accounts-internal,DNS:intentd-accounts-internal.$ns.svc,DNS:intentd-accounts-internal.$ns.svc.cluster.local
extendedKeyUsage=serverAuth"
leaf nats "subjectAltName=DNS:intentd-nats,DNS:intentd-nats.$ns.svc,DNS:*.intentd-nats-headless.$ns.svc,DNS:*.intentd-nats-headless.$ns.svc.cluster.local
extendedKeyUsage=serverAuth,clientAuth"
leaf router-cloud "subjectAltName=DNS:*.cloud.smoke.test
extendedKeyUsage=serverAuth"
tls_secret() { # tls_secret <secret suffix> <leaf>
  "$kubectl" -n "$ns" create secret generic "intentd-$1" --type=kubernetes.io/tls \
    --from-file=tls.crt="$certs/$2.crt" --from-file=tls.key="$certs/$2.key" \
    --from-file=ca.crt="$certs/ca.crt" >/dev/null
}
tls_secret router-mtls router-internal
tls_secret server-mtls server-internal
tls_secret accounts-internal-tls accounts-internal
tls_secret nats-tls nats
tls_secret router-cloud-tls router-cloud

step "Secrets"
key() { head -c 32 /dev/urandom | base64; }
for ring in server-keyring accounts-keyring; do
  "$kubectl" -n "$ns" create secret generic "intentd-$ring" \
    --from-literal=keys="smoke=$(key)" --from-literal=active=smoke >/dev/null
done
# No pooler in the test: the pooler and direct URLs name the same server.
for db in neki-pooler:tenants neki-direct:tenants neki-provisioner:tenants \
  accounts-db-pooler:accounts accounts-db-direct:accounts; do
  "$kubectl" -n "$ns" create secret generic "intentd-${db%%:*}" --from-literal=url="$pg/${db#*:}" >/dev/null
done
"$kubectl" -n "$ns" create secret generic intentd-accounts-oauth \
  --from-literal=INTENTD_ACCOUNTS_GITHUB_CLIENT_ID=smoke \
  --from-literal=INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET=smoke >/dev/null
# The NATS config includes auth.conf; without nsc the test runs no operator.
"$kubectl" -n "$ns" create secret generic intentd-nats-auth \
  --from-literal=auth.conf='# smoke test: no operator, no credentials' >/dev/null

step "helm install (migrate Jobs run first as hooks)"
"$helm" install intentd "$here/intentd" -n "$ns" -f "$here/smoke/values.yaml" \
  --set imageSha="$IMAGE_SHA" --wait --timeout 15m
"$kubectl" -n "$ns" get pods -o wide

step "every pod passed its probes; servers registered with pod addresses"
"$kubectl" -n "$ns" wait --for=condition=Ready pod -l app.kubernetes.io/part-of=intentd --timeout=60s
psql -d tenants -At -c 'SELECT instance_id, internal_addr FROM server_process WHERE expires_at > now() ORDER BY 1' | tee "$work/processes"
for pod in $("$kubectl" -n "$ns" get pods -l app.kubernetes.io/name=intentd-server -o jsonpath='{range .items[*]}{.metadata.name}={.status.podIP}{"\n"}{end}'); do
  if ! grep -qx "${pod%%=*}|${pod#*=}:5192" "$work/processes"; then
    echo "smoke: server ${pod%%=*} did not register ${pod#*=}:5192" >&2
    exit 1
  fi
done

step "servers joined NATS over TLS (internal CA trusted through SSL_CERT_DIR)"
healthy=
for _ in $(seq 1 30); do
  healthy=$(psql -d tenants -At -c 'SELECT bool_and(nats_healthy) FROM server_process WHERE expires_at > now()')
  if [ "$healthy" = t ]; then
    break
  fi
  sleep 2
done
if [ "$healthy" != t ]; then
  echo "smoke: a server reports nats_healthy = $healthy" >&2
  exit 1
fi
echo "nats_healthy on every server"

step "place tenant smoke"
psql -d tenants -c "INSERT INTO tenant_placement (tenant, kind) VALUES ('smoke', 'static')"

step "the router serves it"
"$kubectl" -n "$ns" port-forward svc/intentd-router 15191:5191 >"$work/port-forward.log" 2>&1 &
forward=$!
code=
for _ in $(seq 1 90); do
  code=$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: c21va2Utc21va2Utc21va2U=' https://127.0.0.1:15191/ws || true)
  if [ "$code" = 401 ]; then
    break
  fi
  sleep 2
done
kill "$forward" 2>/dev/null || true
if [ "$code" != 401 ]; then
  echo "smoke: the router answered $code, want 401 from the tenant's holder" >&2
  exit 1
fi
holder=$(psql -d tenants -At -c "SELECT holder_hint FROM tenant_placement WHERE tenant = 'smoke'")
echo "router → holder $holder answered 401 (bearer check): the router serves tenant smoke"

step "helm upgrade reruns the migrate Jobs"
"$helm" upgrade intentd "$here/intentd" -n "$ns" -f "$here/smoke/values.yaml" \
  --set imageSha="$IMAGE_SHA" --set server.maxTenants=6 --wait --timeout 10m

echo
echo "smoke-kind: passed"
