#!/usr/bin/env bash
#
# Static checks for the server stack in infra/server/terraform, with no cloud
# credentials: terraform fmt -check, terraform validate, tflint (with the AWS
# ruleset) and trivy config (HIGH and CRITICAL; accepted findings live in
# .trivyignore.yaml with a reason each). CI runs this in the
# terraform-check job; operators can run it before plan.
#
# Usage: infra/server/terraform/check.sh [TOOLS_DIR]
#   TOOLS_DIR  where pinned, checksum-verified tools are cached
#              (default: $TMPDIR/intent-terraform-tools). Tools already on
#              PATH are not used, so every run checks with the same versions.
#
# Needs network access to the Terraform registry and GitHub releases. Set
# GITHUB_TOKEN to avoid GitHub's anonymous rate limit for the tflint plugin.

set -euo pipefail

terraform_version=1.17.3
tflint_version=0.66.0
trivy_version=0.77.0

here=$(cd "$(dirname "$0")" && pwd)
tools=${1:-${TMPDIR:-/tmp}/intent-terraform-tools}

os=$(uname -s)
arch=$(uname -m)
case "$os/$arch" in
  Linux/x86_64)
    tf_platform=linux_amd64
    tf_sha=c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510
    tflint_sha=22be11cadc25cd02401e94c0ccc91aa63467debb8485c2a755d98f4c0a9d1e2e
    trivy_asset=Linux-64bit
    trivy_sha=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
    ;;
  Linux/aarch64 | Linux/arm64)
    tf_platform=linux_arm64
    tf_sha=f776c79bfd8ab9c2ddef36a2a2c27b8b44f9cd0ab56f7e6ce1e39e5884a985db
    tflint_sha=1105a0a5ddee7cdac7957a3475571a946b839192ea1bc0c722c6c4686001067e
    trivy_asset=Linux-ARM64
    trivy_sha=fd74c0251b136a68532f1cdbe38c3a52c2da1b4f11b0b81f643babfbc36ca595
    ;;
  Darwin/arm64)
    tf_platform=darwin_arm64
    tf_sha=1ec818694f4905a016f34daf131ea6e8a058d1c8fb031eca3b63a19d1f22d184
    tflint_sha=859b26af07ead7e65cee7eec9d050b2e2571dc28395b7a39191cae088cd67803
    trivy_asset=macOS-ARM64
    trivy_sha=83a0ed9b360e31c07b9bdfed3dadea01136f83fbe3b7f6f57112b2aa033783c5
    ;;
  Darwin/x86_64)
    tf_platform=darwin_amd64
    tf_sha=f5dc415ff9368b0856f3c97c90191bf4715f9f9cfcbd6e9c9926515cd1f9f2c4
    tflint_sha=e2d98b60adb2602a252ee9efb036e237edf13c8fda91f4d513d3357e1a01a889
    trivy_asset=macOS-64bit
    trivy_sha=80418b41b3371b2013a28d438f6051e0d430ba6619a71efb4bcb423b367fdfd7
    ;;
  *)
    echo "check.sh: unsupported platform $os/$arch" >&2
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

# fetch <url> <sha256> <file>: download once into $tools and verify.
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
    echo "check.sh: checksum mismatch for $url (got $got, want $want)" >&2
    rm -f "$file"
    exit 1
  fi
}

unzip_one() {
  python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract(sys.argv[2], sys.argv[3])' "$1" "$2" "$3"
}

bin=$tools/bin-$tf_platform
mkdir -p "$tools/dl" "$bin"

tf_zip=terraform_${terraform_version}_${tf_platform}.zip
fetch "https://releases.hashicorp.com/terraform/${terraform_version}/$tf_zip" "$tf_sha" "$tf_zip"
tflint_zip=tflint_${tflint_version}_${tf_platform}.zip
fetch "https://github.com/terraform-linters/tflint/releases/download/v${tflint_version}/tflint_${tf_platform}.zip" "$tflint_sha" "$tflint_zip"
trivy_tgz=trivy_${trivy_version}_${trivy_asset}.tar.gz
fetch "https://github.com/aquasecurity/trivy/releases/download/v${trivy_version}/$trivy_tgz" "$trivy_sha" "$trivy_tgz"

unzip_one "$tools/dl/$tf_zip" terraform "$bin"
unzip_one "$tools/dl/$tflint_zip" tflint "$bin"
tar -xzf "$tools/dl/$trivy_tgz" -C "$bin" trivy
chmod +x "$bin/terraform" "$bin/tflint" "$bin/trivy"

terraform=$bin/terraform
tflint=$bin/tflint
trivy=$bin/trivy

cd "$here"
export TF_IN_AUTOMATION=1
export TFLINT_PLUGIN_DIR=$tools/tflint-plugins

echo "== terraform fmt -check"
"$terraform" fmt -check -recursive -diff

echo "== terraform init (no backend) and validate"
# -lockfile=readonly: a provider change must come with an updated
# .terraform.lock.hcl (README.md, "Upgrading providers").
"$terraform" init -backend=false -input=false -lockfile=readonly -no-color >/dev/null
"$terraform" validate -no-color

echo "== terraform test (plan against mocked providers)"
# Plans with real variable values, so name length limits, preconditions and
# plan-time for_each keys fail here instead of at the first real plan.
"$terraform" test -no-color

echo "== tflint"
"$tflint" --init >/dev/null
"$tflint" --format compact --var-file staging.tfvars

echo "== trivy config"
# Only the Terraform scanner: the downloaded modules ship Kubernetes example
# manifests that are not part of this stack.
"$trivy" config --quiet --exit-code 1 --severity HIGH,CRITICAL \
  --misconfig-scanners terraform --ignorefile .trivyignore.yaml \
  --tf-vars staging.tfvars --cache-dir "$tools/trivy-cache" \
  "$here"

echo "terraform checks passed"
