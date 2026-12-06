#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/shipped-in.sh"
# The interpreter that runs the script under test defaults to the one running
# this suite; the Bash 3.2 compatibility pass at the end re-executes the suite
# with it set to a real Bash 3.
script_bash=${SHIPPED_IN_TEST_BASH:-$BASH}
temp_dir=$(mktemp -d)
bin_dir="$temp_dir/bin"
stub_dir="$temp_dir/stub"
mkdir -p "$bin_dir" "$stub_dir"
trap 'rm -rf "$temp_dir"' EXIT

fail() {
  echo "shipped-in test failed: $*" >&2
  exit 1
}

for command in bash cat grep head mktemp python3 rm; do
  ln -s "$(command -v "$command")" "$bin_dir/$command"
done

# Stub gh: releases from $GH_STUB_DIR/releases, compare statuses from
# $GH_STUB_DIR/compare/<owner>__<repo>/<base>...<head>, manifests from
# $GH_STUB_DIR/manifest/<tag>.json, the cloudlands-fe Release Alpha run list
# from $GH_STUB_DIR/runs.json and its jobs from $GH_STUB_DIR/jobs/<run id>.json.
# The intentd release-plz probe reads main HEAD from $GH_STUB_DIR/intentd-head,
# open Release PR numbers (post --jq) from $GH_STUB_DIR/intentd-prs, Release-plz
# runs from $GH_STUB_DIR/intentd-runs.json, their jobs from the same jobs/
# directory, crates/intentd/Cargo.toml from $GH_STUB_DIR/intentd-cargo.toml and
# tag commits from $GH_STUB_DIR/intentd-tags/<tag>. Once main HEAD was read,
# $GH_STUB_DIR/intentd-head.next (if any) answers later reads (main moved).
# The repeated-failure probe reads recent main Release-plz runs from
# $GH_STUB_DIR/intentd-history.json, job logs from $GH_STUB_DIR/logs/<job id>
# and every open PR (raw pulls JSON, also read by the superseding-release
# probe) from $GH_STUB_DIR/intentd-fix-prs.json;
# $GH_STUB_DIR/old-gh makes it reject
# --allow-escape-sequences like gh releases before that flag.
# Sitter carriage reads an intentd commit's changed files (post --jq) from
# $GH_STUB_DIR/intentd-files/<sha> (default: one daemon file), sitter-v tag
# refs from $GH_STUB_DIR/sitter-tags, Release sitter (release-sitter.yml) push
# runs from $GH_STUB_DIR/sitter-runs.json and crates/intentd-sitter/Cargo.toml
# at intentd main HEAD from $GH_STUB_DIR/sitter-cargo.toml, and each sitter
# tag's public intent-hq/intentd-releases mirror (post --jq "<draft>\t<asset
# count>") from $GH_STUB_DIR/mirror/<tag> (missing = HTTP 404).
# The intentd Release (cargo-dist) probe reads tag push runs of v-release.yml
# from $GH_STUB_DIR/intentd-release-runs.json, their jobs and logs from the
# same jobs/ and logs/ directories.
# A stub file holding "@404" answers like gh does for a missing ref.
# The rate-limit probe (`api repos/intent-hq/cloudlands-releases`) succeeds
# unless $GH_STUB_DIR/probe.fail exists; its content names the failure mode
# (one of the modes below, empty = ratelimit).
# Every invocation is appended to GH_TEST_LOG.
# GH_STUB_FAIL selects a failure mode (1 = generic, or one of the gh error
# texts below); GH_STUB_FAIL_ON narrows it to one subcommand ("release list",
# "api", "release download", "run list"), default every call.
cat >"$bin_dir/gh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$GH_TEST_LOG"
stub_fail() {
  case "$1" in
    1) echo "stub: gh unavailable" >&2 ;;
    ratelimit) echo "gh: API rate limit exceeded for user ID 526899. If you reach out to GitHub Support for help, please include the request ID 1234:ABCD. (HTTP 403)" >&2 ;;
    ratelimit-rest) echo "HTTP 403: API rate limit exceeded for user ID 526899. (https://api.github.com/repos/intent-hq/cloudlands-releases/releases/tags/v2.3.0)" >&2 ;;
    5xx) echo "gh: Server Error (HTTP 502)" >&2 ;;
    network) echo "error connecting to api.github.com" >&2; echo "check your internet connection or https://githubstatus.com" >&2 ;;
    noroute) echo 'Post "https://api.github.com/graphql": dial tcp 172.182.252.137:443: connect: no route to host' >&2 ;;
    noroute-bare) echo 'read: connect: no route to host' >&2 ;;
    hostdown-bare) echo 'connect: host is down' >&2 ;;
    dial) echo 'Get "https://api.github.com/repos/intent-hq/cloudlands-releases": dial tcp 140.82.112.6:443: connect: host is down' >&2 ;;
    forbidden) echo "gh: Resource not accessible by personal access token (HTTP 403)" >&2 ;;
    notfound) echo "release not found" >&2 ;;
    *) echo "stub: unknown failure mode $1" >&2 ;;
  esac
  exit 1
}
fail_on=${GH_STUB_FAIL_ON:-}
if [[ -n "${GH_STUB_FAIL:-}" && ( -z "$fail_on" || "$fail_on" == "$1" || "$fail_on" == "$1 $2" ) ]]; then
  stub_fail "$GH_STUB_FAIL"
fi
case "$1 $2" in
  "release list")
    [[ "$*" == *"--repo intent-hq/cloudlands-releases"* ]] || exit 1
    cat "$GH_STUB_DIR/releases"
    [[ -f "$GH_STUB_DIR/releases.fail" ]] && { echo "stub: release list truncated" >&2; exit 1; }
    exit 0 ;;
  "api repos/"*)
    path=${2#repos/}
    if [[ "$path" == intent-hq/cloudlands-releases && $# -eq 2 ]]; then
      if [[ -f "$GH_STUB_DIR/probe.fail" ]]; then
        probe_mode=$(<"$GH_STUB_DIR/probe.fail")
        stub_fail "${probe_mode:-ratelimit}"
      fi
      echo '{"full_name":"intent-hq/cloudlands-releases"}'
      exit 0
    fi
    bare=${path%%\?*}
    if [[ "$bare" == intent-hq/intentd/git/ref/heads/main ]]; then
      file="$GH_STUB_DIR/intentd-head"
      if [[ -f "$GH_STUB_DIR/intentd-head.read" && -f "$GH_STUB_DIR/intentd-head.next" ]]; then
        file="$GH_STUB_DIR/intentd-head.next"
      fi
      : >"$GH_STUB_DIR/intentd-head.read"
    elif [[ "$bare" == intent-hq/intentd/commits/* && "$*" == *"--jq .files[].filename"* ]]; then
      [[ "$*" == *" --paginate"* ]] || { echo "stub: commit files fetched without --paginate" >&2; exit 1; }
      file="$GH_STUB_DIR/intentd-files/${bare##*/}"
      [[ -f "$file" ]] || { echo crates/intentd/src/main.rs; exit 0; }
    elif [[ "$bare" == intent-hq/intentd/commits/* ]]; then
      file="$GH_STUB_DIR/intentd-tags/${bare##*/}"
    elif [[ "$bare" == intent-hq/intentd/git/matching-refs/tags/sitter-v ]]; then
      [[ "$*" == *" --paginate"* ]] || { echo "stub: sitter tags fetched without --paginate" >&2; exit 1; }
      file="$GH_STUB_DIR/sitter-tags"
    elif [[ "$bare" == intent-hq/intentd-releases/releases/tags/sitter-v* ]]; then
      file="$GH_STUB_DIR/mirror/${bare##*/}"
      [[ -f "$file" ]] || { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
    elif [[ "$bare" == intent-hq/intentd/actions/workflows/release-sitter.yml/runs ]]; then
      [[ "$path" == *"?event=push&per_page=100" ]] || { echo "stub: unexpected Release sitter runs query $path" >&2; exit 1; }
      file="$GH_STUB_DIR/sitter-runs.json"
    elif [[ "$bare" == intent-hq/intentd/contents/crates/intentd-sitter/Cargo.toml ]]; then
      [[ "$path" == *"?ref=$(<"$GH_STUB_DIR/intentd-head")" && "$*" == *"-H Accept: application/vnd.github.raw+json"* ]] || { echo "stub: unexpected sitter Cargo.toml call $*" >&2; exit 1; }
      file="$GH_STUB_DIR/sitter-cargo.toml"
    elif [[ "$bare" == intent-hq/intentd/pulls ]]; then
      [[ "$path" == *"state=open&per_page=100" && "$*" == *" --paginate"* ]] || { echo "stub: unexpected pulls call $*" >&2; exit 1; }
      file="$GH_STUB_DIR/intentd-prs"
      [[ "$*" == *" --jq "* ]] || file="$GH_STUB_DIR/intentd-fix-prs.json"
    elif [[ "$bare" == intent-hq/intentd/contents/crates/intentd/Cargo.toml ]]; then
      [[ "$path" == *"?ref=$(<"$GH_STUB_DIR/intentd-head")" && "$*" == *"-H Accept: application/vnd.github.raw+json"* ]] || { echo "stub: unexpected Cargo.toml call $*" >&2; exit 1; }
      file="$GH_STUB_DIR/intentd-cargo.toml"
    elif [[ "$bare" == intent-hq/intentd/actions/workflows/v-release.yml/runs ]]; then
      [[ "$path" == *"?event=push&per_page=30" ]] || { echo "stub: unexpected Release runs query $path" >&2; exit 1; }
      file="$GH_STUB_DIR/intentd-release-runs.json"
    elif [[ "$bare" == intent-hq/intentd/actions/workflows/release-plz.yml/runs && "$path" == *"?branch=main&event=push&per_page=30" ]]; then
      file="$GH_STUB_DIR/intentd-history.json"
    elif [[ "$bare" == intent-hq/intentd/actions/workflows/release-plz.yml/runs ]]; then
      [[ "$path" == *"branch=main&event=push&head_sha=$(<"$GH_STUB_DIR/intentd-head")&"* ]] || { echo "stub: unexpected Release-plz runs query $path" >&2; exit 1; }
      file="$GH_STUB_DIR/intentd-runs.json"
    elif [[ "$bare" == intent-hq/intentd/actions/jobs/*/logs ]]; then
      if [[ -f "$GH_STUB_DIR/old-gh" && "$*" == *--allow-escape-sequences* ]]; then
        echo 'unknown flag: --allow-escape-sequences' >&2
        exit 1
      fi
      job_id=${bare%/logs}; job_id=${job_id##*/}
      file="$GH_STUB_DIR/logs/$job_id"
    elif [[ "$bare" == */actions/runs/*/jobs ]]; then
      [[ "$*" == *" --paginate"* ]] || { echo "stub: jobs fetched without --paginate" >&2; exit 1; }
      run_id=${bare%/jobs}; run_id=${run_id##*/}
      file="$GH_STUB_DIR/jobs/$run_id.json"
    else
      repo=${path%%/compare/*}; range=${path##*/compare/}
      file="$GH_STUB_DIR/compare/${repo/\//__}/$range"
    fi
    [[ -f "$file" ]] || { echo "stub: 404 $2" >&2; exit 1; }
    [[ "$(<"$file")" != "@404" ]] || { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
    cat "$file" ;;
  "run list")
    [[ "$*" == "run list --repo intent-hq/cloudlands-fe --workflow Release Alpha --limit 5 --json databaseId,status,url,displayTitle,createdAt" ]] || { echo "stub: unexpected run list args: $*" >&2; exit 1; }
    cat "$GH_STUB_DIR/runs.json" ;;
  "release download")
    [[ "$*" == *"--repo intent-hq/cloudlands-releases"*"--pattern release-manifest.json"*"--output -"* ]] || exit 1
    [[ -f "$GH_STUB_DIR/manifest/$3.json" ]] || { echo "stub: no manifest $3" >&2; exit 1; }
    cat "$GH_STUB_DIR/manifest/$3.json" ;;
  *) echo "stub: unexpected gh $*" >&2; exit 1 ;;
esac
SH
chmod +x "$bin_dir/gh"

sha=66e5cb92c4858dd3119b1d12d369493bec69dfb2
intentd_head=ff77764f0a1b2c3d4e5f60718293a4b5c6d7e8f9
baseline_sha=fb29506f6c16005708a9a81c61b0b38879deddae
fe_compare="$stub_dir/compare/intent-hq__cloudlands-fe"
intentd_compare="$stub_dir/compare/intent-hq__intentd"
manifest_dir="$stub_dir/manifest"

# The version released at intentd main HEAD; its tag commit is the baseline
# the no-op proof names unless a second argument overrides it.
set_intentd_version() {
  printf '[package]\nname = "intentd"\nversion = "%s"\n\n[dependencies]\nintent-core = { version = "0.0.1" }\n' "$1" >"$stub_dir/intentd-cargo.toml"
  mkdir -p "$stub_dir/intentd-tags"
  echo "${2:-$baseline_sha}" >"$stub_dir/intentd-tags/v$1"
}

reset_stub() {
  rm -rf "$stub_dir"
  mkdir -p "$fe_compare" "$intentd_compare" "$manifest_dir"
  printf '%s\n' v2.3.0 v2.2.0 v2.1.0 >"$stub_dir/releases"
  for tag in v2.3.0 v2.2.0 v2.1.0; do
    printf '{"version":"%s","intentdVersion":"0.9.%s"}\n' "${tag#v}" "${tag##*.}" >"$manifest_dir/$tag.json"
  done
  echo '[]' >"$stub_dir/runs.json"
  # Neutral release-plz state: no open Release PR and no run for HEAD yet.
  echo "$intentd_head" >"$stub_dir/intentd-head"
  : >"$stub_dir/intentd-prs"
  echo '[]' >"$stub_dir/intentd-fix-prs.json"
  echo '{"total_count":0,"workflow_runs":[]}' >"$stub_dir/intentd-runs.json"
  echo '{"total_count":0,"workflow_runs":[]}' >"$stub_dir/intentd-release-runs.json"
  set_intentd_version 0.9.0
  : >"$temp_dir/gh.log"
}

run_script() {
  set +e
  PATH="$bin_dir" GH_STUB_DIR="$stub_dir" GH_TEST_LOG="$temp_dir/gh.log" \
    "$script_bash" "$script" "$@" >"$temp_dir/stdout" 2>"$temp_dir/stderr"
  status=$?
  set -e
  stdout=$(<"$temp_dir/stdout")
  stderr=$(<"$temp_dir/stderr")
}

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 0 ]] || fail "newest-tag hit exited $status: $stderr"
[[ "$stdout" == "v2.3.0 intentdVersion=0.9.0" ]] || fail "newest-tag hit printed '$stdout'"
grep -q -- '^release list --repo intent-hq/cloudlands-releases --limit 20 ' "$temp_dir/gh.log" || fail "default limit 10 was not over-fetched as 20"
! grep -q '^run list' "$temp_dir/gh.log" || fail "carried sha probed the Release Alpha run"

# Run from scripts/ by bare name: the shared lib must still load (PR #8804 review).
reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
cd "$repo_root/scripts"
script=shipped-in.sh run_script cloudlands-fe "$sha"
cd "$OLDPWD"
[[ "$status" -eq 0 ]] || fail "bare-name run from scripts/ exited $status: $stderr"
[[ "$stdout" == "v2.3.0 intentdVersion=0.9.0" ]] || fail "bare-name run from scripts/ printed '$stdout'"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo identical >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
run_script cloudlands-fe "$sha" --limit 3
[[ "$status" -eq 0 ]] || fail "older-tag hit exited $status: $stderr"
[[ "$stdout" == "v2.2.0 intentdVersion=0.9.0" ]] || fail "expected the oldest carrying tag, printed '$stdout'"
grep -q -- '^release list --repo intent-hq/cloudlands-releases --limit 13 ' "$temp_dir/gh.log" || fail "--limit 3 was not over-fetched as 13"

reset_stub
printf '%s\n' stable v2.3.0 alpha v2.2.0 beta v2.1.0 >"$stub_dir/releases"
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo identical >"$fe_compare/$sha...v2.1.0"
run_script cloudlands-fe "$sha" --limit 2
[[ "$status" -eq 0 ]] || fail "channel-interleaved hit exited $status: $stderr"
[[ "$stdout" == "v2.3.0 intentdVersion=0.9.0" ]] || fail "channel-interleaved scan printed '$stdout' (v2.1.0 is outside --limit 2)"
! grep -q 'v2.1.0' "$temp_dir/gh.log" || fail "channel-interleaved scan inspected v2.1.0 beyond --limit 2"
! grep -qE 'compare/.*\.\.\.(stable|alpha|beta)$' "$temp_dir/gh.log" || fail "channel releases were compared"

reset_stub
echo behind >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "no-hit exited $status (expected 3): $stderr"
[[ -z "$stdout" ]] || fail "no-hit printed '$stdout'"
! grep -q '^release download' "$temp_dir/gh.log" || fail "no-hit downloaded a manifest"
# Carriage is monotonic across tags: once the newest tag misses the pair no
# older tag can carry it, so the scan stops there.
! grep -qE "^api repos/intent-hq/cloudlands-fe/compare/$sha\.\.\.v2\.[21]\.0 " "$temp_dir/gh.log" || fail "no-hit compared against older tags after the newest tag missed"

reset_stub
echo diverged >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo diverged >"$fe_compare/$sha...v2.1.0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "behind/diverged counted as a hit (exit $status, stdout '$stdout')"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "compare API failure exited $status (expected 1)"
[[ -z "$stdout" ]] || fail "compare API failure printed '$stdout'"
[[ "$stderr" == *"stub: 404 repos/intent-hq/cloudlands-fe/compare/$sha...v2.2.0"* ]] || fail "compare API failure hid gh stderr: $stderr"

# A failure that does not look transient is followed by exactly one REST
# probe on the releases repo before it counts as a hard failure.
probe_call='api repos/intent-hq/cloudlands-releases'
probe_count() {
  grep -c "^$probe_call\$" "$temp_dir/gh.log" || true
}

reset_stub
GH_STUB_FAIL=1 run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "gh failure exited $status (expected 1, not 3)"
[[ "$stderr" == *"stub: gh unavailable"* ]] || fail "gh failure hid gh stderr: $stderr"
[[ "$(probe_count)" -eq 1 ]] || fail "generic gh failure ran the rate-limit probe $(probe_count) times (expected 1)"

# Transient GitHub failures exit 4 and surface gh's text so a polling hook can
# retry instead of evicting itself (intent-hq/intent rate-limit incident). Any
# connection-level error is transient: an unmatched "no route to host" from a
# brief outage evicted the canonical "Wait for shipped alpha" hook.
for mode in ratelimit ratelimit-rest 5xx noroute noroute-bare hostdown-bare dial network; do
  reset_stub
  GH_STUB_FAIL=$mode run_script cloudlands-fe "$sha"
  [[ "$status" -eq 4 ]] || fail "$mode on release list exited $status (expected 4): $stderr"
  [[ -z "$stdout" ]] || fail "$mode on release list printed '$stdout'"
  [[ "$stderr" == "shipped-in: gh release list on intent-hq/cloudlands-releases failed: "* ]] || fail "$mode on release list message: $stderr"
  [[ "$(probe_count)" -eq 0 ]] || fail "$mode on release list ran the rate-limit probe despite the transient fast path"
done
[[ "$stderr" == *"error connecting to api.github.com check your internet connection"* ]] || fail "multi-line gh stderr was not surfaced on one line: $stderr"

# Under REST throttling gh masks the 403 as `release not found` (2026-09-22,
# workspace frosty-beaver: the "Wait for shipped alpha" hook was evicted with
# exit 1); a rate-limited follow-up probe reclassifies it as transient.
reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
: >"$stub_dir/probe.fail"
GH_STUB_FAIL=notfound GH_STUB_FAIL_ON="release download" run_script cloudlands-fe "$sha"
[[ "$status" -eq 4 ]] || fail "masked rate limit on release download exited $status (expected 4): $stderr"
[[ -z "$stdout" ]] || fail "masked rate limit on release download printed '$stdout'"
[[ "$stderr" == "shipped-in: gh release download release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases failed: release not found (GitHub REST API is rate limited: gh: API rate limit exceeded for user ID 526899."*"(HTTP 403))" ]] || fail "masked rate limit message: $stderr"
[[ "$(probe_count)" -eq 1 ]] || fail "masked rate limit ran the probe $(probe_count) times (expected 1)"

# A probe failing transiently for another reason (5xx, network) also exits 4,
# but is reported as unavailable rather than rate limited (PR #5681 review).
for mode in 5xx noroute dial network; do
  reset_stub
  echo ahead >"$fe_compare/$sha...v2.3.0"
  echo behind >"$fe_compare/$sha...v2.2.0"
  echo behind >"$fe_compare/$sha...v2.1.0"
  echo "$mode" >"$stub_dir/probe.fail"
  GH_STUB_FAIL=notfound GH_STUB_FAIL_ON="release download" run_script cloudlands-fe "$sha"
  [[ "$status" -eq 4 ]] || fail "release not found with $mode probe exited $status (expected 4): $stderr"
  [[ -z "$stdout" ]] || fail "release not found with $mode probe printed '$stdout'"
  [[ "$stderr" == "shipped-in: gh release download release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases failed: release not found (GitHub REST API is unavailable: "*")" ]] || fail "release not found with $mode probe message: $stderr"
  ! grep -qi 'rate limit' <<<"$stderr" || fail "$mode probe was reported as rate limited: $stderr"
  [[ "$(probe_count)" -eq 1 ]] || fail "release not found with $mode probe ran the probe $(probe_count) times (expected 1)"
done
[[ "$stderr" == *"(GitHub REST API is unavailable: error connecting to api.github.com check your internet connection or https://githubstatus.com)" ]] || fail "multi-line probe stderr was not surfaced on one line: $stderr"

# The same gh text with a healthy probe is a genuinely missing release.
reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
GH_STUB_FAIL=notfound GH_STUB_FAIL_ON="release download" run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "genuinely missing release exited $status (expected 1): $stderr"
[[ -z "$stdout" ]] || fail "genuinely missing release printed '$stdout'"
[[ "$stderr" == "shipped-in: gh release download release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases failed: release not found" ]] || fail "genuinely missing release message: $stderr"
! grep -qi 'rate limit' <<<"$stderr" || fail "genuinely missing release was reported as rate limited: $stderr"
[[ "$(probe_count)" -eq 1 ]] || fail "genuinely missing release ran the probe $(probe_count) times (expected 1)"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
GH_STUB_FAIL=ratelimit GH_STUB_FAIL_ON=api run_script cloudlands-fe "$sha"
[[ "$status" -eq 4 ]] || fail "rate-limited compare exited $status (expected 4): $stderr"
[[ "$stderr" == *"compare $sha...v2.3.0 on intent-hq/cloudlands-fe failed: gh: API rate limit exceeded for user ID 526899."* ]] || fail "rate-limited compare message: $stderr"
[[ "$stderr" == *"(HTTP 403)"* ]] || fail "rate-limited compare dropped the gh status: $stderr"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
GH_STUB_FAIL=ratelimit-rest GH_STUB_FAIL_ON="release download" run_script cloudlands-fe "$sha"
[[ "$status" -eq 4 ]] || fail "rate-limited fe manifest download exited $status (expected 4): $stderr"
[[ -z "$stdout" ]] || fail "rate-limited fe manifest download printed '$stdout'"
[[ "$stderr" == *"release download release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases failed: HTTP 403: API rate limit exceeded"* ]] || fail "rate-limited fe manifest message: $stderr"
[[ "$stderr" != *"could not read intentdVersion"* ]] || fail "rate-limited download was reported as a manifest parse failure: $stderr"

reset_stub
GH_STUB_FAIL=ratelimit GH_STUB_FAIL_ON="release download" run_script intentd "$sha"
[[ "$status" -eq 4 ]] || fail "rate-limited intentd manifest download exited $status (expected 4): $stderr"
[[ "$stderr" == *"release download release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases failed: gh: API rate limit exceeded"* ]] || fail "rate-limited intentd manifest message: $stderr"
! grep -q '^api repos/[^ ]*/compare/' "$temp_dir/gh.log" || fail "rate-limited intentd manifest download went on to compare"

reset_stub
GH_STUB_FAIL=forbidden run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "plain HTTP 403 exited $status (expected 1, not transient)"
[[ "$stderr" == *"Resource not accessible by personal access token (HTTP 403)"* ]] || fail "plain HTTP 403 hid gh stderr: $stderr"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
: >"$stub_dir/releases.fail"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "release list that printed tags then failed exited $status (expected 1)"
[[ -z "$stdout" ]] || fail "release list that printed tags then failed printed '$stdout'"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
rm "$manifest_dir/v2.3.0.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "fe hit with missing manifest exited $status (expected 1)"
[[ -z "$stdout" ]] || fail "fe hit with missing manifest printed '$stdout'"

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
printf '{"version":"2.3.0"}\n' >"$manifest_dir/v2.3.0.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 1 ]] || fail "fe hit with malformed manifest exited $status (expected 1)"
[[ -z "$stdout" ]] || fail "fe hit with malformed manifest printed '$stdout'"
[[ "$stderr" == "shipped-in: could not read intentdVersion from release-manifest.json for v2.3.0 on intent-hq/cloudlands-releases" ]] || fail "malformed manifest message: $stderr"

reset_stub
printf '{"version":"2.3.0","intentdVersion":"0.9.5"}\n' >"$manifest_dir/v2.3.0.json"
printf '{"version":"2.2.0","intentdVersion":"0.9.5"}\n' >"$manifest_dir/v2.2.0.json"
printf '{"version":"2.1.0","intentdVersion":"0.9.4"}\n' >"$manifest_dir/v2.1.0.json"
echo ahead >"$intentd_compare/$sha...v0.9.5"
echo behind >"$intentd_compare/$sha...v0.9.4"
run_script intentd "$sha"
[[ "$status" -eq 0 ]] || fail "intentd hit exited $status: $stderr"
[[ "$stdout" == "v2.2.0 intentdVersion=0.9.5" ]] || fail "intentd hit printed '$stdout'"
[[ "$(grep -c "^api repos/intent-hq/intentd/compare/$sha...v0.9.5 " "$temp_dir/gh.log")" -eq 1 ]] || fail "intentd compare was not deduplicated per pinned version"
! grep -q '^api repos/intent-hq/cloudlands-fe/' "$temp_dir/gh.log" || fail "intentd lookup compared against cloudlands-fe"

reset_stub
echo ahead >"$intentd_compare/$sha...v0.9.0"
rm "$manifest_dir/v2.2.0.json"
run_script intentd "$sha"
[[ "$status" -eq 1 ]] || fail "missing manifest exited $status (expected 1)"
[[ "$stderr" == *"release download release-manifest.json for v2.2.0 on intent-hq/cloudlands-releases failed: stub: no manifest v2.2.0" ]] || fail "missing manifest hid gh stderr: $stderr"

# Several <component> <sha> pairs: the answer is the oldest tag carrying every
# pair, so a cross-component workspace can wait on one invocation.
sha2=d1ec26651cc3f101b740d3f970d7fd54bf4b0268
set_manifests() {
  printf '{"version":"2.3.0","intentdVersion":"%s"}\n' "$1" >"$manifest_dir/v2.3.0.json"
  printf '{"version":"2.2.0","intentdVersion":"%s"}\n' "$2" >"$manifest_dir/v2.2.0.json"
  printf '{"version":"2.1.0","intentdVersion":"%s"}\n' "$3" >"$manifest_dir/v2.1.0.json"
}

reset_stub
set_manifests 0.9.5 0.9.4 0.9.4
echo ahead >"$fe_compare/$sha...v2.3.0"
echo identical >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
echo ahead >"$intentd_compare/$sha2...v0.9.5"
echo behind >"$intentd_compare/$sha2...v0.9.4"
run_script cloudlands-fe "$sha" intentd "$sha2"
[[ "$status" -eq 0 ]] || fail "fe+intentd pair exited $status: $stderr"
[[ "$stdout" == "v2.3.0 intentdVersion=0.9.5" ]] || fail "fe+intentd pair printed '$stdout' (v2.2.0 carries fe but not intentd)"
grep -q "^api repos/intent-hq/cloudlands-fe/compare/$sha...v2.3.0 " "$temp_dir/gh.log" || fail "fe pair was not compared"
grep -q "^api repos/intent-hq/intentd/compare/$sha2...v0.9.5 " "$temp_dir/gh.log" || fail "intentd pair was not compared"

reset_stub
set_manifests 0.9.5 0.9.4 0.9.4
echo ahead >"$fe_compare/$sha...v2.3.0"
echo ahead >"$fe_compare/$sha...v2.2.0"
echo ahead >"$fe_compare/$sha...v2.1.0"
echo behind >"$intentd_compare/$sha2...v0.9.5"
echo behind >"$intentd_compare/$sha2...v0.9.4"
run_script cloudlands-fe "$sha" intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "uncarried intentd pair exited $status (expected 3): $stderr"
[[ -z "$stdout" ]] || fail "uncarried intentd pair printed '$stdout'"
[[ "$stderr" == "shipped-in: intentd $sha2 is not carried by the newest 3 release(s) on intent-hq/cloudlands-releases (newest v2.3.0)" ]] || fail "uncarried intentd pair message: $stderr"
[[ "$(grep -c '^release download ' "$temp_dir/gh.log")" -eq 1 ]] || fail "uncarried intentd pair downloaded manifests beyond the newest tag"
! grep -q '^release download v2\.[21]\.0 ' "$temp_dir/gh.log" || fail "uncarried intentd pair downloaded an older tag's manifest"
! grep -q "^api repos/intent-hq/intentd/compare/$sha2...v0.9.4 " "$temp_dir/gh.log" || fail "uncarried intentd pair compared against an older pinned intentd version"
! grep -qE "^api repos/intent-hq/cloudlands-fe/compare/$sha\.\.\.v2\.[21]\.0 " "$temp_dir/gh.log" || fail "uncarried intentd pair compared fe against older tags"

reset_stub
echo behind >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo behind >"$fe_compare/$sha...v2.1.0"
echo diverged >"$intentd_compare/$sha2...v0.9.0"
run_script cloudlands-fe "$sha" intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "two uncarried pairs exited $status (expected 3): $stderr"
[[ "$stderr" == "shipped-in: cloudlands-fe $sha, intentd $sha2 are not carried by the newest 3 release(s) on intent-hq/cloudlands-releases (newest v2.3.0)" ]] || fail "two uncarried pairs message: $stderr"

# Two intentd SHAs against the same pinned version must not share a cached
# compare status.
reset_stub
set_manifests 0.9.5 0.9.5 0.9.4
echo ahead >"$intentd_compare/$sha...v0.9.5"
echo ahead >"$intentd_compare/$sha...v0.9.4"
echo ahead >"$intentd_compare/$sha2...v0.9.5"
echo behind >"$intentd_compare/$sha2...v0.9.4"
run_script intentd "$sha" intentd "$sha2"
[[ "$status" -eq 0 ]] || fail "two intentd pairs exited $status: $stderr"
[[ "$stdout" == "v2.2.0 intentdVersion=0.9.5" ]] || fail "two intentd pairs printed '$stdout' (v2.1.0 carries $sha but not $sha2)"
for range in "$sha...v0.9.5" "$sha...v0.9.4" "$sha2...v0.9.5" "$sha2...v0.9.4"; do
  [[ "$(grep -c "^api repos/intent-hq/intentd/compare/$range " "$temp_dir/gh.log")" -eq 1 ]] || fail "intentd compare $range was not run exactly once"
done
for tag in v2.3.0 v2.1.0; do
  [[ "$(grep -c "^release download $tag " "$temp_dir/gh.log")" -eq 1 ]] || fail "manifest for $tag was downloaded once per intentd pair instead of once per tag"
done

reset_stub
echo ahead >"$fe_compare/$sha...v2.3.0"
GH_STUB_FAIL=ratelimit GH_STUB_FAIL_ON="api repos/intent-hq/intentd/compare/$sha2...v0.9.0" run_script cloudlands-fe "$sha" intentd "$sha2"
[[ "$status" -eq 4 ]] || fail "rate-limited second pair exited $status (expected 4): $stderr"
[[ -z "$stdout" ]] || fail "rate-limited second pair printed '$stdout'"
[[ "$stderr" == *"compare $sha2...v0.9.0 on intent-hq/intentd failed: gh: API rate limit exceeded"* ]] || fail "rate-limited second pair message: $stderr"
grep -q "^api repos/intent-hq/cloudlands-fe/compare/$sha...v2.3.0 " "$temp_dir/gh.log" || fail "first pair was not checked before the second pair failed"

reset_stub
set_manifests 0.9.5 0.9.4 0.9.3
echo ahead >"$fe_compare/$sha...v2.3.0"
echo behind >"$fe_compare/$sha...v2.2.0"
echo identical >"$fe_compare/$sha...v2.1.0"
echo ahead >"$intentd_compare/$sha2...v0.9.5"
echo behind >"$intentd_compare/$sha2...v0.9.4"
echo ahead >"$intentd_compare/$sha2...v0.9.3"
run_script cloudlands-fe "$sha" intentd "$sha2" --limit 2
[[ "$status" -eq 0 ]] || fail "multi-pair --limit 2 exited $status: $stderr"
[[ "$stdout" == "v2.3.0 intentdVersion=0.9.5" ]] || fail "multi-pair --limit 2 printed '$stdout' (v2.1.0 is outside the limit)"
grep -q -- '^release list --repo intent-hq/cloudlands-releases --limit 12 ' "$temp_dir/gh.log" || fail "multi-pair --limit 2 was not over-fetched as 12"
! grep -q 'v2.1.0' "$temp_dir/gh.log" || fail "multi-pair --limit 2 inspected v2.1.0"
run_script cloudlands-fe "$sha" --limit=2 intentd "$sha2"
[[ "$status" -eq 0 && "$stdout" == "v2.3.0 intentdVersion=0.9.5" ]] || fail "--limit between pairs exited $status with '$stdout': $stderr"

# Release-plz verdict: when an intentd pair is uncarried, on intentd main and
# newer than the version released there, the newest completed Release-plz
# push run for intentd main HEAD decides between "a release is coming"
# (exit 3), "a Release-plz job failed, re-run it" (exit 5) and "release-plz
# confirmed no release is needed" (exit 6). intentd#2726 (87762398b) waited
# ~6 h behind a failed Release-plz PR job (run 40430078531, a crates.io
# network error) while every poll answered "not yet".
rp_run_id=40430078531
rp_run_url="https://github.com/intent-hq/intentd/actions/runs/$rp_run_id"
rp_old_run_id=40428021927
noop_job() {
  printf 'Release-plz no release needed: %s@%s\n' "$1" "$baseline_sha"
}
unrendered_noop_job='Release-plz no release needed: ${{ needs.release-plz-pr.outputs.baseline_tag }}@${{ needs.release-plz-pr.outputs.baseline_sha }}'
intentd_not_carried_line="shipped-in: $sha2 is not carried by the newest 3 release(s) on intent-hq/cloudlands-releases (newest v2.3.0)"
noop_line() {
  printf 'shipped-in: %s: no intentd release needed -- release-plz found no package changes on main %s since %s (%s); it ships with the next intentd release that changes a package\n' \
    "$1" "$intentd_head" "$2" "$rp_run_url"
}
failed_line() {
  printf 'shipped-in: the intentd %s job concluded %s on main %s (%s); %s wait on the next intentd release (after %s), which cannot start until someone re-runs it\n' \
    "$1" "$2" "$intentd_head" "$rp_run_url" "$sha2" "${3:-v0.9.0}"
}

# Run N was created at hour N of 2026-11-28.
run_created() {
  printf '2026-11-28T%02d:00:00Z\n' "$1"
}

# Each spec is "<run id>|<run number>|<head sha>[|<status>[|<conclusion>]]"
# (default completed, success).
set_release_plz_runs() {
  local spec id number head run_status conclusion runs=""
  for spec in "$@"; do
    IFS='|' read -r id number head run_status conclusion <<<"$spec"
    run_status=${run_status:-completed}
    if [[ "$run_status" != completed ]]; then
      conclusion=null
    else
      conclusion="\"${conclusion:-success}\""
    fi
    runs+="${runs:+,}{\"id\":$id,\"run_number\":$number,\"head_sha\":\"$head\",\"status\":\"$run_status\",\"conclusion\":$conclusion,\"created_at\":\"$(run_created "$number")\",\"html_url\":\"https://github.com/intent-hq/intentd/actions/runs/$id\"}"
  done
  printf '{"total_count":%d,"workflow_runs":[%s]}\n' "$#" "$runs" >"$stub_dir/intentd-runs.json"
}

# Each spec is "<job name>|<status>|<conclusion or empty>".
set_release_plz_jobs() {
  local run=$1 spec name job_status conclusion jobs=""
  shift
  for spec in "$@"; do
    name=${spec%|*|*}
    spec=${spec#"$name|"}
    IFS='|' read -r job_status conclusion <<<"$spec"
    jobs+="${jobs:+,}$(python3 -c 'import json, sys; print(json.dumps({"name": sys.argv[1], "status": sys.argv[2], "conclusion": sys.argv[3] or None}))' "$name" "$job_status" "$conclusion")"
  done
  mkdir -p "$stub_dir/jobs"
  printf '{"total_count":%d,"jobs":[%s]}\n' "$#" "$jobs" >"$stub_dir/jobs/$run.json"
}

# $sha2 is on intentd main, newer than the released v0.9.0 the fe pins.
set_pending_intentd() {
  echo behind >"$intentd_compare/$sha2...v0.9.0"
  echo ahead >"$intentd_compare/$sha2...$intentd_head"
  set_release_plz_runs "$rp_run_id|7|$intentd_head|completed|${1:-success}"
}

# The incident shape once release-plz ran clean: a test-only intentd commit on
# main after the released tag, and release-plz confirming no release.
set_noop_intentd() {
  set_pending_intentd
  set_release_plz_jobs "$rp_run_id" "runner-route / probe|completed|success" "Release-plz release|completed|success" \
    "Release-plz PR|completed|success" "$(noop_job "${1:-v0.9.0}")|completed|success"
}

# The incident itself: the Release-plz PR job failed at HEAD.
set_failed_intentd() {
  set_pending_intentd failure
  set_release_plz_jobs "$rp_run_id" "runner-route / probe|completed|success" "Release-plz release|completed|success" \
    "Release-plz PR|completed|${1:-failure}" "$unrendered_noop_job|completed|skipped"
}

reset_stub
set_noop_intentd
run_script intentd "$sha2"
[[ "$status" -eq 6 ]] || fail "confirmed no-op intentd commit exited $status (expected 6): $stderr"
[[ -z "$stdout" ]] || fail "confirmed no-op intentd commit printed '$stdout'"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(noop_line "$sha2" v0.9.0)" ]] || fail "confirmed no-op message: $stderr"
grep -q "^api repos/intent-hq/intentd/actions/runs/$rp_run_id/jobs?per_page=100 --paginate\$" "$temp_dir/gh.log" || fail "Release-plz jobs were not fetched for the HEAD run"
grep -q '^api repos/intent-hq/intentd/pulls?state=open&per_page=100 ' "$temp_dir/gh.log" || fail "confirmed no-op skipped the Release PR lookup"
[[ "$(grep -c '^api repos/intent-hq/intentd/git/ref/heads/main ' "$temp_dir/gh.log")" -eq 2 ]] || fail "confirmed no-op did not re-read main HEAD before exiting"
! grep -q '^run list' "$temp_dir/gh.log" || fail "confirmed no-op still probed the Release Alpha run"

# Both intentd pairs confirmed: one exit 6 naming both.
reset_stub
set_noop_intentd
echo behind >"$intentd_compare/$sha...v0.9.0"
echo identical >"$intentd_compare/$sha...$intentd_head"
run_script intentd "$sha2" intentd "$sha"
[[ "$status" -eq 6 ]] || fail "two confirmed no-op intentd pairs exited $status (expected 6): $stderr"
[[ "$stderr" == *$'\n'"$(noop_line "$sha2, $sha" v0.9.0)" ]] || fail "two no-op pairs message: $stderr"

# Released in v0.9.1 on intentd main but the fe still pins v0.9.0: the wait
# is on the fe pin, whatever release-plz says about HEAD.
for verdict in noop failed; do
  reset_stub
  if [[ "$verdict" == noop ]]; then set_noop_intentd v0.9.1; else set_failed_intentd; fi
  set_intentd_version 0.9.1
  echo ahead >"$intentd_compare/$sha2...v0.9.1"
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "$verdict verdict for a released commit exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "$verdict verdict for a released commit changed stderr: $stderr"
done

# A commit that is not on intentd main is never blamed on, or excused by, HEAD.
for verdict in noop failed; do
  reset_stub
  if [[ "$verdict" == noop ]]; then set_noop_intentd; else set_failed_intentd; fi
  echo diverged >"$intentd_compare/$sha2...$intentd_head"
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "$verdict verdict for a commit off intentd main exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "$verdict verdict for a commit off intentd main changed stderr: $stderr"
done

# Main moved during the probe: the verdict is stale, the next poll redoes it.
for verdict in noop failed; do
  reset_stub
  if [[ "$verdict" == noop ]]; then set_noop_intentd; else set_failed_intentd; fi
  echo "$sha" >"$stub_dir/intentd-head.next"
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "$verdict verdict with main moved exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "$verdict verdict with main moved changed stderr: $stderr"
done

# A no-op proof that does not name the version released at HEAD, or its tag
# commit, is stale; so is one from a run that did not succeed.
reset_stub
set_noop_intentd v0.8.9
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no-op proof for another version exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "no-op proof for another version changed stderr: $stderr"
reset_stub
set_noop_intentd
set_intentd_version 0.9.0 0123456789abcdef0123456789abcdef01234567
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no-op proof for another tag commit exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "no-op proof for another tag commit changed stderr: $stderr"
reset_stub
set_noop_intentd
set_release_plz_runs "$rp_run_id|7|$intentd_head|completed|cancelled"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no-op proof from a cancelled run exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "no-op proof from a cancelled run changed stderr: $stderr"

# One commit needs no release, the other is in the released v0.9.1 the fe pin
# has not reached yet: still waiting on the pin.
reset_stub
set_noop_intentd v0.9.1
set_intentd_version 0.9.1
echo behind >"$intentd_compare/$sha2...v0.9.1"
echo behind >"$intentd_compare/$sha...v0.9.0"
echo ahead >"$intentd_compare/$sha...$intentd_head"
echo ahead >"$intentd_compare/$sha...v0.9.1"
run_script intentd "$sha2" intentd "$sha"
[[ "$status" -eq 3 ]] || fail "mixed no-op/released intentd pairs exited $status (expected 3): $stderr"
[[ "$stderr" == "shipped-in: intentd $sha2, intentd $sha are not carried by the newest 3 release(s) on intent-hq/cloudlands-releases (newest v2.3.0)" ]] || fail "mixed no-op/released intentd pairs changed stderr: $stderr"

# An fe pair still pending keeps exit 3 and the note, so the hook keeps
# tracking the fe change.
reset_stub
set_noop_intentd
echo behind >"$fe_compare/$sha...v2.3.0"
run_script cloudlands-fe "$sha" intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no-op intentd with a pending fe pair exited $status (expected 3): $stderr"
[[ "$stderr" == *$'\n'"$(noop_line "$sha2" v0.9.0)"$'\n'"shipped-in: still waiting on the cloudlands-fe pair(s)" ]] || fail "pending fe pair message: $stderr"
grep -q '^run list' "$temp_dir/gh.log" || fail "pending fe pair skipped the Release Alpha stall probe"

# A failed or timed-out Release-plz PR job means no Release PR until a human
# re-runs it: exit 5 naming the run, like a stalled Release Alpha run.
for conclusion in failure timed_out; do
  reset_stub
  set_failed_intentd "$conclusion"
  run_script intentd "$sha2"
  [[ "$status" -eq 5 ]] || fail "Release-plz PR job $conclusion exited $status (expected 5): $stderr"
  [[ -z "$stdout" ]] || fail "Release-plz PR job $conclusion printed '$stdout'"
  [[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(failed_line "Release-plz PR" "$conclusion")" ]] || fail "Release-plz PR job $conclusion message: $stderr"
done

# The pr job's concurrency group cancels a pending job a newer push
# supersedes, so `cancelled` alone is an ordinary wait.
reset_stub
set_pending_intentd cancelled
set_release_plz_jobs "$rp_run_id" "Release-plz release|completed|success" \
  "Release-plz PR|completed|cancelled" "$unrendered_noop_job|completed|skipped"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "cancelled Release-plz PR job exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "cancelled Release-plz PR job changed stderr: $stderr"

# Any other failed job (the tag push, the runner route) skips the rest: exit 5.
for failed_job in "Release-plz release" "runner-route / probe"; do
  reset_stub
  set_pending_intentd failure
  set_release_plz_jobs "$rp_run_id" "$failed_job|completed|failure" \
    "Release-plz PR|completed|skipped" "$unrendered_noop_job|completed|skipped"
  run_script intentd "$sha2"
  [[ "$status" -eq 5 ]] || fail "failed $failed_job job exited $status (expected 5): $stderr"
  [[ "$stderr" == *$'\n'"$(failed_line "$failed_job" failure)" ]] || fail "failed $failed_job job message: $stderr"
done

# A run that failed before any job (e.g. an invalid workflow file).
reset_stub
set_pending_intentd startup_failure
set_release_plz_jobs "$rp_run_id"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "startup_failure run exited $status (expected 5): $stderr"
[[ "$stderr" == *$'\n'"$(failed_line "Release-plz run" startup_failure)" ]] || fail "startup_failure run message: $stderr"

# A failure that repeats on several main commits cannot pass on a re-run:
# 2026-11-28, Release-plz PR runs 46115097298 .. 46144980847 all failed in
# cargo package (a broken manifest, then an unpackageable v0.11.321 tag) while
# every poll asked for a re-run, and two workspaces opened duplicate fixes.
rp_job_id=60000000007
rp_b_run_id=46120782596
rp_c_run_id=46120483238
sha_b=b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0
sha_c=c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0
sha_d=d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0
tarball_error='failed to verify package tarball for intentd v0.9.1'
tarball_cause='dependency `intentd-test-support` does not specify a version'
# The real shape (Release-plz PR job 140980111371): release-plz's error chain
# quotes cargo's coloured output with escaped newlines, then the runner's
# exit-code line; every line carries a runner timestamp.
set_job_log() {
  local ts='2026-11-28T10:00:01.0000000Z'
  mkdir -p "$stub_dir/logs"
  {
    printf '%s \033[1m\033[92m   Compiling\033[0m intentd v0.9.1\n' "$ts"
    printf '%s Error: failed to update packages\n%s \n%s Caused by:\n%s     0: run cargo package\n' "$ts" "$ts" "$ts" "$ts"
    printf '%s     1: cargo package failed: "%s%s%s"\n' "$ts" \
      '\u{1b}[1m\u{1b}[92m   Packaging\u{1b}[0m intentd v0.9.1\n\u{1b}[1m\u{1b}[91merror\u{1b}[0m: ' "$2" \
      "\\n\\nCaused by:\\n  ${3:-$tarball_cause}\\n"
    printf '%s ##[error]Process completed with exit code 1.\n' "$ts"
  } >"$stub_dir/logs/$1"
}
# A run whose job "${3:-Release-plz PR}" (id $2) failed.
set_failed_jobs() {
  mkdir -p "$stub_dir/jobs"
  printf '{"total_count":2,"jobs":[{"id":1%s,"name":"Release-plz release","status":"completed","conclusion":"success"},{"id":%s,"name":"%s","status":"completed","conclusion":"failure"}]}\n' \
    "$2" "$2" "${3:-Release-plz PR}" >"$stub_dir/jobs/$1.json"
}
# Each spec is "<run id>|<run number>|<head sha>|<conclusion>".
set_release_plz_history() {
  local spec id number head conclusion runs=""
  for spec in "$@"; do
    IFS='|' read -r id number head conclusion <<<"$spec"
    runs+="${runs:+,}{\"id\":$id,\"run_number\":$number,\"head_sha\":\"$head\",\"status\":\"completed\",\"conclusion\":\"$conclusion\",\"created_at\":\"$(run_created "$number")\",\"html_url\":\"https://github.com/intent-hq/intentd/actions/runs/$id\"}"
  done
  printf '{"total_count":%d,"workflow_runs":[%s]}\n' "$#" "$runs" >"$stub_dir/intentd-history.json"
}
# Each spec is "<number>|<head ref>|<created at>|<title>|<body>".
set_open_prs() {
  python3 -c '
import json, sys
prs = []
for spec in sys.argv[1:]:
    number, ref, created, title, body = spec.split("|", 4)
    prs.append({"number": int(number), "title": title, "body": body or None, "created_at": created,
                "head": {"ref": ref}, "html_url": "https://github.com/intent-hq/intentd/pull/" + number})
print(json.dumps(prs))
' "$@" >"$stub_dir/intentd-fix-prs.json"
}
# HEAD's Release-plz PR job failed in cargo package; older runs come from the
# history the case sets.
set_failed_head() {
  set_pending_intentd failure
  set_failed_jobs "$rp_run_id" "$rp_job_id"
  set_job_log "$rp_job_id" "$tarball_error (/tmp/.tmpAbC123/intentd-0.9.1)"
}
repeat_skip="shipped-in: intentd repeated-failure probe skipped: "

# One failed run, the commit before it released fine: a re-run helps.
reset_stub
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|success"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "one-off Release-plz failure exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(failed_line "Release-plz PR" failure)" ]] || fail "one-off Release-plz failure message: $stderr"
grep -q "^api repos/intent-hq/intentd/actions/jobs/$rp_job_id/logs --allow-escape-sequences\$" "$temp_dir/gh.log" || fail "one-off Release-plz failure did not read the job log"
! grep -q 'test(' "$temp_dir/gh.log" || fail "one-off Release-plz failure looked for fix PRs"

# An earlier main commit that failed differently (another error, or the same
# error with another cause), or in another job, is a different failure; so is
# the same error on the same SHA (a second run), and a network error or
# runner cancellation that happened to repeat.
for history in "$rp_b_run_id|6|$sha_b|failure|other-error" "$rp_b_run_id|6|$sha_b|failure|other-cause" \
  "$rp_b_run_id|6|$sha_b|failure|other-job" "$rp_b_run_id|6|$intentd_head|failure|same" \
  "$rp_b_run_id|6|$sha_b|failure|transient" "$rp_b_run_id|6|$sha_b|failure|canceled"; do
  IFS='|' read -r id number head conclusion shape <<<"$history"
  reset_stub
  set_failed_head
  set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$id|$number|$head|$conclusion" "$rp_c_run_id|5|$sha_c|failure"
  case "$shape" in
    other-error) set_failed_jobs "$id" 61; set_job_log 61 "failed to select a version for the requirement \`intent-core = \"^0.0.2\"\`" ;;
    other-cause) set_failed_jobs "$id" 61; set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)" 'checksum mismatch' ;;
    other-job) set_failed_jobs "$id" 61 "Release-plz release"; set_job_log 61 "$tarball_error" ;;
    transient)
      set_failed_jobs "$id" 61
      printf '2026-11-09T07:40:26.0000000Z ##[error]Unexpected HTTP response: 504\n' >"$stub_dir/logs/61"
      cp "$stub_dir/logs/61" "$stub_dir/logs/$rp_job_id" ;;
    canceled)
      set_failed_jobs "$id" 61
      printf '2026-11-28T10:00:00.0000000Z ##[error]The operation was canceled.\n' >"$stub_dir/logs/61"
      cp "$stub_dir/logs/61" "$stub_dir/logs/$rp_job_id" ;;
    same) set_failed_jobs "$id" 61; set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)" ;;
  esac
  set_failed_jobs "$rp_c_run_id" 62
  set_job_log 62 "$tarball_error"
  run_script intentd "$sha2"
  [[ "$status" -eq 5 ]] || fail "$shape history exited $status (expected 5): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(failed_line "Release-plz PR" failure)" ]] || fail "$shape history was not a one-off: $stderr"
  [[ "$shape" == same ]] || ! grep -q "runs/$rp_c_run_id/jobs" "$temp_dir/gh.log" || fail "$shape history walked past the first different failure"
done

# The same error on three main SHAs (a cancelled run between them is
# superseded, not a break): a re-run will not help; the first failing run and
# the open fix PRs are named.
reset_stub
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "46126629077|6|$sha_b|cancelled" \
  "$rp_b_run_id|5|$sha_b|failure" "$rp_c_run_id|4|$sha_c|failure" "46115097298|3|$sha_d|success"
set_failed_jobs "$rp_b_run_id" 61
set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)"
set_failed_jobs "$rp_c_run_id" 62
set_job_log 62 "$tarball_error (/tmp/.tmpQrS456/intentd-0.9.1)"
# A fix naming a failing run, a release-plz fix opened during the streak, an
# older PR that mentions release-plz in passing, and a Release PR.
set_open_prs "3888|fix-baseline|2026-11-28T09:00:00Z|fix(release): package the v0.11.321 baseline|Fixes run $rp_c_run_id." \
  "2352|feat/workspace-dismiss|2026-01-01T00:00:00Z|feat: dismiss for now|Waits on release-plz." \
  "3890|release-plz-2026-11-28|2026-11-28T09:00:00Z|chore: release|Generated with release-plz." \
  "3886|fix-release-plz|2026-11-28T04:30:00Z|fix: unbreak release-plz|"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "repeated Release-plz failure exited $status (expected 5): $stderr"
[[ -z "$stdout" ]] || fail "repeated Release-plz failure printed '$stdout'"
expected_repeat="$intentd_not_carried_line
shipped-in: the intentd Release-plz PR job concluded failure on main $intentd_head ($rp_run_url); $sha2 wait on the next intentd release (after v0.9.0), which cannot start until the failure is fixed
shipped-in: repeated failure: the same error ended the Release-plz PR job on 3 main commits since $sha_c (first failing run https://github.com/intent-hq/intentd/actions/runs/$rp_c_run_id): error: $tarball_error (/tmp/.tmpAbC123/intentd-0.9.1) -- $tarball_cause
shipped-in: a re-run will not help -- intentd main or its v0.9.0 release tag is broken and needs a fix
shipped-in: open intentd PRs that may fix it -- wait on or help with them instead of asking for a re-run:
shipped-in:   #3888 fix(release): package the v0.11.321 baseline (https://github.com/intent-hq/intentd/pull/3888)
shipped-in:   #3886 fix: unbreak release-plz (https://github.com/intent-hq/intentd/pull/3886)"
[[ "$stderr" == "$expected_repeat" ]] || fail "repeated Release-plz failure message: $stderr"
! grep -q 'runs/46126629077/jobs\|runs/46115097298/jobs' "$temp_dir/gh.log" || fail "repeat probe read a cancelled or successful run's jobs"

# Two SHAs are enough; with no fix PR open, say so. gh without
# --allow-escape-sequences still reads the logs.
reset_stub
touch "$stub_dir/old-gh"
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|failure"
set_failed_jobs "$rp_b_run_id" 61
set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "repeated failure on two SHAs exited $status (expected 5): $stderr"
[[ "$stderr" == *$'\n'"shipped-in: repeated failure: the same error ended the Release-plz PR job on 2 main commits since $sha_b (first failing run https://github.com/intent-hq/intentd/actions/runs/$rp_b_run_id): error: $tarball_error (/tmp/.tmpAbC123/intentd-0.9.1) -- $tarball_cause"$'\n'* ]] || fail "repeated failure on two SHAs message: $stderr"
[[ "$stderr" == *$'\n'"shipped-in: no open intentd PR names the failing runs or mentions release-plz since the failures began" ]] || fail "repeated failure without fix PRs message: $stderr"

# A timed-out HEAD job is a one-off whatever its log says, and older runs that
# timed out end the streak.
reset_stub
set_failed_head
python3 -c 'import sys; p = sys.argv[1]; s = open(p).read(); open(p, "w").write(s.replace("\"failure\"", "\"timed_out\""))' \
  "$stub_dir/jobs/$rp_run_id.json"
set_release_plz_runs "$rp_run_id|7|$intentd_head|completed|failure"
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|failure"
set_failed_jobs "$rp_b_run_id" 61
set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "timed-out HEAD job exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(failed_line "Release-plz PR" timed_out)" ]] || fail "timed-out HEAD job message: $stderr"
! grep -q '/logs' "$temp_dir/gh.log" || fail "timed-out HEAD job read job logs"
reset_stub
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|timed_out"
set_failed_jobs "$rp_b_run_id" 61
set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)"
run_script intentd "$sha2"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(failed_line "Release-plz PR" failure)" ]] || fail "timed-out older run did not end the streak: $stderr"

# At most 5 logs per poll; older failed runs past the budget still date the
# streak, so a release-plz fix opened early in it is listed.
reset_stub
set_failed_head
streak=("$rp_run_id|7|$intentd_head|failure")
for n in 6 5 4 3 2 1; do
  streak+=("4600000000$n|$n|${sha_b%?}$n|failure")
  set_failed_jobs "4600000000$n" "7$n"
  set_job_log "7$n" "$tarball_error (/tmp/.tmp$n/intentd-0.9.1)"
done
set_release_plz_history "${streak[@]}" "46000000000|0|$sha_d|success"
set_open_prs "3886|fix-release-plz|2026-11-28T01:30:00Z|fix: unbreak release-plz|" \
  "2352|feat/workspace-dismiss|2026-11-28T00:30:00Z|feat: dismiss for now|Waits on release-plz."
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "long repeated failure exited $status (expected 5): $stderr"
[[ "$stderr" == *"on 5 main commits since ${sha_b%?}3 "* ]] || fail "long repeated failure did not stop at the log budget: $stderr"
[[ "$(grep -c '/logs' "$temp_dir/gh.log")" -eq 5 ]] || fail "long repeated failure read more than 5 logs"
[[ "$stderr" == *$'\n'"shipped-in:   #3886 fix: unbreak release-plz (https://github.com/intent-hq/intentd/pull/3886)" ]] || fail "long repeated failure missed the early fix PR: $stderr"
[[ "$stderr" != *"#2352"* ]] || fail "long repeated failure listed a PR older than the streak: $stderr"

# The probe is best-effort: without HEAD's log the re-run advice stays, with a
# note; a failure further back keeps the repeat found so far.
reset_stub
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|failure"
GH_STUB_FAIL=5xx GH_STUB_FAIL_ON="api repos/intent-hq/intentd/actions/jobs/$rp_job_id/logs" run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "unreadable HEAD job log exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"${repeat_skip}gh api log of job $rp_job_id on intent-hq/intentd failed: gh: Server Error (HTTP 502)"$'\n'"$(failed_line "Release-plz PR" failure)" ]] || fail "unreadable HEAD job log message: $stderr"
reset_stub
set_failed_head
set_release_plz_history "$rp_run_id|7|$intentd_head|failure" "$rp_b_run_id|6|$sha_b|failure" "$rp_c_run_id|5|$sha_c|failure"
set_failed_jobs "$rp_b_run_id" 61
set_job_log 61 "$tarball_error (/tmp/.tmpXyZ789/intentd-0.9.1)"
set_failed_jobs "$rp_c_run_id" 62
GH_STUB_FAIL=5xx GH_STUB_FAIL_ON="api repos/intent-hq/intentd/actions/jobs/62/logs" run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "unreadable older job log exited $status (expected 5): $stderr"
[[ "$stderr" == *$'\n'"${repeat_skip}gh api log of job 62 on intent-hq/intentd failed: gh: Server Error (HTTP 502)"$'\n'"shipped-in: the intentd Release-plz PR job concluded failure on main $intentd_head ($rp_run_url); "*" until the failure is fixed"$'\n'"shipped-in: repeated failure: "*" on 2 main commits since $sha_b "* ]] || fail "unreadable older job log message: $stderr"

# A Release-PR merge whose tag push failed: HEAD carries v0.9.1 but the tag
# does not exist, and that must still report exit 5.
reset_stub
set_pending_intentd failure
set_release_plz_jobs "$rp_run_id" "Release-plz release|completed|failure" \
  "Release-plz PR|completed|skipped" "$unrendered_noop_job|completed|skipped"
set_intentd_version 0.9.1
echo @404 >"$intentd_compare/$sha2...v0.9.1"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "failed tag push on a release merge exited $status (expected 5): $stderr"
[[ "$stderr" == *$'\n'"$(failed_line "Release-plz release" failure v0.9.1)" ]] || fail "failed tag push on a release merge message: $stderr"
# ...but a missing tag never confirms a no-op.
reset_stub
set_noop_intentd v0.9.1
set_intentd_version 0.9.1
echo @404 >"$intentd_compare/$sha2...v0.9.1"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no-op with a missing tag exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"shipped-in: intentd release-plz probe skipped: gh api compare $sha2...v0.9.1 on intent-hq/intentd failed: gh: Not Found (HTTP 404)" ]] || fail "no-op with a missing tag message: $stderr"

# A run (or re-run attempt) still in flight has no verdict, even when the jobs
# listing still shows an earlier failure or proof.
for verdict in noop failed; do
  reset_stub
  if [[ "$verdict" == noop ]]; then set_noop_intentd; else set_failed_intentd; fi
  set_release_plz_runs "$rp_run_id|7|$intentd_head|in_progress"
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "$verdict verdict on an in-flight run exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "$verdict verdict on an in-flight run changed stderr: $stderr"
  ! grep -q "actions/runs/$rp_run_id/jobs" "$temp_dir/gh.log" || fail "$verdict verdict on an in-flight run fetched its jobs"
done

# A completed run without a verdict (e.g. the proof job skipped) is a wait,
# and costs no Release PR, version or compare lookups.
reset_stub
set_pending_intentd
set_release_plz_jobs "$rp_run_id" "Release-plz release|completed|success" \
  "Release-plz PR|completed|success" "$unrendered_noop_job|completed|skipped"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "completed run without a verdict exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "completed run without a verdict changed stderr: $stderr"
! grep -qE 'pulls|Cargo.toml|intentd/compare/.*\.\.\.'"$intentd_head" "$temp_dir/gh.log" || fail "completed run without a verdict still ran the verdict lookups"

# Only the newest run for HEAD counts; runs for other SHAs are ignored.
reset_stub
set_noop_intentd
set_release_plz_runs "$rp_old_run_id|6|$intentd_head|completed|failure" "$rp_run_id|7|$intentd_head" "5|8|$sha|completed|failure"
set_release_plz_jobs "$rp_old_run_id" "Release-plz PR|completed|failure"
set_release_plz_jobs 5 "Release-plz PR|completed|failure"
run_script intentd "$sha2"
[[ "$status" -eq 6 ]] || fail "newest Release-plz run was not the one read (exit $status): $stderr"
! grep -q "actions/runs/$rp_old_run_id/jobs" "$temp_dir/gh.log" || fail "an older Release-plz run had its jobs fetched"

# More runs for HEAD than one page: never guess which is newest.
reset_stub
set_noop_intentd
python3 -c 'import json, sys; data = json.load(open(sys.argv[1])); data["total_count"] = 101; json.dump(data, open(sys.argv[1], "w"))' "$stub_dir/intentd-runs.json"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "truncated Release-plz run list exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"shipped-in: intentd release-plz probe skipped: could not read the Release-plz runs on intent-hq/intentd: more Release-plz runs for HEAD than one page" ]] || fail "truncated Release-plz run list message: $stderr"

# An open Release PR means a release is coming, whatever the jobs say.
for verdict in noop failed; do
  reset_stub
  if [[ "$verdict" == noop ]]; then set_noop_intentd; else set_failed_intentd; fi
  echo 2741 >"$stub_dir/intentd-prs"
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "open Release PR with a $verdict verdict exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "open Release PR with a $verdict verdict changed stderr: $stderr"
  ! grep -q 'Cargo.toml' "$temp_dir/gh.log" || fail "open Release PR still read the intentd version"
done

# No Release-plz run for HEAD yet (the reset_stub default): an ordinary wait.
reset_stub
echo behind >"$intentd_compare/$sha2...v0.9.0"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "no Release-plz run for HEAD exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line" ]] || fail "no Release-plz run for HEAD changed stderr: $stderr"
grep -q 'release-plz.yml/runs?branch=main&event=push&head_sha='"$intentd_head"'&per_page=100$' "$temp_dir/gh.log" || fail "uncarried intentd pair skipped the Release-plz run lookup"

# fe-only waits never touch intentd.
reset_stub
echo behind >"$fe_compare/$sha...v2.3.0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "fe-only wait exited $status (expected 3): $stderr"
! grep -q '^api repos/intent-hq/intentd/' "$temp_dir/gh.log" || fail "fe-only wait ran the release-plz probe"

# The probe is best-effort: any failure keeps exit 3 and says why.
probe_skip="shipped-in: intentd release-plz probe skipped: "
for case in "api repos/intent-hq/intentd/pulls?state=open&per_page=100|1|gh api open pulls on intent-hq/intentd failed: stub: gh unavailable" \
  "api repos/intent-hq/intentd/git/ref/heads/main|ratelimit|gh api main ref on intent-hq/intentd failed: gh: API rate limit exceeded" \
  "api repos/intent-hq/intentd/actions/runs/$rp_run_id/jobs?per_page=100|5xx|gh api jobs for Release-plz run $rp_run_id on intent-hq/intentd failed: gh: Server Error (HTTP 502)" \
  "api repos/intent-hq/intentd/contents/crates/intentd/Cargo.toml?ref=$intentd_head|1|gh api crates/intentd/Cargo.toml on intent-hq/intentd main $intentd_head failed: stub: gh unavailable" \
  "api repos/intent-hq/intentd/commits/v0.9.0|5xx|gh api commit of v0.9.0 on intent-hq/intentd failed: gh: Server Error (HTTP 502)" \
  "api repos/intent-hq/intentd/compare/$sha2...$intentd_head|network|gh api compare $sha2...$intentd_head on intent-hq/intentd failed: error connecting"; do
  IFS='|' read -r fail_on mode expected <<<"$case"
  reset_stub
  set_noop_intentd
  GH_STUB_FAIL=$mode GH_STUB_FAIL_ON=$fail_on run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "probe failure on '$fail_on' exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line"$'\n'"$probe_skip$expected"* ]] || fail "probe failure on '$fail_on' message: $stderr"
done

reset_stub
set_noop_intentd
echo 'not json' >"$stub_dir/intentd-runs.json"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "malformed Release-plz runs exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"${probe_skip}could not read the Release-plz runs on intent-hq/intentd: "* ]] || fail "malformed Release-plz runs message: $stderr"

reset_stub
set_noop_intentd
echo 'main' >"$stub_dir/intentd-head"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "malformed intentd main ref exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"${probe_skip}unexpected main ref 'main' on intent-hq/intentd" ]] || fail "malformed intentd main ref message: $stderr"

reset_stub
set_noop_intentd
printf '[package]\nname = "intentd"\nversion.workspace = true\n' >"$stub_dir/intentd-cargo.toml"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "unreadable intentd version exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"${probe_skip}could not read the intentd version on intent-hq/intentd main $intentd_head" ]] || fail "unreadable intentd version message: $stderr"

# Release (cargo-dist, v-release.yml) verdict: an uncarried intentd commit
# that a vX.Y.Z tag carries waits on that tag's Release run to publish it.
# 2026-11-30: Release run 46518618831 for v0.11.328 failed in its plan job on
# a download error and every poll answered "not yet" for ~6 h (36 polls)
# until a re-run published it.
rel_run_id=46518618831
rel_run_url="https://github.com/intent-hq/intentd/actions/runs/$rel_run_id"
rel_job_id=70000000328
rel_prev_run_id=46500000000
# Each spec is "<run id>|<run number>|<head branch>[|<status>[|<conclusion>]]"
# (default completed, success); newest first as the API lists them.
set_intentd_release_runs() {
  local spec id number branch run_status conclusion runs=""
  for spec in "$@"; do
    IFS='|' read -r id number branch run_status conclusion <<<"$spec"
    run_status=${run_status:-completed}
    if [[ "$run_status" != completed ]]; then
      conclusion=null
    else
      conclusion="\"${conclusion:-success}\""
    fi
    runs+="${runs:+,}{\"id\":$id,\"run_number\":$number,\"head_branch\":\"$branch\",\"head_sha\":\"$baseline_sha\",\"event\":\"push\",\"status\":\"$run_status\",\"conclusion\":$conclusion,\"created_at\":\"$(run_created "$((number % 24))")\",\"html_url\":\"https://github.com/intent-hq/intentd/actions/runs/$id\"}"
  done
  printf '{"total_count":%d,"workflow_runs":[%s]}\n' "$#" "$runs" >"$stub_dir/intentd-release-runs.json"
}
# Run $1's job "${3:-plan}" (id $2) ended with ${4:-failure}; the rest skipped.
set_release_build_jobs() {
  mkdir -p "$stub_dir/jobs"
  printf '{"total_count":3,"jobs":[{"id":1%s,"name":"runner-route / probe","status":"completed","conclusion":"success"},{"id":%s,"name":"%s","status":"completed","conclusion":"%s"},{"id":2%s,"name":"host","status":"completed","conclusion":"skipped"}]}\n' \
    "$2" "$2" "${3:-plan}" "${4:-failure}" "$2" >"$stub_dir/jobs/$1.json"
}
set_build_log() {
  mkdir -p "$stub_dir/logs"
  printf '2026-11-30T03:00:01.0000000Z Installing dist\n2026-11-30T03:00:02.0000000Z %s\n2026-11-30T03:00:02.0000000Z ##[error]Process completed with exit code 1.\n' "$2" >"$stub_dir/logs/$1"
}
download_error='curl: (56) Recv failure: Connection reset by peer'
# $sha2 is newer than the v0.9.0 the fe pins and carried by the v0.9.1 tag,
# whose Release run failed in plan; v0.9.0's run published it.
set_failed_release_build() {
  echo behind >"$intentd_compare/$sha2...v0.9.0"
  echo ahead >"$intentd_compare/$sha2...v0.9.1"
  set_intentd_release_runs "$rel_run_id|328|v0.9.1|completed|${1:-failure}" "$rel_prev_run_id|327|v0.9.0"
  set_release_build_jobs "$rel_run_id" "$rel_job_id" plan "${1:-failure}"
  set_build_log "$rel_job_id" "$download_error"
}
release_build_line() {
  printf 'shipped-in: the intentd Release run for %s failed: %s (%s); %s wait on %s, which is not published until %s\n' \
    "${4:-v0.9.1}" "$1" "${3:-$rel_run_url}" "$sha2" "${4:-v0.9.1}" "${2:-someone re-runs that run}"
}

# The incident: the newest tag's Release run failed in plan. Runs for other
# refs (not a vX.Y.Z tag) are ignored.
reset_stub
set_failed_release_build
python3 -c '
import json, sys
path = sys.argv[1]
data = json.load(open(path))
data["workflow_runs"].insert(0, dict(data["workflow_runs"][0], id=46519999999, run_number=329,
                                     head_branch="sitter-v1.4.0", status="in_progress", conclusion=None))
json.dump(data, open(path, "w"))
' "$stub_dir/intentd-release-runs.json"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "failed Release run exited $status (expected 5): $stderr"
[[ -z "$stdout" ]] || fail "failed Release run printed '$stdout'"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(release_build_line 'job "plan" concluded failure')" ]] || fail "failed Release run message: $stderr"
grep -q "^api repos/intent-hq/intentd/actions/runs/$rel_run_id/jobs?per_page=100 --paginate\$" "$temp_dir/gh.log" || fail "failed Release run did not fetch its jobs"
! grep -q '^run list' "$temp_dir/gh.log" || fail "failed Release run still probed the Release Alpha run"

# A timed-out job is exit 5 too, without reading logs; so is a run that
# failed before any job started.
reset_stub
set_failed_release_build timed_out
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "timed-out Release job exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(release_build_line 'job "plan" concluded timed_out')" ]] || fail "timed-out Release job message: $stderr"
! grep -q '/logs' "$temp_dir/gh.log" || fail "timed-out Release job read job logs"
reset_stub
set_failed_release_build startup_failure
echo '{"total_count":0,"jobs":[]}' >"$stub_dir/jobs/$rel_run_id.json"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "startup_failure Release run exited $status (expected 5): $stderr"
[[ "$stderr" == *$'\n'"$(release_build_line 'the run concluded startup_failure')" ]] || fail "startup_failure Release run message: $stderr"

# No verdict: a re-run in flight or passed, a cancelled run, a newer tag's run
# superseding the failed one, a failed tag that does not carry the commit, or
# an older tag whose Release run published it (the fe pin has not caught up).
for shape in rerunning rerun-passed cancelled newer-tag not-carried published; do
  reset_stub
  set_failed_release_build
  case "$shape" in
    rerunning) set_intentd_release_runs "$rel_run_id|328|v0.9.1|in_progress" "$rel_prev_run_id|327|v0.9.0" ;;
    rerun-passed) set_intentd_release_runs "$rel_run_id|328|v0.9.1" "$rel_prev_run_id|327|v0.9.0" ;;
    cancelled) set_intentd_release_runs "$rel_run_id|328|v0.9.1|completed|cancelled" "$rel_prev_run_id|327|v0.9.0" ;;
    newer-tag) set_intentd_release_runs "46520000000|329|v0.9.2|queued" "$rel_run_id|328|v0.9.1|completed|failure" ;;
    not-carried) echo behind >"$intentd_compare/$sha2...v0.9.1" ;;
    published)
      set_intentd_release_runs "46520000000|329|v0.9.2|completed|failure" "$rel_run_id|328|v0.9.1" "$rel_prev_run_id|327|v0.9.0"
      echo ahead >"$intentd_compare/$sha2...v0.9.2" ;;
  esac
  run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "$shape Release run exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line" ]] || fail "$shape Release run changed stderr: $stderr"
  [[ "$shape" == not-carried ]] || ! grep -qE "actions/runs/($rel_run_id|46520000000)/jobs" "$temp_dir/gh.log" || fail "$shape Release run fetched the failed run's jobs"
done

# An open Release PR that carries the commit supersedes a one-off failed run:
# a re-run would rebuild the old code. 2026-12-04: Release run 47331266031
# for v0.11.352 failed on a build bug intentd#4085 had fixed, and the open
# Release PR intentd#4088 (v0.11.353) carried the same commits, yet every poll
# asked for a re-run. Each spec is "<number>|<head ref>|<head sha>|<head repo>|<title>".
set_release_prs() {
  python3 -c '
import json, sys
prs = []
for spec in sys.argv[1:]:
    number, ref, sha, repo, title = spec.split("|", 4)
    prs.append({"number": int(number), "title": title, "body": None, "created_at": "2026-12-04T09:00:00Z",
                "head": {"ref": ref, "sha": sha, "repo": {"full_name": repo}},
                "html_url": "https://github.com/intent-hq/intentd/pull/" + number})
print(json.dumps(prs))
' "$@" >"$stub_dir/intentd-fix-prs.json"
}
release_pr_sha=4088aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
fork_pr_sha=4087bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
release_pr="4088|release-plz-2026-12-04|$release_pr_sha|intent-hq/intentd|chore: release v0.9.2"
set_superseded_release_build() {
  set_failed_release_build "$@"
  set_build_log "$rel_job_id" 'error: could not compile `intentd` (lib) due to 1 previous error'
  echo 4088 >"$stub_dir/intentd-prs"
  set_release_prs "4087|release-plz-fork|$fork_pr_sha|someone/intentd|chore: release v0.9.2" "$release_pr"
  echo ahead >"$intentd_compare/$sha2...$release_pr_sha"
}
reset_stub
set_superseded_release_build
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "Release PR superseding a failed Release run exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"shipped-in: the intentd Release run for v0.9.1 failed: job \"plan\" concluded failure ($rel_run_url), but the open intentd Release PR #4088 \"chore: release v0.9.2\" (https://github.com/intent-hq/intentd/pull/4088) also carries $sha2 -- no re-run needed, waiting on that release" ]] ||
  fail "Release PR superseding a failed Release run message: $stderr"
! grep -q "compare/$sha2...$fork_pr_sha" "$temp_dir/gh.log" || fail "superseding Release PR check trusted a fork PR"

# A transient failure (the download error, a timed-out job) ships sooner on a
# re-run than behind a Release PR waiting to merge.
for detail in failure timed_out; do
  reset_stub
  set_superseded_release_build "$detail"
  [[ "$detail" == timed_out ]] ||
    set_build_log "$rel_job_id" 'error: failed to download dist from https://github.com/axodotdev/cargo-dist/releases: Connection reset by peer'
  run_script intentd "$sha2"
  [[ "$status" -eq 5 ]] || fail "transient $detail with a Release PR exited $status (expected 5): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(release_build_line "job \"plan\" concluded $detail")" ]] || fail "transient $detail with a Release PR message: $stderr"
done

# No superseder keeps the re-run advice: a Release PR from a fork, one that
# does not carry the commit, a non-release PR that does, and a newer tag that
# carries it but has no Release run of its own (it is not on its way); so does
# a failed lookup, with a note.
reset_stub
set_failed_release_build
set_intentd_version 0.9.2
echo ahead >"$intentd_compare/$sha2...v0.9.2"
set_release_prs "4087|release-plz-fork|$fork_pr_sha|someone/intentd|chore: release v0.9.2" "$release_pr" \
  "4089|fix/build|$fork_pr_sha|intent-hq/intentd|fix: repair the build"
echo behind >"$intentd_compare/$sha2...$release_pr_sha"
echo ahead >"$intentd_compare/$sha2...$fork_pr_sha"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "unsuperseded failed Release run exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(release_build_line 'job "plan" concluded failure')" ]] || fail "unsuperseded failed Release run message: $stderr"
reset_stub
set_failed_release_build
GH_STUB_FAIL=1 GH_STUB_FAIL_ON="api repos/intent-hq/intentd/pulls?state=open&per_page=100" run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "failed superseder lookup exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line
shipped-in: intentd superseding-release probe skipped: gh api open pulls on intent-hq/intentd failed: stub: gh unavailable
$(release_build_line 'job "plan" concluded failure')" ]] || fail "failed superseder lookup message: $stderr"

# The same error in the same job on two tags: a re-run will not help, and
# open fixes that name a failing run or mention cargo-dist are listed. The
# error names each run's own version, which is not a difference.
reset_stub
echo behind >"$intentd_compare/$sha2...v0.9.0"
echo ahead >"$intentd_compare/$sha2...v0.9.2"
rel_older_run_id=46519000000
set_intentd_release_runs "$rel_run_id|329|v0.9.2|completed|failure" "46518900000|328|v0.9.1|completed|cancelled" \
  "$rel_older_run_id|327|v0.9.1|completed|failure" "$rel_prev_run_id|326|v0.9.0"
versioned_error() {
  printf 'error: failed to package intentd-%s for v%s-alpha.1: unknown field `targetz` in dist-workspace.toml\n' "$1" "$1"
}
set_release_build_jobs "$rel_run_id" "$rel_job_id"
set_build_log "$rel_job_id" "$(versioned_error 0.9.2)"
set_release_build_jobs "$rel_older_run_id" 70000000327
set_build_log 70000000327 "$(versioned_error 0.9.1)"
set_open_prs "3990|fix-dist|2026-11-30T09:00:00Z|fix(release): repair dist-workspace.toml|Breaks cargo-dist plan." \
  "3991|feat/other|2026-11-30T09:00:00Z|feat: unrelated|Mentions release-plz only." \
  "3992|release-plz-2026-11-30|2026-11-30T09:00:00Z|chore: release|Fixes run $rel_run_id."
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "repeated Release failure exited $status (expected 5): $stderr"
expected_release_repeat="$intentd_not_carried_line
$(release_build_line 'job "plan" concluded failure' 'the failure is fixed' "$rel_run_url" v0.9.2)
shipped-in: repeated failure: the same error ended the plan job on 2 intentd tags since v0.9.1 (first failing run https://github.com/intent-hq/intentd/actions/runs/$rel_older_run_id): $(versioned_error 0.9.2)
shipped-in: a re-run will not help -- the intentd Release workflow (v-release.yml) is broken and needs a fix
shipped-in: open intentd PRs that may fix it -- wait on or help with them instead of asking for a re-run:
shipped-in:   #3990 fix(release): repair dist-workspace.toml (https://github.com/intent-hq/intentd/pull/3990)"
[[ "$stderr" == "$expected_release_repeat" ]] || fail "repeated Release failure message: $stderr"
! grep -q 'runs/46518900000/jobs\|runs/46500000000/jobs' "$temp_dir/gh.log" || fail "Release repeat probe read a cancelled or successful run's jobs"
# A repeated failure would break the next release too: a carrying Release PR
# does not hide it.
set_release_prs "$release_pr" "3990|fix-dist|$fork_pr_sha|intent-hq/intentd|fix(release): repair dist-workspace.toml"
echo ahead >"$intentd_compare/$sha2...$release_pr_sha"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "repeated Release failure with a Release PR exited $status (expected 5): $stderr"
[[ "$stderr" == "$expected_release_repeat" ]] || fail "repeated Release failure with a Release PR message: $stderr"

# A download error that repeats is still worth a re-run.
reset_stub
set_failed_release_build
set_intentd_release_runs "$rel_run_id|328|v0.9.1|completed|failure" "$rel_older_run_id|327|v0.9.0|completed|failure"
set_release_build_jobs "$rel_older_run_id" 70000000327
set_build_log 70000000327 "$download_error"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "repeated Release download error exited $status (expected 5): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"$(release_build_line 'job "plan" concluded failure')" ]] || fail "repeated Release download error message: $stderr"

# The probe is best-effort: any failure keeps exit 3 and says why.
release_probe_skip="shipped-in: intentd Release probe skipped: "
for case in "api repos/intent-hq/intentd/actions/workflows/v-release.yml/runs?event=push&per_page=30|5xx|gh api Release runs on intent-hq/intentd failed: gh: Server Error (HTTP 502)" \
  "api repos/intent-hq/intentd/actions/runs/$rel_run_id/jobs?per_page=100|1|gh api jobs for Release run $rel_run_id on intent-hq/intentd failed: stub: gh unavailable" \
  "api repos/intent-hq/intentd/compare/$sha2...v0.9.1|network|gh api compare $sha2...v0.9.1 on intent-hq/intentd failed: error connecting"; do
  IFS='|' read -r fail_on mode expected <<<"$case"
  reset_stub
  set_failed_release_build
  GH_STUB_FAIL=$mode GH_STUB_FAIL_ON=$fail_on run_script intentd "$sha2"
  [[ "$status" -eq 3 ]] || fail "Release probe failure on '$fail_on' exited $status (expected 3): $stderr"
  [[ "$stderr" == "$intentd_not_carried_line"$'\n'"$release_probe_skip$expected"* ]] || fail "Release probe failure on '$fail_on' message: $stderr"
done
reset_stub
set_failed_release_build
echo 'not json' >"$stub_dir/intentd-release-runs.json"
run_script intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "malformed Release runs exited $status (expected 3): $stderr"
[[ "$stderr" == "$intentd_not_carried_line"$'\n'"${release_probe_skip}could not read the Release runs on intent-hq/intentd: "* ]] || fail "malformed Release runs message: $stderr"

# Stall detection: on the exit-3 path the active cloudlands-fe Release Alpha
# run is probed and a job queued past SHIPPED_IN_STALL_MINUTES turns exit 3
# into exit 5 (intent-hq/cloudlands-fe run 34716428577 sat queued for hours
# on an unserved runner label while hooks kept reporting "not cut yet").
run_id=34716428577
run_url="https://github.com/intent-hq/cloudlands-fe/actions/runs/$run_id"
stalled_job='build-linux (arm64, gh-linux-arm64-8x)'
jobs_call="api repos/intent-hq/cloudlands-fe/actions/runs/$run_id/jobs --paginate"
not_carried_line="shipped-in: $sha is not carried by the newest 3 release(s) on intent-hq/cloudlands-releases (newest v2.3.0)"

set_uncarried_fe() {
  echo behind >"$fe_compare/$sha...v2.3.0"
  echo behind >"$fe_compare/$sha...v2.2.0"
  echo behind >"$fe_compare/$sha...v2.1.0"
}
minutes_ago() {
  python3 -c 'import datetime, sys; print((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=int(sys.argv[1]))).strftime("%Y-%m-%dT%H:%M:%SZ"))' "$1"
}
run_url_of() {
  printf 'https://github.com/intent-hq/cloudlands-fe/actions/runs/%s\n' "$1"
}
# The `gh run list` payload from "<run id>|<status>|<created minutes ago>"
# specs, newest first as gh lists them.
set_release_runs() {
  local runs="" spec id run_status
  for spec in "$@"; do
    id=${spec%%|*}; spec=${spec#*|}; run_status=${spec%%|*}
    runs+=$(printf '%s{"databaseId":%s,"status":"%s","url":"%s","displayTitle":"Release Alpha","createdAt":"%s"}' "${runs:+,}" "$id" "$run_status" "$(run_url_of "$id")" "$(minutes_ago "${spec#*|}")")
  done
  printf '[%s]\n' "$runs" >"$stub_dir/runs.json"
}
set_release_run() {
  set_release_runs "$run_id|$1|60"
}
# One REST jobs page from "<name>|<status>|<minutes ago>" specs.
jobs_page() {
  local jobs="" spec name job_status
  for spec in "$@"; do
    name=${spec%%|*}; spec=${spec#*|}; job_status=${spec%%|*}
    jobs+=$(printf '%s{"name":"%s","status":"%s","created_at":"%s"}' "${jobs:+,}" "$name" "$job_status" "$(minutes_ago "${spec#*|}")")
  done
  printf '{"total_count":%d,"jobs":[%s]}\n' "$#" "$jobs"
}
set_run_jobs() {
  local id=$1
  shift
  mkdir -p "$stub_dir/jobs"
  jobs_page "$@" >"$stub_dir/jobs/$id.json"
}
set_release_jobs() {
  set_run_jobs "$run_id" "$@"
}

reset_stub
set_uncarried_fe
set_release_run in_progress
set_release_jobs "build-macos|completed|45" "$stalled_job|queued|45" "publish|queued|2"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "stalled Release Alpha run exited $status (expected 5): $stderr"
[[ -z "$stdout" ]] || fail "stalled Release Alpha run printed '$stdout'"
since=$(python3 -c 'import json, sys; print([j for j in json.load(sys.stdin)["jobs"] if j["name"] == sys.argv[1]][0]["created_at"])' "$stalled_job" <"$stub_dir/jobs/$run_id.json")
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha run $run_url stalled: job \"$stalled_job\" queued for 45 min (since $since)" ]] || fail "stalled Release Alpha run message: $stderr"
grep -q "^$jobs_call\$" "$temp_dir/gh.log" || fail "jobs were not fetched via the paginated REST endpoint"

# A run that is `queued` at run level (the incident shape: the run never left
# queued while its only job waited on an unserved label) is probed the same way.
reset_stub
set_uncarried_fe
set_release_run queued
set_release_jobs "$stalled_job|queued|31"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "queued Release Alpha run with a stalled job exited $status (expected 5): $stderr"
[[ "$stderr" == *"stalled: job \"$stalled_job\" queued for 31 min"* ]] || fail "queued Release Alpha run message: $stderr"

# Release Alpha runs share the `cloudlands-release` concurrency group without
# cancel-in-progress: a newer tag's run sits entirely queued behind the run
# holding the group. Only the oldest active run is probed.
newer_run_id=34716500000
older_run_id=34716400000
reset_stub
set_uncarried_fe
set_release_runs "$newer_run_id|queued|40" "$older_run_id|in_progress|55" "34716300000|completed|300"
set_run_jobs "$newer_run_id" "build-macos|queued|40" "$stalled_job|queued|40" "publish|queued|40"
set_run_jobs "$older_run_id" "build-macos|completed|55" "$stalled_job|in_progress|55" "publish|queued|1"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "newer run queued behind an in-progress run exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line" ]] || fail "newer run queued behind an in-progress run changed stderr: $stderr"
grep -q "^api repos/intent-hq/cloudlands-fe/actions/runs/$older_run_id/jobs --paginate\$" "$temp_dir/gh.log" || fail "jobs of the older active run were not fetched"
! grep -q "^api repos/intent-hq/cloudlands-fe/actions/runs/$newer_run_id/" "$temp_dir/gh.log" || fail "jobs of the newer run waiting on the concurrency group were fetched"

reset_stub
set_uncarried_fe
set_release_runs "$newer_run_id|queued|20" "$older_run_id|in_progress|70"
set_run_jobs "$newer_run_id" "$stalled_job|queued|20"
set_run_jobs "$older_run_id" "build-macos|completed|70" "$stalled_job|queued|50"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "older active run with a stalled job exited $status (expected 5): $stderr"
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha run $(run_url_of "$older_run_id") stalled: job \"$stalled_job\" queued for 50 min"* ]] || fail "older active run stall message: $stderr"
! grep -q "^api repos/intent-hq/cloudlands-fe/actions/runs/$newer_run_id/" "$temp_dir/gh.log" || fail "the newer queued run was probed alongside the older one"

# Completed runs are never candidates, whatever the listing order.
reset_stub
set_uncarried_fe
set_release_runs "$newer_run_id|completed|20" "$older_run_id|queued|50"
set_run_jobs "$older_run_id" "$stalled_job|queued|50"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "active run behind a completed newer run exited $status (expected 5): $stderr"
[[ "$stderr" == *"Release Alpha run $(run_url_of "$older_run_id") stalled"* ]] || fail "active run behind a completed newer run message: $stderr"

# --paginate emits one JSON object per page; a stalled job on a later page
# still counts.
reset_stub
set_uncarried_fe
set_release_run in_progress
mkdir -p "$stub_dir/jobs"
{ jobs_page "build-macos|in_progress|40"; jobs_page "$stalled_job|queued|40"; } >"$stub_dir/jobs/$run_id.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "stalled job on the second jobs page exited $status (expected 5): $stderr"
[[ "$stderr" == *"job \"$stalled_job\" queued for 40 min"* ]] || fail "second-page stall message: $stderr"

# intentd-only changes ride the same fe Release Alpha run.
reset_stub
echo behind >"$intentd_compare/$sha2...v0.9.0"
set_release_run in_progress
set_release_jobs "$stalled_job|queued|45"
run_script intentd "$sha2"
[[ "$status" -eq 5 ]] || fail "stalled run for an intentd pair exited $status (expected 5): $stderr"
[[ "$stderr" == *"$sha2 is not carried by"*$'\n'*"Release Alpha run $run_url stalled"* ]] || fail "intentd stall message: $stderr"

reset_stub
set_uncarried_fe
set_release_run in_progress
set_release_jobs "build-macos|completed|20" "$stalled_job|queued|10" "publish|queued|1"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "queued job under the threshold exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line" ]] || fail "queued job under the threshold changed stderr: $stderr"

reset_stub
set_uncarried_fe
set_release_run in_progress
set_release_jobs "build-macos|completed|90" "$stalled_job|in_progress|90" "publish|queued|0"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "in-progress jobs exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line" ]] || fail "in-progress jobs changed stderr: $stderr"

reset_stub
set_uncarried_fe
set_release_runs "$run_id|completed|60" "$older_run_id|completed|400"
set_release_jobs "$stalled_job|queued|500"
set_run_jobs "$older_run_id" "$stalled_job|queued|500"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "all runs completed exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line" ]] || fail "all runs completed changed stderr: $stderr"
grep -q '^run list ' "$temp_dir/gh.log" || fail "completed runs were not listed"
! grep -q '^api repos/intent-hq/cloudlands-fe/actions/runs/' "$temp_dir/gh.log" || fail "a completed run had its jobs fetched"

reset_stub
set_uncarried_fe
echo '[]' >"$stub_dir/runs.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "no Release Alpha run exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line" ]] || fail "no Release Alpha run changed stderr: $stderr"
! grep -q '^api repos/intent-hq/cloudlands-fe/actions/runs/' "$temp_dir/gh.log" || fail "no Release Alpha run still fetched jobs"

reset_stub
set_uncarried_fe
set_release_run in_progress
set_release_jobs "$stalled_job|queued|10"
SHIPPED_IN_STALL_MINUTES=5 run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "SHIPPED_IN_STALL_MINUTES=5 with a 10 min queue exited $status (expected 5): $stderr"
[[ "$stderr" == *"queued for 10 min"* ]] || fail "SHIPPED_IN_STALL_MINUTES=5 message: $stderr"
SHIPPED_IN_STALL_MINUTES=11 run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "SHIPPED_IN_STALL_MINUTES=11 with a 10 min queue exited $status (expected 3): $stderr"
# A leading zero must read as decimal, not octal.
SHIPPED_IN_STALL_MINUTES=08 run_script cloudlands-fe "$sha"
[[ "$status" -eq 5 ]] || fail "SHIPPED_IN_STALL_MINUTES=08 with a 10 min queue exited $status (expected 5): $stderr"
[[ "$stderr" != *"too great for base"* ]] || fail "SHIPPED_IN_STALL_MINUTES=08 was parsed as octal: $stderr"
for disabled in 0 00; do
  : >"$temp_dir/gh.log"
  SHIPPED_IN_STALL_MINUTES=$disabled run_script cloudlands-fe "$sha"
  [[ "$status" -eq 3 ]] || fail "SHIPPED_IN_STALL_MINUTES=$disabled exited $status (expected 3): $stderr"
  [[ "$stderr" == "$not_carried_line" ]] || fail "SHIPPED_IN_STALL_MINUTES=$disabled changed stderr: $stderr"
  ! grep -q '^run list' "$temp_dir/gh.log" || fail "SHIPPED_IN_STALL_MINUTES=$disabled still listed Release Alpha runs"
done
SHIPPED_IN_STALL_MINUTES=soon run_script cloudlands-fe "$sha"
[[ "$status" -eq 2 ]] || fail "non-numeric SHIPPED_IN_STALL_MINUTES exited $status (expected 2)"
[[ "$stderr" == *"SHIPPED_IN_STALL_MINUTES must be a non-negative integer"* ]] || fail "non-numeric SHIPPED_IN_STALL_MINUTES message: $stderr"

# The probe is best-effort: its failures never turn exit 3 into 1/4/5.
for mode in 1 ratelimit; do
  reset_stub
  set_uncarried_fe
  set_release_run in_progress
  set_release_jobs "$stalled_job|queued|500"
  GH_STUB_FAIL=$mode GH_STUB_FAIL_ON="run list" run_script cloudlands-fe "$sha"
  [[ "$status" -eq 3 ]] || fail "run list failure ($mode) exited $status (expected 3): $stderr"
  [[ -z "$stdout" ]] || fail "run list failure ($mode) printed '$stdout'"
  [[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha stall probe skipped: gh run list on intent-hq/cloudlands-fe failed: "* ]] || fail "run list failure ($mode) message: $stderr"
done
[[ "$stderr" == *"gh: API rate limit exceeded for user ID 526899."* ]] || fail "run list failure hid gh stderr: $stderr"

reset_stub
set_uncarried_fe
set_release_run in_progress
set_release_jobs "$stalled_job|queued|500"
GH_STUB_FAIL=5xx GH_STUB_FAIL_ON="api repos/intent-hq/cloudlands-fe/actions/runs/$run_id/jobs" run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "jobs failure exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha stall probe skipped: gh api jobs for Release Alpha run $run_id on intent-hq/cloudlands-fe failed: gh: Server Error (HTTP 502)" ]] || fail "jobs failure message: $stderr"

reset_stub
set_uncarried_fe
set_release_run in_progress
mkdir -p "$stub_dir/jobs"
echo '{"jobs": [' >"$stub_dir/jobs/$run_id.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "malformed jobs payload exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha stall probe skipped: could not read the jobs of Release Alpha run $run_id on intent-hq/cloudlands-fe: "* ]] || fail "malformed jobs payload message: $stderr"

reset_stub
set_uncarried_fe
set_release_run in_progress
mkdir -p "$stub_dir/jobs"
printf '{"total_count":1,"jobs":[{"name":"%s","status":"queued","created_at":"yesterday"}]}\n' "$stalled_job" >"$stub_dir/jobs/$run_id.json"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "malformed job timestamp exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha stall probe skipped: could not read the jobs of Release Alpha run $run_id on intent-hq/cloudlands-fe: "* ]] || fail "malformed job timestamp message: $stderr"

reset_stub
set_uncarried_fe
echo '[{"databaseId":' >"$stub_dir/runs.json"
set_release_jobs "$stalled_job|queued|500"
run_script cloudlands-fe "$sha"
[[ "$status" -eq 3 ]] || fail "malformed run list exited $status (expected 3): $stderr"
[[ "$stderr" == "$not_carried_line"$'\n'"shipped-in: Release Alpha stall probe skipped: could not read the active Release Alpha runs on intent-hq/cloudlands-fe: "* ]] || fail "malformed run list message: $stderr"
! grep -q '^api repos/intent-hq/cloudlands-fe/actions/runs/' "$temp_dir/gh.log" || fail "malformed run list still fetched jobs"

# The sitter ships only in its own sitter-vX.Y.Z release, never with the
# daemon pin: intentd#4072's respawn fix (ed8a1a5a) was reported shipped in
# cloudlands-fe v2.423.0 while installs still ran sitter 0.1.24. A commit that
# only touches the sitter is judged on the sitter line alone; one that also
# touches the daemon needs both. A sitter tag counts once its Release sitter
# run succeeded (the run creates the release before uploading assets and
# refreshing sitter-latest).
fe_sha=0a1b2c3d4e5f60718293a4b5c6d7e8f901234567
sitter_run_url() {
  printf 'https://github.com/intent-hq/intentd/actions/runs/%s\n' "$1"
}
# Each spec is "<tag>|<run id>|<status>|<conclusion or empty>".
set_sitter_runs() {
  local spec tag id run_status conclusion runs=""
  for spec in "$@"; do
    IFS='|' read -r tag id run_status conclusion <<<"$spec"
    runs+="${runs:+,}$(python3 -c 'import json, sys; print(json.dumps({"id": int(sys.argv[2]), "run_number": int(sys.argv[2]), "head_branch": sys.argv[1], "status": sys.argv[3], "conclusion": sys.argv[4] or None, "html_url": sys.argv[5]}))' "$tag" "$id" "$run_status" "$conclusion" "$(sitter_run_url "$id")")"
  done
  printf '{"total_count":%d,"workflow_runs":[%s]}\n' "$#" "$runs" >"$stub_dir/sitter-runs.json"
}
set_sitter_version() {
  printf '[package]\nname = "intentd-sitter"\nversion = "%s"\n\n[dependencies]\nserde = { version = "1.0.0" }\n' "$1" >"$stub_dir/sitter-cargo.toml"
}
# $sha touches only the sitter; tags 0.1.9 < 0.1.10 < 0.1.24 (plus a
# prerelease and a malformed tag), each published by a successful run;
# intentd main is still at 0.1.24.
set_sitter() {
  mkdir -p "$stub_dir/intentd-files"
  printf '%s\n' "${1:-crates/intentd-sitter/src/main.rs}" >"$stub_dir/intentd-files/$sha"
  printf 'refs/tags/sitter-v0.1.9\nrefs/tags/sitter-v0.1.24-rc.1\nrefs/tags/sitter-v0.1.10\nrefs/tags/sitter-v0.1.24\nrefs/tags/sitter-vbad\n' >"$stub_dir/sitter-tags"
  set_sitter_runs "sitter-v0.1.24|303|completed|success" "sitter-v0.1.10|302|completed|success" "sitter-v0.1.9|301|completed|success"
  set_sitter_version 0.1.24
  mkdir -p "$stub_dir/mirror"
  for tag in sitter-v0.1.9 sitter-v0.1.10 sitter-v0.1.24; do
    printf 'false\t14\n' >"$stub_dir/mirror/$tag"
  done
}
sitter_not_carried_line="shipped-in: $sha touches the sitter and is not carried by the newest sitter release (sitter-v0.1.24); sitter changes ship only in a sitter-vX.Y.Z release from intentd's release-sitter.yml"

# The incident: a sitter-only commit with no sitter release yet waits, and is
# not judged by the daemon pin at all.
reset_stub
set_sitter
echo behind >"$intentd_compare/$sha...sitter-v0.1.24"
run_script intentd "$sha"
[[ "$status" -eq 3 ]] || fail "uncarried sitter commit exited $status (expected 3): $stderr"
[[ -z "$stdout" ]] || fail "uncarried sitter commit printed '$stdout'"
[[ "$stderr" == "$sitter_not_carried_line" ]] || fail "uncarried sitter message: $stderr"
! grep -q '^release download\|compare/[^ ]*\.\.\.v0\.9' "$temp_dir/gh.log" || fail "a sitter-only commit was judged by the daemon pin"
! grep -q "compare/$sha...sitter-v0.1.10 " "$temp_dir/gh.log" || fail "uncarried sitter commit compared older sitter tags"
! grep -q 'rc.1' "$temp_dir/gh.log" || fail "a sitter prerelease tag was compared"

# Carried: the oldest successfully published carrier, compared numerically.
reset_stub
set_sitter scripts/install.ps1
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo identical >"$intentd_compare/$sha...sitter-v0.1.10"
echo behind >"$intentd_compare/$sha...sitter-v0.1.9"
run_script intentd "$sha"
[[ "$status" -eq 0 ]] || fail "installer-only commit exited $status: $stderr"
[[ "$stdout" == "sitter-v0.1.10 sitterVersion=0.1.10" ]] || fail "installer-only commit printed '$stdout'"

# A failed (or re-run) older carrier is skipped for a newer published one.
reset_stub
set_sitter
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo ahead >"$intentd_compare/$sha...sitter-v0.1.10"
echo behind >"$intentd_compare/$sha...sitter-v0.1.9"
set_sitter_runs "sitter-v0.1.24|303|completed|success" "sitter-v0.1.10|305|completed|failure" "sitter-v0.1.10|302|completed|success" "sitter-v0.1.9|301|completed|success"
run_script intentd "$sha"
[[ "$status" -eq 0 && "$stdout" == "sitter-v0.1.24 sitterVersion=0.1.24" ]] || fail "failed oldest carrier exited $status, printed '$stdout': $stderr"

# The only carrier's Release sitter run failed: a person must re-run it.
reset_stub
set_sitter
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
set_sitter_runs "sitter-v0.1.24|303|completed|failure" "sitter-v0.1.10|302|completed|success"
run_script intentd "$sha"
[[ "$status" -eq 5 ]] || fail "failed sitter release run exited $status (expected 5): $stderr"
[[ "$stderr" == "shipped-in: sitter-v0.1.24 carries $sha, but its Release sitter run concluded failure ($(sitter_run_url 303)); re-run it to publish the sitter" ]] || fail "failed sitter run message: $stderr"

# Still publishing (the release object exists before the assets): wait.
for spec in "sitter-v0.1.24|303|in_progress|" "-"; do
  reset_stub
  set_sitter
  echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
  echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
  if [[ "$spec" == - ]]; then set_sitter_runs "sitter-v0.1.10|302|completed|success"; else set_sitter_runs "$spec"; fi
  run_script intentd "$sha"
  [[ "$status" -eq 3 ]] || fail "unpublished sitter carrier ($spec) exited $status (expected 3): $stderr"
  [[ "$stderr" == "shipped-in: sitter-v0.1.24 carries $sha, but its Release sitter run has not published it yet" ]] || fail "unpublished sitter carrier ($spec) message: $stderr"
done

# release-sitter.yml succeeds without INTENTD_RELEASES_TOKEN, skipping the
# public intent-hq/intentd-releases mirror install.sh downloads from: such a
# tag has not shipped. An older unmirrored carrier yields to a newer mirrored
# one; an unmirrored newest carrier needs a person.
reset_stub
set_sitter
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo ahead >"$intentd_compare/$sha...sitter-v0.1.10"
echo behind >"$intentd_compare/$sha...sitter-v0.1.9"
rm "$stub_dir/mirror/sitter-v0.1.10"
run_script intentd "$sha"
[[ "$status" -eq 0 && "$stdout" == "sitter-v0.1.24 sitterVersion=0.1.24" ]] || fail "unmirrored oldest carrier exited $status, printed '$stdout': $stderr"
for mirror in missing empty; do
  reset_stub
  set_sitter
  echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
  echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
  if [[ "$mirror" == missing ]]; then rm "$stub_dir/mirror/sitter-v0.1.24"; else printf 'false\t0\n' >"$stub_dir/mirror/sitter-v0.1.24"; fi
  run_script intentd "$sha"
  [[ "$status" -eq 5 ]] || fail "$mirror sitter mirror exited $status (expected 5): $stderr"
  [[ "$stderr" == "shipped-in: sitter-v0.1.24 carries $sha and its Release sitter run succeeded ($(sitter_run_url 303)), but intent-hq/intentd-releases has no published sitter-v0.1.24 assets for install.sh; the run skips the mirror without INTENTD_RELEASES_TOKEN -- fix that and re-run it" ]] || fail "$mirror sitter mirror message: $stderr"
done
reset_stub
set_sitter
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
GH_STUB_FAIL=5xx GH_STUB_FAIL_ON="api repos/intent-hq/intentd-releases/releases/tags/sitter-v0.1.24" run_script intentd "$sha"
[[ "$status" -eq 4 && -z "$stdout" ]] || fail "transient mirror failure exited $status, printed '$stdout': $stderr"

# intentd main raised the sitter version, but its tag never appeared after
# Release-plz finished on main HEAD (a bump outside a Release PR, or a failed
# tag job): a person must push it. While Release-plz still runs: wait.
for run_state in completed in_progress; do
  reset_stub
  set_sitter
  set_sitter_version 0.1.25
  echo behind >"$intentd_compare/$sha...sitter-v0.1.24"
  set_release_plz_runs "$rp_run_id|7|$intentd_head|$run_state"
  set_release_plz_jobs "$rp_run_id" "Release-plz release|completed|success" "Tag sitter release|completed|success"
  run_script intentd "$sha"
  if [[ "$run_state" == completed ]]; then
    [[ "$status" -eq 5 ]] || fail "missing sitter tag exited $status (expected 5): $stderr"
    [[ "$stderr" == "$sitter_not_carried_line"$'\n'"shipped-in: intentd main $intentd_head has intentd-sitter 0.1.25 but no sitter-v0.1.25 tag after Release-plz finished ($rp_run_url); push the tag as docs/RELEASING.md (Cutting a sitter release) says" ]] || fail "missing sitter tag message: $stderr"
  else
    [[ "$status" -eq 3 && "$stderr" == "$sitter_not_carried_line" ]] || fail "missing sitter tag during Release-plz exited $status: $stderr"
  fi
done

# The main-version probe is best-effort.
reset_stub
set_sitter
rm "$stub_dir/sitter-cargo.toml"
echo behind >"$intentd_compare/$sha...sitter-v0.1.24"
run_script intentd "$sha"
[[ "$status" -eq 3 ]] || fail "unreadable main sitter version exited $status (expected 3): $stderr"
[[ "$stderr" == "$sitter_not_carried_line"$'\n'"shipped-in: sitter tag probe skipped: gh api crates/intentd-sitter/Cargo.toml on intent-hq/intentd main $intentd_head failed: stub: 404 "* ]] || fail "unreadable main sitter version message: $stderr"

# A commit touching the sitter and the daemon needs both lines.
reset_stub
set_sitter
printf 'crates/intentd-sitter/src/main.rs\ncrates/intentd/src/main.rs\n' >"$stub_dir/intentd-files/$sha"
echo ahead >"$intentd_compare/$sha...v0.9.0"
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
run_script intentd "$sha"
[[ "$status" -eq 0 && "$stdout" == "v2.1.0 intentdVersion=0.9.0 sitterVersion=0.1.24" ]] || fail "sitter + daemon commit exited $status, printed '$stdout': $stderr"
echo behind >"$intentd_compare/$sha...sitter-v0.1.24"
run_script intentd "$sha"
[[ "$status" -eq 3 && -z "$stdout" ]] || fail "sitter + daemon commit without a sitter release exited $status, printed '$stdout'"

# Near-miss paths are daemon commits: no sitter lookups.
reset_stub
set_sitter $'scripts/install-release-plz.sh\ncrates/intentd-sitter-proto/src/lib.rs'
echo ahead >"$intentd_compare/$sha...v0.9.0"
run_script intentd "$sha"
[[ "$status" -eq 0 && "$stdout" == "v2.1.0 intentdVersion=0.9.0" ]] || fail "near-miss sitter paths exited $status, printed '$stdout': $stderr"
! grep -q 'sitter' "$temp_dir/gh.log" || fail "a daemon-only commit looked up the sitter"

# An fe pair still needs its fe tag; the sitter-only pair rides along.
reset_stub
set_sitter
echo ahead >"$fe_compare/$fe_sha...v2.3.0"
echo behind >"$fe_compare/$fe_sha...v2.2.0"
echo behind >"$fe_compare/$fe_sha...v2.1.0"
echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
run_script cloudlands-fe "$fe_sha" intentd "$sha"
[[ "$status" -eq 0 && "$stdout" == "v2.3.0 intentdVersion=0.9.0 sitterVersion=0.1.24" ]] || fail "fe + sitter pairs exited $status, printed '$stdout': $stderr"
! grep -q "commits/$fe_sha" "$temp_dir/gh.log" || fail "a cloudlands-fe pair was checked for sitter files"

# Two sitter pairs: both must be carried, and the message names each.
reset_stub
set_sitter
printf 'crates/intentd-sitter/Cargo.toml\n' >"$stub_dir/intentd-files/$sha2"
echo behind >"$intentd_compare/$sha...sitter-v0.1.24"
echo behind >"$intentd_compare/$sha2...sitter-v0.1.24"
run_script intentd "$sha" intentd "$sha2"
[[ "$status" -eq 3 ]] || fail "two uncarried sitter pairs exited $status (expected 3): $stderr"
[[ "$stderr" == "shipped-in: intentd $sha, intentd $sha2 touch the sitter and are not carried by the newest sitter release (sitter-v0.1.24); sitter changes ship only in a sitter-vX.Y.Z release from intentd's release-sitter.yml" ]] || fail "two uncarried sitter pairs message: $stderr"

# Failures: a transient compare, run list or tag list failure exits 4 (not a
# swallowed status), and no sitter tags at all is a hard failure.
for call in "compare/$sha...sitter-v0.1.24" "actions/workflows/release-sitter.yml/runs?event=push&per_page=100" "git/matching-refs/tags/sitter-v" "commits/$sha"; do
  reset_stub
  set_sitter
  echo ahead >"$intentd_compare/$sha...sitter-v0.1.24"
  echo behind >"$intentd_compare/$sha...sitter-v0.1.10"
  GH_STUB_FAIL=5xx GH_STUB_FAIL_ON="api repos/intent-hq/intentd/$call" run_script intentd "$sha"
  [[ "$status" -eq 4 && -z "$stdout" ]] || fail "transient failure on $call exited $status, printed '$stdout': $stderr"
done
reset_stub
set_sitter
printf 'refs/tags/sitter-v0.1.24-rc.1\n' >"$stub_dir/sitter-tags"
run_script intentd "$sha"
[[ "$status" -eq 1 && "$stderr" == "shipped-in: gh api sitter-v tags on intent-hq/intentd returned no sitter-vX.Y.Z tags" ]] || fail "no sitter tags exited $status: $stderr"

# A failed "Tag sitter release" job does not block the daemon line: release-pr
# does not wait on it, so the no-op verdict still stands.
reset_stub
set_pending_intentd failure
set_release_plz_jobs "$rp_run_id" "Release-plz release|completed|success" "Release-plz PR|completed|success" \
  "$(noop_job v0.9.0)|completed|success" "Tag sitter release|completed|failure"
run_script intentd "$sha2"
[[ "$status" -eq 6 ]] || fail "failed sitter tag job blocked the daemon no-op verdict: exit $status: $stderr"

reset_stub
run_script cloudlands-fe "$sha" intentd
[[ "$status" -eq 2 ]] || fail "odd positional count exited $status (expected 2)"
run_script cloudlands-fe "$sha" ios "$sha2"
[[ "$status" -eq 2 ]] || fail "unknown component in second pair exited $status (expected 2)"
run_script cloudlands-fe "$sha" intentd main
[[ "$status" -eq 2 ]] || fail "non-sha ref in second pair exited $status (expected 2)"
run_script ios "$sha"
[[ "$status" -eq 2 ]] || fail "unknown component exited $status (expected 2)"
run_script cloudlands-fe main
[[ "$status" -eq 2 ]] || fail "non-sha ref exited $status (expected 2)"
run_script cloudlands-fe "$sha" --limit 0
[[ "$status" -eq 2 ]] || fail "--limit 0 exited $status (expected 2)"
! grep -q '^release list' "$temp_dir/gh.log" || fail "usage errors reached gh"

echo "shipped-in tests passed under $("$script_bash" -c 'echo "bash $BASH_VERSION"')"
[[ -z "${SHIPPED_IN_TEST_BASH:-}" ]] || exit 0

# Stock macOS /bin/bash is 3.2 (intent-hq/intent#4706). `bash -n` alone
# accepts Bash 4+ builtins and expansions, so reject them by pattern too,
# then rerun the fixtures under a real Bash 3 when one can be found
# (shared lookup in find-bash3.sh; `make bash3` builds one). The
# pattern gate is a best-effort guard for hosts without a Bash 3; the real
# Bash 3 fixture run is the authoritative check. A missing Bash 3 is a skip
# notice by default; set REQUIRE_BASH3 to a non-empty value (CI) to make it
# a failure instead.
bash -n "$script" || fail "shipped-in.sh does not parse"
bash -n "${BASH_SOURCE[0]}" || fail "shipped-in.test.sh does not parse"
bash4_constructs='(^|[^A-Za-z0-9_])(declare|local|typeset)([[:blank:]]+-[A-Za-z]+)*[[:blank:]]+-[A-Za-z]*[An][A-Za-z]*([^A-Za-z]|$)|(^|[^A-Za-z0-9_])(mapfile|readarray|coproc)([^A-Za-z0-9_]|$)|\$\{([A-Za-z_][A-Za-z_0-9]*|[0-9]+|[@*#?!$-])(\[[^]]*\])?(\^\^?|,,?)[^}]*\}|&>>|\|&|;;?&'
# Full-line comments, the pattern itself and the gate_sample table below are
# not scanned.
gate_matches() {
  grep -nE "$bash4_constructs" "$@" | grep -vE '^([^:]*:)?[0-9]+:[[:blank:]]*#' |
    grep -v -F -e 'bash4_constructs' -e 'gate_sample' || true
}
gate_sample() {
  local expected=$1 sample=$2 hit
  hit=$(printf '%s\n' "$sample" | gate_matches)
  case "$expected:${hit:+hit}" in
    hit:hit | miss:) ;;
    *) fail "gate regex $expected sample misclassified: $sample" ;;
  esac
}
gate_sample hit 'declare -A m=()'
gate_sample hit 'local -gA x'
gate_sample hit 'declare -r -A cache=()'
gate_sample hit 'declare -Ar cache=()'
gate_sample hit 'declare -Ax cache=()'
gate_sample hit 'declare -r -Ax cache=()'
gate_sample hit $'declare\t-A m'
gate_sample hit 'typeset -n ref=x'
gate_sample hit 'local -nr ref=x'
gate_sample hit 'typeset -Anr ref=x'
gate_sample hit 'mapfile -t a'
gate_sample hit 'readarray a <f'
gate_sample hit 'coproc x'
gate_sample hit 'echo ${var,,}'
gate_sample hit 'echo ${var^^}'
gate_sample hit 'echo ${var^}'
gate_sample hit 'echo ${1^^}'
gate_sample hit 'echo ${@,,}'
gate_sample hit 'echo ${arr[1],,[a-z]}'
gate_sample hit 'cmd &>> log'
gate_sample hit 'cmd |& tee'
gate_sample hit 'x) y ;;&'
gate_sample hit 'x) y ;&'
gate_sample miss 'local head=$1 status'
gate_sample miss 'declare -a arr'
gate_sample miss 'local -r x=1'
gate_sample miss 'echo ${record%% *}'
gate_sample miss 'echo ${1#--limit=}'
gate_sample miss 'echo ${tags[0]}'
gate_sample miss 'echo ${repo/\//__}'
gate_sample miss 'a || b'
gate_sample miss 'x) y ;;'
gate_sample miss 'echo ${tag##*.}'
gate_sample miss 'cmd 2>&1 >>log'
gate_sample miss '# mapfile is unavailable on Bash 3'
gate_sample miss 'readarray_count=0'
gate_sample miss 'my_coproc=1'
gate_hits=$(gate_matches "$script" "${BASH_SOURCE[0]}")
[[ -z "$gate_hits" ]] || fail "Bash 4+ constructs found (stock macOS bash is 3.2):"$'\n'"$gate_hits"

# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"

if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  : # the fixtures above already ran under Bash 3
elif bash3=$(find_bash3); then
  SHIPPED_IN_TEST_BASH="$bash3" "$bash3" "${BASH_SOURCE[0]}"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint); or unset REQUIRE_BASH3 to skip the real 3.2 run)"
else
  echo "shipped-in tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped, static gate only"
fi
