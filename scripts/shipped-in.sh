#!/usr/bin/env bash
# Print the first intent-hq/cloudlands-releases tag that carries one or more
# merged commits.
#
#   scripts/shipped-in.sh <intentd|cloudlands-fe> <commit-sha> \
#     [<intentd|cloudlands-fe> <commit-sha>]... [--limit N]
#
# Each `<component> <commit-sha>` pair is checked independently; the same
# component may appear more than once with different SHAs.
# cloudlands-fe: a tag carries the commit when the GitHub compare
# `<sha>...<tag>` on intent-hq/cloudlands-fe reports `ahead` or `identical`.
# intentd: each tag's release-manifest.json names the pinned `intentdVersion`;
# the tag carries the commit when `<sha>...v<intentdVersion>` on
# intent-hq/intentd reports `ahead` or `identical`. `behind` and `diverged`
# never count. The newest N releases are scanned (default 10) and the oldest
# tag carrying EVERY pair is printed as `<tag> intentdVersion=<version>`.
# Carriage is monotonic across versioned tags (a commit carried by a tag is
# carried by every newer one), so the scan stops at the newest tag when it
# misses any pair; older tags are only inspected to find the oldest carrier.
# A release that rolls the intentd pin backwards breaks that monotonicity: the
# newest tag misses the intentd commit, so the scan stops there and exits 3
# (rather than printing an older carrying tag) until a newer release carries
# it again. This is deliberate -- the current alpha does not ship the change.
# An intentd commit that touches crates/intentd-sitter/ or scripts/install.*
# ships in the sitter's own release line: it also needs an intentd
# `sitter-vX.Y.Z` tag that carries it, whose Release sitter run succeeded and
# whose intent-hq/intentd-releases mirror has assets, and the output ends with ` sitterVersion=<X.Y.Z>` (the oldest such tag among
# the newest N). A commit touching only those paths is judged on the sitter
# line alone and printed as `sitter-v<X.Y.Z> sitterVersion=<X.Y.Z>`.
#
# Exit codes: 0 = printed a carrying tag; 3 = no scanned release carries every
# pair yet (stdout empty; stderr names the pairs the newest scanned release
# misses); 5 = same, but the release pipeline needs a human: re-run the
# workflow run named on stderr -- the Release sitter run of the newest sitter
# tag carrying a sitter commit failed, or intentd main raised the sitter
# version and no tag followed once Release-plz finished (push it by hand) --,
# intentd's Release-plz run for main HEAD
# failed once, or intentd's Release (cargo-dist) run for the newest tag, which
# carries an uncarried intentd commit, failed and no open Release PR carries
# that commit too (when one does and the failure is neither transient nor
# repeated, exit 3 names it) --, fix intentd when the same
# error failed Release-plz on two or more main commits or the Release run on
# two or more tags (stderr says a re-run will not help and lists open intentd
# PRs that name a failing run, or mention release-plz or cargo-dist and were
# opened since the failures began), or re-run the active Release Alpha run on
# intent-hq/cloudlands-fe when it looks stalled (a job queued longer than
# SHIPPED_IN_STALL_MINUTES, default 30; 0 disables the probe) -- stderr names
# the run, job and queue age; 6 = every uncarried pair is an intentd commit on
# main that release-plz confirmed needs no release (no package changed since
# the tag stderr names), so it rides the next intentd release -- waiting
# changes nothing until another commit lands; 4 =
# transient GitHub failure (rate limit -- including one gh masks as another
# error, detected by a follow-up REST probe --, 5xx, network) -- retry later;
# 2 = usage error; 1 = any other gh/API or manifest failure. gh's own error
# text is appended to the message on 1 and 4. The release-plz, Release and
# stall probes are best-effort: when one fails the script still exits 3 and notes why on
# stderr.

set -euo pipefail

releases_repo=intent-hq/cloudlands-releases
fe_repo=intent-hq/cloudlands-fe
intentd_repo=intent-hq/intentd
# install.sh and the Homebrew formula download the sitter from this public mirror.
sitter_mirror_repo=intent-hq/intentd-releases

usage() {
  echo "Usage: $0 <intentd|cloudlands-fe> <commit-sha> [<intentd|cloudlands-fe> <commit-sha>]... [--limit N]" >&2
  exit 2
}

components=("${1:-}")
shas=("${2:-}")
[[ -n "${components[0]}" && -n "${shas[0]}" ]] || usage
shift 2
limit=10
while (($# > 0)); do
  case "$1" in
    --limit)
      [[ $# -ge 2 && "$2" =~ ^[1-9][0-9]*$ ]] || usage
      limit=$2
      shift 2
      ;;
    --limit=*)
      limit=${1#--limit=}
      [[ "$limit" =~ ^[1-9][0-9]*$ ]] || usage
      shift
      ;;
    -*) usage ;;
    *)
      (($# >= 2)) || usage
      components+=("$1")
      shas+=("$2")
      shift 2
      ;;
  esac
done

pair_count=${#components[@]}
for ((i = 0; i < pair_count; i++)); do
  case "${components[i]}" in
    intentd | cloudlands-fe) ;;
    *) usage ;;
  esac
  [[ "${shas[i]}" =~ ^[0-9a-fA-F]{7,40}$ ]] || usage
done

stall_minutes=${SHIPPED_IN_STALL_MINUTES:-30}
if [[ ! "$stall_minutes" =~ ^[0-9]+$ ]]; then
  echo "shipped-in: SHIPPED_IN_STALL_MINUTES must be a non-negative integer, got '$stall_minutes'" >&2
  exit 2
fi
# Force base 10 so a leading zero ("08") is not read as octal.
stall_minutes=$((10#$stall_minutes))

fail() {
  echo "shipped-in: $*" >&2
  exit 1
}

# gh stderr is captured here so failures can be classified and surfaced; the
# rate-limit probe below keeps its own file so the original text survives.
gh_err=$(mktemp)
probe_err=$(mktemp)
log_file=$(mktemp)
trap 'rm -f "$gh_err" "$probe_err" "$log_file"' EXIT

script_dir=.
[[ "${BASH_SOURCE[0]}" == */* ]] && script_dir=${BASH_SOURCE[0]%/*}
# shellcheck source=scripts/lib/gh-transient.sh
. "$script_dir/lib/gh-transient.sh"
transient_pattern=$gh_transient_pattern

# Report a failed gh call: exit 4 when its stderr looks transient, else 1.
# gh masks some REST 403s: under REST throttling `gh release download` and
# `gh release view` print `release not found` while `gh release list`
# (GraphQL) still lists the tag -- 2026-09-22, workspace frosty-beaver, the
# "Wait for shipped alpha" hook was evicted with exit 1. So a failure that
# does not look transient gets one REST probe on the releases repo (the same
# core quota; `gh api rate_limit` is not gated by it and kept reporting 5000
# remaining during the incident): a probe that itself fails transiently (rate
# limit, 5xx, network) turns it into exit 4 and the message names which; a
# healthy probe, or one failing for any other reason, keeps the original
# message and exit 1.
gh_fail() {
  local detail probe_detail probe_state
  detail=$(<"$gh_err")
  detail=${detail//$'\n'/ }
  if grep -qiE "$transient_pattern" "$gh_err"; then
    echo "shipped-in: $*${detail:+: $detail}" >&2
    exit 4
  fi
  if ! gh api "repos/$releases_repo" >/dev/null 2>"$probe_err" &&
    grep -qiE "$transient_pattern" "$probe_err"; then
    probe_detail=$(<"$probe_err")
    probe_detail=${probe_detail//$'\n'/ }
    if grep -qiE 'rate limit|HTTP 429' "$probe_err"; then
      probe_state="is rate limited"
    else
      probe_state="is unavailable"
    fi
    echo "shipped-in: $*${detail:+: $detail} (GitHub REST API $probe_state: $probe_detail)" >&2
    exit 4
  fi
  echo "shipped-in: $*${detail:+: $detail}" >&2
  exit 1
}

compare_status() {
  local repo=$1 sha=$2 head=$3 status
  status=$(gh api "repos/$repo/compare/$sha...$head" --jq .status 2>"$gh_err") ||
    gh_fail "gh api compare $sha...$head on $repo failed"
  printf '%s\n' "$status"
}

# Stock macOS ships Bash 3.2, which has no associative arrays: caches are
# newline-separated "<key> <value>" records in plain strings.
cache_get() {
  local record
  while IFS= read -r record; do
    if [[ "${record%% *}" == "$2" ]]; then
      printf '%s\n' "${record#* }"
      return 0
    fi
  done <<<"$1"
  return 1
}

manifest_versions=""
manifest_version() {
  local tag=$1 manifest version
  if ! version=$(cache_get "$manifest_versions" "$tag"); then
    manifest=$(gh release download "$tag" --repo "$releases_repo" \
      --pattern release-manifest.json --output - 2>"$gh_err") ||
      gh_fail "gh release download release-manifest.json for $tag on $releases_repo failed"
    version=$(printf '%s\n' "$manifest" |
      python3 -c 'import json, sys; print(json.load(sys.stdin)["intentdVersion"])' 2>/dev/null) ||
      fail "could not read intentdVersion from release-manifest.json for $tag on $releases_repo"
    [[ -n "$version" ]] || fail "release-manifest.json for $tag has an empty intentdVersion"
    manifest_versions+="$tag $version"$'\n'
  fi
  printf '%s\n' "$version"
}

carries() {
  case "$1" in
    ahead | identical) return 0 ;;
    *) return 1 ;;
  esac
}

# The sitter (crates/intentd-sitter, plus the scripts/install.* installers it
# publishes) ships only in its own sitter-vX.Y.Z release, never with the daemon
# pin: intentd#4072's sitter fix was reported shipped in cloudlands-fe v2.423.0
# while installs still ran sitter 0.1.24. An intentd pair whose commit touches
# those paths needs a sitter release (see the sitter block below); one that
# touches only those paths skips the cloudlands-releases scan. Workspace
# dependency bumps (root Cargo.toml / Cargo.lock) also change the sitter binary
# but are not detected, like the "pending" check in docs/RELEASING.md.
sitter_paths='^(crates/intentd-sitter/|scripts/install\.)'
sitter_idx=()
# Space-delimited indexes of the pairs judged on the sitter line alone.
sitter_only=" "
fe_pairs=0
for ((i = 0; i < pair_count; i++)); do
  if [[ "${components[i]}" == intentd ]]; then
    files=$(gh api "repos/$intentd_repo/commits/${shas[i]}" --paginate --jq '.files[].filename' 2>"$gh_err") ||
      gh_fail "gh api commit ${shas[i]} on $intentd_repo failed"
    if grep -qE "$sitter_paths" <<<"$files"; then
      sitter_idx+=("$i")
      if ! grep -qvE "$sitter_paths" <<<"$files"; then
        sitter_only+="$i "
        continue
      fi
    fi
  fi
  fe_pairs=$((fe_pairs + 1))
done

# The distribution repo also carries rolling channel releases (alpha, beta,
# stable) that can sit anywhere in the listing, so over-fetch and take the
# newest $limit versioned tags after filtering.
tags=()
if ((fe_pairs > 0)); then
  release_list=$(
    gh release list --repo "$releases_repo" --limit "$((limit + 10))" --exclude-drafts \
      --json tagName --jq '.[].tagName' 2>"$gh_err"
  ) || gh_fail "gh release list on $releases_repo failed"
  while IFS= read -r tag; do
    tags+=("$tag")
  done < <(grep -E '^v[0-9]+\.[0-9]+\.[0-9]+' <<<"$release_list" | head -n "$limit" || true)
  ((${#tags[@]} > 0)) || fail "gh release list on $releases_repo returned no vX.Y.Z tags"
fi

# A single pair is reported by its sha alone; several pairs by component + sha.
describe_pair() {
  if ((pair_count == 1)); then
    printf '%s\n' "${shas[$1]}"
  else
    printf '%s %s\n' "${components[$1]}" "${shas[$1]}"
  fi
}

has_intentd=0
for ((i = 0; i < pair_count; i++)); do
  [[ "${components[i]}" != intentd || "$sitter_only" == *" $i "* ]] || has_intentd=1
done

# Several tags pin the same intentd version, so intentd compares are cached
# per "<sha>:<version>" -- two intentd pairs never share a status.
intentd_status=""
first_hit=""
newest_uncarried=""
# Indexes of the pairs the newest tag misses, for the release-plz probe.
newest_uncarried_idx=()
for tag in ${tags[@]+"${tags[@]}"}; do
  version=""
  if ((has_intentd)); then
    version=$(manifest_version "$tag")
  fi
  uncarried=""
  uncarried_idx=()
  for ((i = 0; i < pair_count; i++)); do
    [[ "$sitter_only" != *" $i "* ]] || continue
    if [[ "${components[i]}" == intentd ]]; then
      if ! status=$(cache_get "$intentd_status" "${shas[i]}:$version"); then
        status=$(compare_status "$intentd_repo" "${shas[i]}" "v$version")
        intentd_status+="${shas[i]}:$version $status"$'\n'
      fi
    else
      status=$(compare_status "$fe_repo" "${shas[i]}" "$tag")
    fi
    if ! carries "$status"; then
      uncarried+="${uncarried:+, }$(describe_pair "$i")"
      uncarried_idx+=("$i")
    fi
  done
  if [[ -z "$uncarried" ]]; then
    first_hit=$tag
  elif [[ "$tag" == "${tags[0]}" ]]; then
    # No older tag can carry what the newest one misses.
    newest_uncarried=$uncarried
    newest_uncarried_idx=("${uncarried_idx[@]}")
    break
  fi
done

# The exit-3 probes below are best-effort: a failure keeps the plain exit 3
# and names the skipped probe, the reason and gh's text on stderr.
probe_skipped() {
  local probe=$1 detail
  shift
  detail=$(<"$gh_err")
  detail=${detail//$'\n'/ }
  echo "shipped-in: $probe skipped: $*${detail:+: $detail}" >&2
}

# Python prelude reading `gh api .../jobs --paginate` from stdin into `jobs`:
# --paginate emits one JSON object per page, back to back.
jobs_pages_py='
import json, sys
text = sys.stdin.read()
decoder = json.JSONDecoder()
pos, jobs = 0, []
while True:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        break
    page, pos = decoder.raw_decode(text, pos)
    jobs.extend(page.get("jobs", []))
'

# Best-effort stall probe for the exit-3 path: intentd-only changes ride the
# cloudlands-fe Release Alpha run too, so its active run tells "not cut yet"
# apart from "stalled" (a job still queued past the threshold, e.g. a runner
# label nobody serves).
stall_skipped() {
  probe_skipped "Release Alpha stall probe" "$@"
}

release_alpha_stalled() {
  local run run_id run_url jobs stalled age name since
  ((stall_minutes > 0)) || return 0
  run=$(gh run list --repo "$fe_repo" --workflow "Release Alpha" --limit 5 \
    --json databaseId,status,url,displayTitle,createdAt 2>"$gh_err") ||
    { stall_skipped "gh run list on $fe_repo failed"; return 0; }
  # Release Alpha runs share the `cloudlands-release` concurrency group without
  # cancel-in-progress, so a newer run sits fully queued behind the one holding
  # the group for as long as that one takes: only the oldest active run can be
  # stalled. Run-level status is not filtered further -- a run reads `queued`
  # while its jobs are already in progress.
  run=$(printf '%s\n' "$run" | python3 -c '
import json, sys
runs = [run for run in json.load(sys.stdin) if run["status"] != "completed"]
if runs:
    run = min(runs, key=lambda run: run["createdAt"])
    print(run["databaseId"], run["url"])
' 2>"$gh_err") || { stall_skipped "could not read the active Release Alpha runs on $fe_repo"; return 0; }
  [[ -n "$run" ]] || return 0
  read -r run_id run_url <<<"$run"
  # The REST jobs payload carries created_at; `gh run view --json jobs` does
  # not.
  jobs=$(gh api "repos/$fe_repo/actions/runs/$run_id/jobs" --paginate 2>"$gh_err") ||
    { stall_skipped "gh api jobs for Release Alpha run $run_id on $fe_repo failed"; return 0; }
  stalled=$(printf '%s\n' "$jobs" | python3 -c "$jobs_pages_py"'
import datetime
threshold = int(sys.argv[1]) * 60
now = datetime.datetime.now(datetime.timezone.utc)
worst = None
for job in jobs:
    if job.get("status") != "queued" or not job.get("created_at"):
        continue
    created = datetime.datetime.fromisoformat(job["created_at"].replace("Z", "+00:00"))
    age = int((now - created).total_seconds())
    if age > threshold and (worst is None or age > worst[0]):
        worst = (age, job.get("name", ""), job["created_at"])
if worst:
    print("%d\t%s\t%s" % (worst[0] // 60, worst[1], worst[2]))
' "$stall_minutes" 2>"$gh_err") ||
    { stall_skipped "could not read the jobs of Release Alpha run $run_id on $fe_repo"; return 0; }
  [[ -n "$stalled" ]] || return 0
  IFS=$'\t' read -r age name since <<<"$stalled"
  echo "shipped-in: Release Alpha run $run_url stalled: job \"$name\" queued for $age min (since $since)" >&2
  exit 5
}

# Best-effort release-plz probe for the exit-3 path when an intentd pair is
# uncarried. It reads the newest Release-plz push run for intentd main HEAD
# and only judges the uncarried intentd commits that are on main but newer
# than the version released there (crates/intentd/Cargo.toml at HEAD) -- the
# ones only the next intentd release can carry; a tagged commit just waits on
# the fe pin:
#   - a job of that completed run failed, timed out or never started (or the
#     run itself failed): no Release PR or tag comes until someone re-runs it
#     -> exit 5. intentd#2726 waited ~6 h behind such a failure (run
#     40430078531, a crates.io network error). `cancelled` does not count: the
#     pr job's concurrency group cancels a pending job a newer push supersedes;
#   - the run succeeded with its "Release-plz no release needed:
#     v<version>@<tag commit>" job, the proof cloudlands-fe's
#     intentd-release-readiness.mjs trusts: the commits changed no released
#     package and ride the next intentd release that does -> exit 6, once
#     every uncarried pair is such a commit (an fe pair still pending keeps
#     exit 3, plus a note);
#   - otherwise, or with an open release-plz-* Release PR, or when main moved
#     during the probe -> plain exit 3.
# Commit types do not decide this: release-plz releases on package file
# changes, and test-only ranges have shipped (v0.11.22, v0.11.59).
release_plz_skipped() {
  probe_skipped "intentd release-plz probe" "$@"
}

# Repeated-failure probe for a failed Release-plz or Release job: a broken
# manifest or an unpackageable release tag fails the same way on every main
# commit (Release-plz) or tag (Release), so a re-run cannot pass. 2026-11-28: Release-plz PR runs
# 46115097298 .. 46144980847 all failed in cargo package (intentd#3867's
# manifest, then the v0.11.321 baseline tag, fixed by intentd#3888) while this
# script kept asking for a re-run for ~24 h, and two workspaces opened
# duplicate fixes (intentd#3884/#3885 and #3886). The probe reads the last
# error line of the failed job's log and walks older completed runs of the
# same workflow (cancelled ones are superseded and skipped) back to the first
# one that did not fail, failed differently or failed in another job; the same
# error on two or more main SHAs (Release-plz) or tags (Release) is a repeated
# failure. Best-effort: a failure keeps the re-run advice and notes why.
repeat_skipped() {
  probe_skipped "intentd repeated-failure probe" "$@"
}

runner_error_pattern='HTTP response: 5[0-9]{2}|got 5[0-9]{2}|status 5[0-9]{2}|spurious network error|operation was canceled|exceeded the maximum execution time|shutdown signal|lost communication with the server'

# The final error of a job log, as "<comparison key>\t<summary>": the last
# `error:` line with its "Caused by:" lines. Runner timestamps, ANSI colours
# and the runner's exit-code line are dropped; command output quoted in an
# error chain (`cargo package failed: "...\n..."`) is unescaped first, so the
# cargo error inside counts. Temp paths and commit SHAs are not differences,
# nor, across tags (argv[2] == "tag"), the version each tag builds.
final_error_py='
import re, sys
ansi = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
stamp = re.compile(r"^﻿?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z ?")
error = re.compile(r"(?i)##\[error\]|error(\[[a-z0-9]+\])?:")
runner_exit = re.compile(r"##\[error\]Process completed with exit code [0-9]+\.?$")
lines = []
with open(sys.argv[1], encoding="utf-8", errors="replace") as log:
    for line in log:
        line = stamp.sub("", line.rstrip("\r\n")).replace("\\u{1b}", "\x1b")
        lines.extend(ansi.sub("", line).replace("\t", " ").split("\\n"))
last = None
for n, line in enumerate(lines):
    line = line.strip()
    if error.match(line) and not runner_exit.match(line):
        last = n
if last is None:
    sys.exit(0)
found = [lines[last].strip()]
n = last + 1
while n < len(lines) and not lines[n].strip():
    n += 1
if n < len(lines) and lines[n].strip() == "Caused by:":
    for line in lines[n + 1:]:
        if not line[:1].isspace() or not line.strip().strip("\"\x27"):
            break
        found.append(line.strip())
key = re.sub(r"/tmp/[^/\s`\x27\"]+", "/tmp/*", " ".join(found[:5]))
key = re.sub(r"\b[0-9a-f]{40}\b", "<sha>", key)
if sys.argv[2:] == ["tag"]:
    key = re.sub(r"\bv?[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?", "<version>", key)
print("%s\t%s" % (key, " -- ".join(found[:3])[:400]))
'

# Logs carry ANSI colours, which newer gh refuses to print without
# --allow-escape-sequences; older gh does not know the flag.
job_final_error() {
  if ! gh api "repos/$intentd_repo/actions/jobs/$1/logs" --allow-escape-sequences >"$log_file" 2>"$gh_err"; then
    if ! grep -q 'unknown flag' "$gh_err" ||
      ! gh api "repos/$intentd_repo/actions/jobs/$1/logs" >"$log_file" 2>"$gh_err"; then
      repeat_skipped "gh api log of job $1 on $intentd_repo failed"
      return 1
    fi
  fi
  python3 -c "$final_error_py" "$log_file" "$2" 2>"$gh_err" ||
    { repeat_skipped "could not read the log of job $1 on $intentd_repo"; return 1; }
}

# Reads the caller's job, job_id, run_id, run_url, run_number, run_created
# and head (the run's main SHA or tag), plus its arguments: the workflow
# label, its runs listing path, and `sha` or `tag` -- what tells two failures
# apart. Sets repeat_* and succeeds only for a repeated failure.
repeated_failure() {
  local label=$1 runs_path=$2 unit=$3
  local current key runs id sha conclusion url created jobs other_id other seen_shas logs=1 capped=0
  current=$(job_final_error "$job_id" "$unit") || return 1
  [[ -n "$current" ]] || return 1
  IFS=$'\t' read -r key repeat_line <<<"$current"
  # Network, 5xx and runner-level errors (cancellation, timeout, a lost or
  # shut-down runner) repeat by chance; a re-run still helps.
  if grep -qiE "$transient_pattern|$runner_error_pattern" <<<"$key"; then
    failure_transient=1
    return 1
  fi
  runs=$(gh api "repos/$intentd_repo/actions/workflows/$runs_path" 2>"$gh_err") ||
    { repeat_skipped "gh api recent $label runs on $intentd_repo failed"; return 1; }
  runs=$(printf '%s\n' "$runs" | python3 -c '
import json, re, sys
current, unit = int(sys.argv[1]), sys.argv[2]
tag = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
runs = [run for run in json.load(sys.stdin)["workflow_runs"]
        if run["run_number"] < current and run["status"] == "completed"
        and run.get("conclusion") not in ("cancelled", "skipped")
        and (unit == "sha" or tag.match(run.get("head_branch") or ""))]
for run in sorted(runs, key=lambda run: run["run_number"], reverse=True):
    print(run["id"], run["head_sha" if unit == "sha" else "head_branch"], run["conclusion"],
          run["html_url"], run["created_at"])
' "$run_number" "$unit" 2>"$gh_err") ||
    { repeat_skipped "could not read the recent $label runs on $intentd_repo"; return 1; }
  repeat_count=1 repeat_first_url=$run_url repeat_first_sha=$head repeat_ids=$run_id repeat_since=$run_created
  seen_shas=" $head "
  # fd 3 keeps the run list away from the stdin of the commands below.
  while read -r -u 3 id sha conclusion url created; do
    [[ -n "$id" && "$conclusion" == failure ]] || break
    # Past the log budget, older failed runs only move the date fix PRs must
    # be newer than back to the start of the failure streak.
    if ((capped || logs >= 5)); then
      capped=1 repeat_since=$created
      continue
    fi
    jobs=$(gh api "repos/$intentd_repo/actions/runs/$id/jobs?per_page=100" --paginate 2>"$gh_err") ||
      { repeat_skipped "gh api jobs for $label run $id on $intentd_repo failed"; break; }
    other_id=$(printf '%s\n' "$jobs" | python3 -c "$jobs_pages_py"'
for job in jobs:
    if job.get("name") == sys.argv[1] and job.get("conclusion") == "failure":
        print(job.get("id") or "")
        break
' "$job" 2>"$gh_err") ||
      { repeat_skipped "could not read the jobs of $label run $id on $intentd_repo"; break; }
    [[ -n "$other_id" ]] || break
    other=$(job_final_error "$other_id" "$unit") || break
    logs=$((logs + 1))
    [[ -n "$other" && "${other%%$'\t'*}" == "$key" ]] || break
    repeat_first_url=$url repeat_first_sha=$sha repeat_ids+="|$id" repeat_since=$created
    if [[ "$seen_shas" != *" $sha "* ]]; then
      seen_shas+="$sha "
      repeat_count=$((repeat_count + 1))
    fi
  done 3<<<"$runs"
  ((repeat_count >= 2))
}

# Reads repeated_failure's repeat_*; $1 is an ERE (Python syntax) a fix PR
# mentions, $2 names it for the "none found" note.
# Candidate fixes: open PRs naming a failing run, or mentioning the topic
# and opened since the failure streak began (older PRs that mention it in
# passing are not fixes). Release PRs (release-plz-* branches) never count.
report_fix_prs() {
  local topic=$1 topic_name=$2 prs pr
  prs=$(gh api "repos/$intentd_repo/pulls?state=open&per_page=100" --paginate 2>"$gh_err") ||
    { repeat_skipped "gh api open pulls on $intentd_repo failed"; return 0; }
  prs=$(printf '%s\n' "$prs" | python3 -c '
import json, re, sys
text = sys.stdin.read()
decoder = json.JSONDecoder()
pos, prs = 0, []
while True:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        break
    page, pos = decoder.raw_decode(text, pos)
    prs.extend(page)
since, run_ids = sys.argv[1], sys.argv[2].split("|")
mention = re.compile(sys.argv[3], re.I)
for pr in prs:
    if pr["head"]["ref"].startswith("release-plz-"):
        continue
    about = pr["title"] + "\n" + (pr.get("body") or "")
    if any(run_id in about for run_id in run_ids) or (
            mention.search(about) and pr["created_at"] >= since):
        print("#%d %s (%s)" % (pr["number"], pr["title"], pr["html_url"]))
' "$repeat_since" "$repeat_ids" "$topic" 2>"$gh_err") ||
    { repeat_skipped "could not read the open pulls on $intentd_repo"; return 0; }
  if [[ -z "$prs" ]]; then
    echo "shipped-in: no open intentd PR names the failing runs or mentions $topic_name since the failures began" >&2
    return 0
  fi
  echo "shipped-in: open intentd PRs that may fix it -- wait on or help with them instead of asking for a re-run:" >&2
  while IFS= read -r pr; do
    echo "shipped-in:   $pr" >&2
  done <<<"$prs"
}

release_plz_verdict() {
  local intentd_idx=() i head prs run run_id run_url run_state run_conclusion verdict
  local kind detail job job_id manifest version tag_sha status pending="" pending_count=0 pending_fe=0 run_number run_created
  for i in ${newest_uncarried_idx[@]+"${newest_uncarried_idx[@]}"}; do
    if [[ "${components[i]}" == intentd ]]; then
      intentd_idx+=("$i")
    else
      pending_fe=1
    fi
  done
  ((${#intentd_idx[@]} > 0)) || return 0
  head=$(gh api "repos/$intentd_repo/git/ref/heads/main" --jq .object.sha 2>"$gh_err") ||
    { release_plz_skipped "gh api main ref on $intentd_repo failed"; return 0; }
  [[ "$head" =~ ^[0-9a-f]{40}$ ]] ||
    { : >"$gh_err"; release_plz_skipped "unexpected main ref '$head' on $intentd_repo"; return 0; }
  run=$(gh api "repos/$intentd_repo/actions/workflows/release-plz.yml/runs?branch=main&event=push&head_sha=$head&per_page=100" \
    2>"$gh_err") ||
    { release_plz_skipped "gh api Release-plz runs on $intentd_repo failed"; return 0; }
  run=$(printf '%s\n' "$run" | python3 -c '
import json, sys
data = json.load(sys.stdin)
if data["total_count"] > len(data["workflow_runs"]):
    sys.exit("more Release-plz runs for HEAD than one page")
runs = [run for run in data["workflow_runs"] if run["head_sha"] == sys.argv[1]]
if runs:
    run = max(runs, key=lambda run: run["run_number"])
    print(run["id"], run["html_url"], run["status"], run.get("conclusion") or "none", run["run_number"],
          run.get("created_at") or "")
' "$head" 2>"$gh_err") ||
    { release_plz_skipped "could not read the Release-plz runs on $intentd_repo"; return 0; }
  [[ -n "$run" ]] || return 0
  read -r run_id run_url run_state run_conclusion run_number run_created <<<"$run"
  # A run (or re-run attempt) still in flight has no verdict yet.
  [[ "$run_state" == completed ]] || return 0
  verdict=$(gh api "repos/$intentd_repo/actions/runs/$run_id/jobs?per_page=100" --paginate 2>"$gh_err") ||
    { release_plz_skipped "gh api jobs for Release-plz run $run_id on $intentd_repo failed"; return 0; }
  # The jobs endpoint defaults to the run's latest attempt.
  # The "Tag sitter release" job feeds only the sitter line (judged below);
  # release-pr does not wait on it, so its failure neither blocks nor fails
  # the daemon release.
  verdict=$(printf '%s\n' "$verdict" | python3 -c "$jobs_pages_py"'
import re
stuck = ("failure", "timed_out", "startup_failure")
sitter_tag = "Tag sitter release"
for job in jobs:
    if job.get("name") != sitter_tag and job.get("conclusion") in stuck:
        print("failed\t%s\t%s\t%s" % (job["conclusion"], job["name"], job.get("id") or ""))
        sys.exit(0)
conclusion = sys.argv[1]
if conclusion == "failure" and any(job.get("name") == sitter_tag and job.get("conclusion") in stuck for job in jobs):
    conclusion = "success"
if conclusion in stuck:
    print("failed\t%s\tRelease-plz run" % conclusion)
    sys.exit(0)
if conclusion != "success":
    sys.exit(0)
noop = re.compile(r"Release-plz no release needed: v([0-9]+\.[0-9]+\.[0-9]+)@([0-9a-f]{40})")
for job in jobs:
    match = noop.fullmatch(job["name"])
    if match and job.get("conclusion") == "success":
        print("noop\t%s\t%s" % match.groups())
' "$run_conclusion" 2>"$gh_err") ||
    { release_plz_skipped "could not read the jobs of Release-plz run $run_id on $intentd_repo"; return 0; }
  [[ -n "$verdict" ]] || return 0
  IFS=$'\t' read -r kind detail job job_id <<<"$verdict"
  # Every open PR, like the readiness guard: search results can lag or cap.
  prs=$(gh api "repos/$intentd_repo/pulls?state=open&per_page=100" --paginate \
    --jq ".[] | select((.head.ref | startswith(\"release-plz-\")) and .head.repo.full_name == \"$intentd_repo\") | .number" \
    2>"$gh_err") ||
    { release_plz_skipped "gh api open pulls on $intentd_repo failed"; return 0; }
  [[ -z "$prs" ]] || return 0
  manifest=$(gh api "repos/$intentd_repo/contents/crates/intentd/Cargo.toml?ref=$head" \
    -H "Accept: application/vnd.github.raw+json" 2>"$gh_err") ||
    { release_plz_skipped "gh api crates/intentd/Cargo.toml on $intentd_repo main $head failed"; return 0; }
  version=$(printf '%s\n' "$manifest" | python3 -c '
import re, sys
section = None
for line in sys.stdin:
    header = re.match(r"\s*\[([^]]+)\]\s*$", line)
    if header:
        section = header.group(1).strip()
    elif section == "package":
        match = re.match(r"\s*version\s*=\s*\"([0-9]+\.[0-9]+\.[0-9]+)\"\s*$", line)
        if match:
            print(match.group(1))
            break
' 2>"$gh_err") || version=""
  [[ -n "$version" ]] ||
    { : >"$gh_err"; release_plz_skipped "could not read the intentd version on $intentd_repo main $head"; return 0; }
  if [[ "$kind" == noop ]]; then
    # The proof must name the version released at HEAD and its tag commit.
    [[ "$detail" == "$version" ]] || return 0
    tag_sha=$(gh api "repos/$intentd_repo/commits/v$version" --jq .sha 2>"$gh_err") ||
      { release_plz_skipped "gh api commit of v$version on $intentd_repo failed"; return 0; }
    [[ "$tag_sha" == "$job" ]] || return 0
  fi
  for i in "${intentd_idx[@]}"; do
    status=$(gh api "repos/$intentd_repo/compare/${shas[i]}...$head" --jq .status 2>"$gh_err") ||
      { release_plz_skipped "gh api compare ${shas[i]}...$head on $intentd_repo failed"; return 0; }
    carries "$status" || continue
    if ! status=$(gh api "repos/$intentd_repo/compare/${shas[i]}...v$version" --jq .status 2>"$gh_err"); then
      # A release merge whose tag push failed leaves HEAD at a version that
      # has no tag yet: nothing carries the commit.
      if [[ "$kind" == failed ]] && grep -qE 'HTTP 404|Not Found' "$gh_err"; then
        status=missing-tag
      else
        release_plz_skipped "gh api compare ${shas[i]}...v$version on $intentd_repo failed"
        return 0
      fi
    fi
    carries "$status" && continue
    pending+="${pending:+, }${shas[i]}"
    pending_count=$((pending_count + 1))
  done
  [[ -n "$pending" ]] || return 0
  [[ "$kind" == failed || $pending_count -eq ${#intentd_idx[@]} ]] || return 0
  # A verdict for a HEAD that moved meanwhile is stale: the next poll redoes it.
  [[ "$(gh api "repos/$intentd_repo/git/ref/heads/main" --jq .object.sha 2>"$gh_err")" == "$head" ]] || return 0
  if [[ "$kind" == failed ]]; then
    # A timed-out job proves nothing about main; only plain failures repeat.
    if [[ -n "$job_id" && "$detail" == failure ]] &&
      repeated_failure Release-plz "release-plz.yml/runs?branch=main&event=push&per_page=30" sha; then
      echo "shipped-in: the intentd $job job concluded $detail on main $head ($run_url); $pending wait on the next intentd release (after v$version), which cannot start until the failure is fixed" >&2
      echo "shipped-in: repeated failure: the same error ended the $job job on $repeat_count main commits since $repeat_first_sha (first failing run $repeat_first_url): $repeat_line" >&2
      echo "shipped-in: a re-run will not help -- intentd main or its v$version release tag is broken and needs a fix" >&2
      report_fix_prs 'release[-_ ]?plz' release-plz
      exit 5
    fi
    echo "shipped-in: the intentd $job job concluded $detail on main $head ($run_url); $pending wait on the next intentd release (after v$version), which cannot start until someone re-runs it" >&2
    exit 5
  fi
  echo "shipped-in: $pending: no intentd release needed -- release-plz found no package changes on main $head since v$version ($run_url); it ships with the next intentd release that changes a package" >&2
  if ((pending_fe)); then
    echo "shipped-in: still waiting on the cloudlands-fe pair(s)" >&2
    return 0
  fi
  exit 6
}

# Best-effort Release probe for the exit-3 path when an intentd pair is
# uncarried. A release-plz tag is only shipped once intentd's Release
# (cargo-dist, v-release.yml) run for it publishes the GitHub release the fe
# pin follows. It reads the newest Release push run on a vX.Y.Z tag: when it
# completed with conclusion failure, timed_out or startup_failure and its tag
# carries an uncarried intentd commit, nothing ships until someone re-runs it
# -> exit 5 naming the run and its failed job. 2026-11-30: Release run
# 46518618831 for v0.11.328 failed in its plan job on a download error and
# polls answered "not yet" for ~6 h. A run in flight (or being re-run),
# cancelled or passed, a newer tag's run, a tag that does not carry the
# commit, or an older tag whose Release run passed and carries it (the fe pin
# has not caught up yet) -> plain exit 3. A one-off, non-transient failure
# whose commits an open Release PR also carries (release_superseder) -> exit 3
# naming it.
release_run_skipped() {
  probe_skipped "intentd Release probe" "$@"
}

# An open Release PR that carries every pending commit makes a re-run of a
# one-off build failure pointless. 2026-12-04: Release run 47331266031 for
# v0.11.352 failed on a build bug intentd#4085 had already fixed, and the open
# Release PR intentd#4088 (v0.11.353) carried the same commits, yet this script
# asked for a re-run that would fail again on the old code. Only release-plz-*
# PRs on intentd itself count. A newer tag needs no check here: its own Release
# run is the newest run this probe judges. Sets superseder; best-effort: a
# failed lookup notes why and keeps the re-run advice.
superseder_skipped() {
  probe_skipped "intentd superseding-release probe" "$@"
}

release_superseder() {
  local prs number sha url title i status carried
  superseder=""
  prs=$(gh api "repos/$intentd_repo/pulls?state=open&per_page=100" --paginate 2>"$gh_err") ||
    { superseder_skipped "gh api open pulls on $intentd_repo failed"; return 1; }
  prs=$(printf '%s\n' "$prs" | python3 -c '
import json, sys
text = sys.stdin.read()
decoder = json.JSONDecoder()
pos, prs = 0, []
while True:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        break
    page, pos = decoder.raw_decode(text, pos)
    prs.extend(page)
for pr in sorted(prs, key=lambda pr: pr["number"], reverse=True):
    head = pr["head"]
    if head["ref"].startswith("release-plz-") and (head.get("repo") or {}).get("full_name") == sys.argv[1]:
        print("%d\t%s\t%s\t%s" % (pr["number"], head["sha"], pr["html_url"], pr["title"]))
' "$intentd_repo" 2>"$gh_err") ||
    { superseder_skipped "could not read the open pulls on $intentd_repo"; return 1; }
  while IFS=$'\t' read -r -u 3 number sha url title; do
    [[ -n "$number" ]] || continue
    carried=1
    for i in "${pending_idx[@]}"; do
      status=$(gh api "repos/$intentd_repo/compare/${shas[i]}...$sha" --jq .status 2>"$gh_err") ||
        { superseder_skipped "gh api compare ${shas[i]}...$sha on $intentd_repo failed"; return 1; }
      carries "$status" || { carried=0; break; }
    done
    if ((carried)); then
      superseder="the open intentd Release PR #$number \"$title\" ($url)"
      return 0
    fi
  done 3<<<"$prs"
  return 1
}

release_run_verdict() {
  local intentd_idx=() pending_idx=() i runs_path run run_id run_url run_state run_conclusion run_number run_created head published
  local verdict detail job job_id what status pending="" superseder failure_transient=0
  for i in ${newest_uncarried_idx[@]+"${newest_uncarried_idx[@]}"}; do
    [[ "${components[i]}" != intentd ]] || intentd_idx+=("$i")
  done
  ((${#intentd_idx[@]} > 0)) || return 0
  runs_path="v-release.yml/runs?event=push&per_page=30"
  run=$(gh api "repos/$intentd_repo/actions/workflows/$runs_path" 2>"$gh_err") ||
    { release_run_skipped "gh api Release runs on $intentd_repo failed"; return 0; }
  run=$(printf '%s\n' "$run" | python3 -c '
import json, re, sys
tag = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
runs = [run for run in json.load(sys.stdin)["workflow_runs"] if tag.match(run.get("head_branch") or "")]
passed = [run for run in runs if run["status"] == "completed" and run.get("conclusion") == "success"]
if runs:
    run = max(runs, key=lambda run: run["run_number"])
    published = max(passed, key=lambda run: run["run_number"])["head_branch"] if passed else "-"
    print(run["id"], run["html_url"], run["status"], run.get("conclusion") or "none", run["run_number"],
          run.get("created_at") or "-", run["head_branch"], published)
' 2>"$gh_err") ||
    { release_run_skipped "could not read the Release runs on $intentd_repo"; return 0; }
  [[ -n "$run" ]] || return 0
  read -r run_id run_url run_state run_conclusion run_number run_created head published <<<"$run"
  [[ "$run_state" == completed ]] || return 0
  case "$run_conclusion" in
    failure | timed_out | startup_failure) ;;
    *) return 0 ;;
  esac
  for i in "${intentd_idx[@]}"; do
    status=$(gh api "repos/$intentd_repo/compare/${shas[i]}...$head" --jq .status 2>"$gh_err") ||
      { release_run_skipped "gh api compare ${shas[i]}...$head on $intentd_repo failed"; return 0; }
    carries "$status" || continue
    if [[ "$published" != - ]]; then
      status=$(gh api "repos/$intentd_repo/compare/${shas[i]}...$published" --jq .status 2>"$gh_err") ||
        { release_run_skipped "gh api compare ${shas[i]}...$published on $intentd_repo failed"; return 0; }
      ! carries "$status" || continue
    fi
    pending+="${pending:+, }${shas[i]}"
    pending_idx+=("$i")
  done
  [[ -n "$pending" ]] || return 0
  verdict=$(gh api "repos/$intentd_repo/actions/runs/$run_id/jobs?per_page=100" --paginate 2>"$gh_err") ||
    { release_run_skipped "gh api jobs for Release run $run_id on $intentd_repo failed"; return 0; }
  verdict=$(printf '%s\n' "$verdict" | python3 -c "$jobs_pages_py"'
for job in jobs:
    if job.get("conclusion") in ("failure", "timed_out", "startup_failure"):
        print("%s\t%s\t%s" % (job["conclusion"], job["name"], job.get("id") or ""))
        break
' 2>"$gh_err") ||
    { release_run_skipped "could not read the jobs of Release run $run_id on $intentd_repo"; return 0; }
  if [[ -n "$verdict" ]]; then
    IFS=$'\t' read -r detail job job_id <<<"$verdict"
    what="job \"$job\" concluded $detail"
  else
    detail=$run_conclusion job="" job_id=""
    what="the run concluded $detail"
  fi
  if [[ -n "$job_id" && "$detail" == failure ]] && repeated_failure Release "$runs_path" tag; then
    echo "shipped-in: the intentd Release run for $head failed: $what ($run_url); $pending wait on $head, which is not published until the failure is fixed" >&2
    echo "shipped-in: repeated failure: the same error ended the $job job on $repeat_count intentd tags since $repeat_first_sha (first failing run $repeat_first_url): $repeat_line" >&2
    echo "shipped-in: a re-run will not help -- the intentd Release workflow (v-release.yml) is broken and needs a fix" >&2
    report_fix_prs 'cargo[-_ ]?dist|dist-workspace|v-release|release (build|workflow)' "cargo-dist or the Release workflow"
    exit 5
  fi
  # A repeated failure above would break the next release too, and a re-run
  # ships a transient one (network, runner, timeout) sooner than a Release PR
  # waiting to merge; any other one-off is rebuilt by the newer release.
  if [[ "$detail" != timed_out && "$failure_transient" != 1 ]] && release_superseder; then
    echo "shipped-in: the intentd Release run for $head failed: $what ($run_url), but $superseder also carries $pending -- no re-run needed, waiting on that release" >&2
    return 0
  fi
  echo "shipped-in: the intentd Release run for $head failed: $what ($run_url); $pending wait on $head, which is not published until someone re-runs that run" >&2
  exit 5
}

if ((fe_pairs > 0)) && [[ -z "$first_hit" ]]; then
  verb=is
  [[ "$newest_uncarried" != *", "* ]] || verb=are
  echo "shipped-in: $newest_uncarried $verb not carried by the newest ${#tags[@]} release(s) on $releases_repo (newest ${tags[0]})" >&2
  release_plz_verdict
  release_run_verdict
  release_alpha_stalled
  exit 3
fi

# Sitter line: every pair in sitter_idx needs a sitter-vX.Y.Z tag that carries
# it, whose newest Release sitter (release-sitter.yml) run succeeded -- the run
# creates the GitHub release before uploading the archives, refreshing
# sitter-latest and mirroring, so a release object alone is not proof -- AND
# whose public mirror release on $sitter_mirror_repo has assets: the run
# succeeds without INTENTD_RELEASES_TOKEN while skipping that mirror, which is
# what install.sh downloads from. The newest $limit stable sitter tags are scanned newest-first like
# the releases above; the oldest such tag is printed as sitterVersion.
sitter_probe_skipped() {
  probe_skipped "sitter tag probe" "$@"
}

# Best-effort, for a sitter commit no tag carries: intentd main raised the
# sitter version, Release-plz finished on main HEAD, and the tag still does not
# exist -> exit 5. The "Tag sitter release" job only tags Release-PR merges, so
# a version raised by hand (an installer-only change, see docs/RELEASING.md)
# or a failed tag job needs a person.
sitter_tag_probe() {
  local head manifest version run run_url run_state
  head=$(gh api "repos/$intentd_repo/git/ref/heads/main" --jq .object.sha 2>"$gh_err") ||
    { sitter_probe_skipped "gh api main ref on $intentd_repo failed"; return 0; }
  manifest=$(gh api "repos/$intentd_repo/contents/crates/intentd-sitter/Cargo.toml?ref=$head" \
    -H "Accept: application/vnd.github.raw+json" 2>"$gh_err") ||
    { sitter_probe_skipped "gh api crates/intentd-sitter/Cargo.toml on $intentd_repo main $head failed"; return 0; }
  version=$(printf '%s\n' "$manifest" | python3 -c '
import re, sys
section = None
for line in sys.stdin:
    header = re.match(r"\s*\[([^]]+)\]\s*$", line)
    if header:
        section = header.group(1).strip()
    elif section == "package":
        match = re.match(r"\s*version\s*=\s*\"([0-9]+\.[0-9]+\.[0-9]+)\"\s*$", line)
        if match:
            print(match.group(1))
            break
' 2>"$gh_err") || version=""
  [[ -n "$version" ]] ||
    { : >"$gh_err"; sitter_probe_skipped "could not read the intentd-sitter version on $intentd_repo main $head"; return 0; }
  ! grep -qx "refs/tags/sitter-v$version" <<<"$sitter_refs" || return 0
  run=$(gh api "repos/$intentd_repo/actions/workflows/release-plz.yml/runs?branch=main&event=push&head_sha=$head&per_page=100" \
    2>"$gh_err") ||
    { sitter_probe_skipped "gh api Release-plz runs on $intentd_repo failed"; return 0; }
  run=$(printf '%s\n' "$run" | python3 -c '
import json, sys
runs = [run for run in json.load(sys.stdin)["workflow_runs"] if run["head_sha"] == sys.argv[1]]
if runs:
    run = max(runs, key=lambda run: run["run_number"])
    print(run["status"], run["html_url"])
' "$head" 2>"$gh_err") ||
    { sitter_probe_skipped "could not read the Release-plz runs on $intentd_repo"; return 0; }
  read -r run_state run_url <<<"$run"
  [[ "$run_state" == completed ]] || return 0
  echo "shipped-in: intentd main $head has intentd-sitter $version but no sitter-v$version tag after Release-plz finished ($run_url); push the tag as docs/RELEASING.md (Cutting a sitter release) says" >&2
  exit 5
}

sitter_hit=""
if ((${#sitter_idx[@]} > 0)); then
  sitter_refs=$(gh api "repos/$intentd_repo/git/matching-refs/tags/sitter-v" --paginate --jq '.[].ref' 2>"$gh_err") ||
    gh_fail "gh api sitter-v tags on $intentd_repo failed"
  sitter_sorted=$(printf '%s\n' "$sitter_refs" | python3 -c '
import re, sys
tags = [m.group(1) for m in (re.fullmatch(r"refs/tags/(sitter-v[0-9]+\.[0-9]+\.[0-9]+)", line.strip())
                             for line in sys.stdin) if m]
tags.sort(key=lambda tag: tuple(int(n) for n in tag[len("sitter-v"):].split(".")), reverse=True)
print("\n".join(tags[:int(sys.argv[1])]))
' "$limit") || fail "could not read the sitter-v tags on $intentd_repo"
  sitter_tags=()
  while IFS= read -r tag; do
    [[ -z "$tag" ]] || sitter_tags+=("$tag")
  done <<<"$sitter_sorted"
  ((${#sitter_tags[@]} > 0)) || fail "gh api sitter-v tags on $intentd_repo returned no sitter-vX.Y.Z tags"
  sitter_carriers=()
  for tag in "${sitter_tags[@]}"; do
    uncarried=""
    for i in "${sitter_idx[@]}"; do
      status=$(compare_status "$intentd_repo" "${shas[i]}" "$tag")
      carries "$status" || uncarried+="${uncarried:+, }$(describe_pair "$i")"
    done
    [[ -z "$uncarried" ]] || break
    sitter_carriers+=("$tag")
  done
  if ((${#sitter_carriers[@]} == 0)); then
    verb="touches the sitter and is"
    [[ "$uncarried" != *", "* ]] || verb="touch the sitter and are"
    echo "shipped-in: $uncarried $verb not carried by the newest sitter release (${sitter_tags[0]}); sitter changes ship only in a sitter-vX.Y.Z release from intentd's release-sitter.yml" >&2
    sitter_tag_probe
    exit 3
  fi
  sitter_runs=$(gh api "repos/$intentd_repo/actions/workflows/release-sitter.yml/runs?event=push&per_page=100" 2>"$gh_err") ||
    gh_fail "gh api Release sitter runs on $intentd_repo failed"
  # "<tag> <status> <conclusion> <url>" for each tag's newest run.
  sitter_runs=$(printf '%s\n' "$sitter_runs" | python3 -c '
import json, sys
latest = {}
for run in json.load(sys.stdin)["workflow_runs"]:
    tag = run.get("head_branch") or ""
    if tag and (tag not in latest or run["run_number"] > latest[tag]["run_number"]):
        latest[tag] = run
for tag, run in latest.items():
    print(tag, run["status"], run.get("conclusion") or "none", run["html_url"])
') || fail "could not read the Release sitter runs on $intentd_repo"
  for ((j = ${#sitter_carriers[@]} - 1; j >= 0; j--)); do
    tag=${sitter_carriers[j]}
    run=$(cache_get "$sitter_runs" "$tag") || continue
    [[ "$run" == "completed success "* ]] || continue
    if mirror=$(gh api "repos/$sitter_mirror_repo/releases/tags/$tag" --jq '[.draft, (.assets | length)] | @tsv' 2>"$gh_err"); then
      [[ "$mirror" != false$'\t'0 && "$mirror" == false$'\t'* ]] || continue
    elif grep -qE 'HTTP 404|Not Found' "$gh_err"; then
      continue
    else
      gh_fail "gh api release $tag on $sitter_mirror_repo failed"
    fi
    sitter_hit=$tag
    break
  done
  if [[ -z "$sitter_hit" ]]; then
    pending=""
    for i in "${sitter_idx[@]}"; do
      pending+="${pending:+, }$(describe_pair "$i")"
    done
    tag=${sitter_carriers[0]}
    run=$(cache_get "$sitter_runs" "$tag") || run="none none none"
    read -r run_state run_conclusion run_url <<<"$run"
    if [[ "$run_state" == completed ]]; then
      case "$run_conclusion" in
        failure | timed_out | startup_failure)
          echo "shipped-in: $tag carries $pending, but its Release sitter run concluded $run_conclusion ($run_url); re-run it to publish the sitter" >&2
          exit 5
          ;;
        success)
          echo "shipped-in: $tag carries $pending and its Release sitter run succeeded ($run_url), but $sitter_mirror_repo has no published $tag assets for install.sh; the run skips the mirror without INTENTD_RELEASES_TOKEN -- fix that and re-run it" >&2
          exit 5
          ;;
      esac
    fi
    echo "shipped-in: $tag carries $pending, but its Release sitter run has not published it yet" >&2
    exit 3
  fi
fi

if ((fe_pairs > 0)); then
  hit_version=$(manifest_version "$first_hit")
  printf '%s intentdVersion=%s%s\n' "$first_hit" "$hit_version" "${sitter_hit:+ sitterVersion=${sitter_hit#sitter-v}}"
else
  printf '%s sitterVersion=%s\n' "$sitter_hit" "${sitter_hit#sitter-v}"
fi
