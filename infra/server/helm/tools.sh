#!/usr/bin/env bash
#
# Pinned, checksum-verified tools for the intentd chart checks, and the
# chart's vendored dependency. Sourced by check.sh and smoke-kind.sh:
#
#   . "$(dirname "$0")/tools.sh" TOOLS_DIR
#
# Sets $helm, $kubeconform, $kind and $kubectl (kind and kubectl only when
# NEED_KIND=1) and puts the NATS chart into intentd/charts. Tools already on
# PATH are not used, so every run checks with the same versions.

# The variables are for the sourcing script.
# shellcheck disable=SC2034

helm_version=v4.3.3
kubeconform_version=v0.8.0
kind_version=v0.33.0
kubectl_version=v1.38.0
nats_chart_version=1.3.16
nats_chart_sha=65cfd9be5b3867d0a1a1fa2cc8ab4e77e2a231fb96d2f9510e3156805d8c8365

helm_here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
tools=${1:-${TMPDIR:-/tmp}/intent-helm-tools}

os=$(uname -s)
arch=$(uname -m)
case "$os/$arch" in
  Linux/x86_64)
    platform=linux-amd64
    helm_sha=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
    kubeconform_sha=9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883
    kind_sha=aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
    kubectl_sha=1926169e7cc6b4db41157ea544fb523ef2bf610602d2685839e5628fea9c6cdd
    ;;
  Linux/aarch64 | Linux/arm64)
    platform=linux-arm64
    helm_sha=4df87b2eb63600185b960efb3eb16524e4cc50a0165555943639fae4ca462637
    kubeconform_sha=1f53fc8e81258197a35e8603054162a5af1de8c5af13746c71ab680d9534ed87
    kind_sha=20022bee6cfcd5086cb7234d218e3454e6090022f2a8f55d1fa7fcf42c3867a2
    kubectl_sha=221b7e17e75568a6b65f8c73e8c2db5392784c0083328b83e9c80e603817eee0
    ;;
  Darwin/arm64)
    platform=darwin-arm64
    helm_sha=f9159afca8952e25e7fd4f9b74b07cb402b11a6c38c5366f930cfd2ef27f5462
    kubeconform_sha=f84f4dfbebf4a6b0b230385fa065a39ea35e02608c2b50d025dcf64775a69d67
    kind_sha=0c8c7dbe5e23594a198b786c4bc13dacc101fa6196b0cb0b23a1ca44e61f4b4f
    kubectl_sha=6a684d35df8804a63611144380b918cbcc0874a316f0c41917fbb1c167b2b978
    ;;
  Darwin/x86_64)
    platform=darwin-amd64
    helm_sha=5507653dc84c6df03802241446486777b421737ea15cf16f5bc59db8b31244fe
    kubeconform_sha=71dbc87ac9f24099a62b93570e65aa06312ba6ac8aea63b7f86e9d999edf5a92
    kind_sha=5a99f26f57246dc9319dd294803313197a0f34d33c525b3ea8b655db5916ece0
    kubectl_sha=6794699814a5bb1f461b8ce06b6c4edde128273810d683032be8a2a752496f68
    ;;
  *)
    echo "tools.sh: unsupported platform $os/$arch" >&2
    exit 2
    ;;
esac

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# fetch <url> <sha256> <file>: download once into $tools/dl and verify.
fetch() {
  local url=$1 want=$2 file=$tools/dl/$3 got=
  if [ -f "$file" ]; then
    got=$(sha256_of "$file")
  fi
  if [ "$got" != "$want" ]; then
    curl -sSfL --retry 3 -o "$file.part" "$url"
    mv "$file.part" "$file"
    got=$(sha256_of "$file")
  fi
  if [ "$got" != "$want" ]; then
    echo "tools.sh: checksum mismatch for $url (got $got, want $want)" >&2
    rm -f "$file"
    exit 1
  fi
}

bin=$tools/bin-$platform
mkdir -p "$tools/dl" "$bin"

fetch "https://get.helm.sh/helm-$helm_version-$platform.tar.gz" "$helm_sha" "helm-$helm_version-$platform.tar.gz"
tar -xzf "$tools/dl/helm-$helm_version-$platform.tar.gz" -C "$bin" --strip-components=1 "$platform/helm"
fetch "https://github.com/yannh/kubeconform/releases/download/$kubeconform_version/kubeconform-$platform.tar.gz" \
  "$kubeconform_sha" "kubeconform-$kubeconform_version-$platform.tar.gz"
tar -xzf "$tools/dl/kubeconform-$kubeconform_version-$platform.tar.gz" -C "$bin" kubeconform
helm=$bin/helm
kubeconform=$bin/kubeconform

if [ "${NEED_KIND:-0}" = 1 ]; then
  fetch "https://github.com/kubernetes-sigs/kind/releases/download/$kind_version/kind-$platform" \
    "$kind_sha" "kind-$kind_version-$platform"
  fetch "https://dl.k8s.io/release/$kubectl_version/bin/${platform/-//}/kubectl" \
    "$kubectl_sha" "kubectl-$kubectl_version-$platform"
  cp "$tools/dl/kind-$kind_version-$platform" "$bin/kind"
  cp "$tools/dl/kubectl-$kubectl_version-$platform" "$bin/kubectl"
  chmod +x "$bin/kind" "$bin/kubectl"
  kind=$bin/kind
  kubectl=$bin/kubectl
fi

# The NATS chart (Chart.yaml dependency, Chart.lock), vendored from its
# release without a helm repo: same file as the repo index serves.
nats_tgz=nats-$nats_chart_version.tgz
fetch "https://github.com/nats-io/k8s/releases/download/nats-$nats_chart_version/$nats_tgz" "$nats_chart_sha" "$nats_tgz"
mkdir -p "$helm_here/intentd/charts"
cp "$tools/dl/$nats_tgz" "$helm_here/intentd/charts/$nats_tgz"
