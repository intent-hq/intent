#!/usr/bin/env bash
#
# Static checks for the intentd chart in infra/server/helm/intentd, with no
# cluster: helm lint, helm template for the production defaults, staging and
# the kind smoke values, kubeconform (strict, Kubernetes and CRD schemas),
# the Secret contract in README.md against the Secrets the workloads
# reference, and the chart's refusals of unsafe values. CI runs this in the
# helm-check job.
#
# Usage: infra/server/helm/check.sh [TOOLS_DIR]
#   TOOLS_DIR  where pinned, checksum-verified tools are cached
#              (default: $TMPDIR/intent-helm-tools).
#
# Needs network access to GitHub releases, get.helm.sh and the pinned
# schema repositories.

set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source-path=SCRIPTDIR source=tools.sh
. "$here/tools.sh" "${1:-}"

# Kubernetes version of the EKS stack (Terraform kubernetes_version) and
# pinned schema sources.
kube_version=1.35.0
k8s_schemas=https://raw.githubusercontent.com/yannh/kubernetes-json-schema/d1c4696e4196b30341bd6831f1eaead0585ce936
crd_schemas=https://raw.githubusercontent.com/datreeio/CRDs-catalog/6e41066928e40c53fca051e347546547ec96bb43

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

sha=0123456789abcdef0123456789abcdef01234567
required=(
  --set "imageSha=$sha"
  --set router.targetGroupBinding.targetGroupARN=arn:aws:elasticloadbalancing:us-east-2:000000000000:targetgroup/router/0
  --set accounts.targetGroupBinding.targetGroupARN=arn:aws:elasticloadbalancing:us-east-2:000000000000:targetgroup/accounts/0
  --set certs.public.acme.email=ops@example.com
  --set certs.public.route53.hostedZoneID=Z0000000000000000000
  --set global.environment=check
  --set global.region=us-east-2
)

render() { # render <name> [helm args...]
  local name=$1
  shift
  "$helm" template intentd "$here/intentd" --namespace intentd "$@" >"$work/$name.yaml"
}

echo "== helm lint"
"$helm" lint --strict "$here/intentd" "${required[@]}"
"$helm" lint --strict "$here/intentd" -f "$here/staging.values.yaml" "${required[@]}"
"$helm" lint --strict "$here/intentd" "${required[@]}" --set repos.enabled=true

echo "== helm template"
render default "${required[@]}"
render staging -f "$here/staging.values.yaml" "${required[@]}"
render smoke -f "$here/smoke/values.yaml" --set "imageSha=$sha"
render repos "${required[@]}" \
  --set repos.enabled=true \
  --set repos.serviceAccount.roleArn=arn:aws:iam::111111111111:role/intent-check-repos \
  --set repos.bucket=intent-check-objects \
  --set repos.tenantRoleArn=arn:aws:iam::111111111111:role/intent-check-repos-tenant
render server-objects "${required[@]}" \
  --set server.serviceAccount.roleArn=arn:aws:iam::111111111111:role/intent-check-server \
  --set server.objects.bucket=intent-check-objects \
  --set server.objects.tenantRoleArn=arn:aws:iam::111111111111:role/intent-check-server-tenant

echo "== kubeconform"
for name in default staging smoke repos server-objects; do
  "$kubeconform" -strict -summary -kubernetes-version "$kube_version" \
    -schema-location "$k8s_schemas/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json" \
    -schema-location "$crd_schemas/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
    "$work/$name.yaml"
done

echo "== Secret contract (README.md) against the rendered workloads"
# With every optional Secret on, so each contract row must be referenced.
render contract "${required[@]}" --set secrets.ghcrPull.enabled=true --set repos.enabled=true
python3 -I "$here/contract.py" "$here/README.md" "$work/contract.yaml"

echo "== a change to the shared cloud ConfigMap rolls every workload"
# ConfigMap env vars are read at pod creation, so all three pod templates
# must change when it does, even with the same imageSha.
render recloud "${required[@]}" --set cloud.issuer=https://accounts.example.com \
  --set cloud.accountsPublicUrl=https://accounts.example.com/ --set cloud.domain=cloud.example.com
python3 -I - "$work/default.yaml" "$work/recloud.yaml" <<'PY'
import re, sys
def sums(path):
    out = {}
    for doc in open(path, encoding="utf-8").read().split("\n---\n"):
        kind = re.search(r"^kind: (\S+)", doc, re.M)
        if not kind or kind.group(1) != "Deployment":
            continue
        name = re.search(r"^  name: (\S+)", doc, re.M).group(1)
        found = re.findall(r"checksum/cloud-config: \"?([0-9a-f]+)", doc)
        out[name] = found[0] if found else None
    return out
before, after = sums(sys.argv[1]), sums(sys.argv[2])
bad = [n for n in before if before[n] is None or before[n] == after.get(n)]
if len(before) != 3 or bad:
    sys.exit(f"check.sh: pod templates that a cloud config change does not roll: {bad or sorted(before)}")
print("rolled: " + ", ".join(sorted(before)))
PY

echo "== an external NATS (natsClient.url, nats.enabled=false) reaches every workload"
render external-nats "${required[@]}" --set nats.enabled=false --set natsClient.url=tls://nats.example.com:4222
for var in INTENTD_NATS_URL INTENTD_ROUTER_NATS_URL INTENTD_ACCOUNTS_NATS_URL; do
  if ! grep -A1 -- "- name: $var\$" "$work/external-nats.yaml" | grep -q 'tls://nats.example.com:4222'; then
    echo "check.sh: $var does not point at the external NATS" >&2
    exit 1
  fi
done
if grep -q 'kind: StatefulSet' "$work/external-nats.yaml"; then
  echo "check.sh: nats.enabled=false still renders the NATS StatefulSet" >&2
  exit 1
fi
echo "external NATS: all three workloads"

echo "== refusals"
# expect_fail <message part> [helm args...]: rendering must fail, naming it.
expect_fail() {
  local want=$1 out
  shift
  if out=$("$helm" template intentd "$here/intentd" "$@" 2>&1); then
    echo "check.sh: rendering succeeded, want a failure naming: $want ($*)" >&2
    exit 1
  fi
  if [[ $out != *"$want"* ]]; then
    echo "check.sh: rendering failed without naming \"$want\": $out" >&2
    exit 1
  fi
  echo "refused: $want"
}
with_tgb=("${required[@]:2}")
expect_fail "imageSha must be a full 40-character" "${with_tgb[@]}"
expect_fail "imageSha must be a full 40-character" "${with_tgb[@]}" --set imageSha=latest
expect_fail "router.targetGroupBinding.targetGroupARN is required" --set "imageSha=$sha" \
  --set accounts.targetGroupBinding.targetGroupARN=x "${required[@]:6}"
expect_fail "must be the origin of cloud.accountsPublicUrl" "${required[@]}" \
  --set cloud.issuer=https://accounts.example.com
expect_fail "server.terminationGracePeriodSeconds must be at least 90" "${required[@]}" \
  --set server.terminationGracePeriodSeconds=60
expect_fail "router.terminationGracePeriodSeconds must be at least 60" "${required[@]}" \
  --set router.terminationGracePeriodSeconds=30
expect_fail "router.terminationGracePeriodSeconds must exceed router.preStopSleepSeconds" "${required[@]}" \
  --set router.preStopSleepSeconds=40
expect_fail "accounts.terminationGracePeriodSeconds must exceed accounts.preStopSleepSeconds" "${required[@]}" \
  --set accounts.terminationGracePeriodSeconds=30
expect_fail "router.mode spread needs server.forwarding" "${required[@]}" --set router.mode=spread
expect_fail "nats.fullnameOverride must be" "${required[@]}" --set fullnameOverride=other
expect_fail "the nats TLS secretNames must be" "${required[@]}" \
  --set nats.config.nats.tls.secretName=elsewhere
expect_fail "cloud.domain needs accounts.enabled" "${required[@]}" --set accounts.enabled=false
expect_fail "certs.public.acme.email is required" "${required[@]}" --set certs.public.acme.email=
expect_fail "certs.public.route53.hostedZoneID is required" "${required[@]}" \
  --set certs.public.route53.hostedZoneID=
expect_fail "secrets.prefix is required" "${required[@]}" --set global.environment=
expect_fail "secrets.region is required" "${required[@]}" --set global.region=
expect_fail "secrets.oauthProviders: unknown provider" "${required[@]}" \
  --set 'secrets.oauthProviders={gitlab}'

echo "== certificates and secrets (tests/test_certs_secrets.py)"
HELM_BIN=$helm REQUIRE_HELM=1 python3 -S -B "$here/intentd/tests/test_certs_secrets.py"

echo "== repository service (tests/test_repos.py)"
HELM_BIN=$helm REQUIRE_HELM=1 python3 -S -B "$here/intentd/tests/test_repos.py"

echo "== server object storage (tests/test_server_objects.py)"
HELM_BIN=$helm REQUIRE_HELM=1 python3 -S -B "$here/intentd/tests/test_server_objects.py"

echo "== network policy & EKS parity (tests/test_network_policy.py)"
HELM_BIN=$helm REQUIRE_HELM=1 python3 -S -B "$here/intentd/tests/test_network_policy.py"

echo "helm checks passed"
