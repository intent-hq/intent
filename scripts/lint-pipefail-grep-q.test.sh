#!/usr/bin/env bash
#
# Self-test for scripts/lint-pipefail-grep-q.sh. Copies the lint into a temp
# repo skeleton, writes fixture scripts covering true positives, true negatives,
# non-pipefail scripts, multiline pipelines, quoting, heredocs, and option
# parsing, and verifies Bash 3.2 parity when available.

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script=$repo_root/scripts/lint-pipefail-grep-q.sh
temp_dir=$(mktemp -d)
trap 'rm -rf "$temp_dir"' EXIT

script_bash=${LINT_PIPEFAIL_GREP_Q_TEST_BASH:-$BASH}
transcript=${LINT_PIPEFAIL_GREP_Q_TEST_TRANSCRIPT:-$temp_dir/transcript}
: >"$transcript"

fail() {
  echo "lint-pipefail-grep-q test failed: $*" >&2
  exit 1
}

run_check() {
  local status=0
  check_output=$(cd "$temp_dir" && "$script_bash" scripts/lint-pipefail-grep-q.sh "$@" 2>&1) || status=$?
  printf 'exit %s\n%s\n' "$status" "$check_output" >>"$transcript"
  return "$status"
}

mkdir -p "$temp_dir/scripts/lib" "$temp_dir/infra/sccache"
cp "$script" "$temp_dir/scripts/lint-pipefail-grep-q.sh"

# Fixture builder: records exact `path:line` refs for expected findings (`site`)
# and expected non-findings (`clean`).
fixture_rel=
fixture_lines=0
site_names=()
site_refs=()
clean_names=()
clean_refs=()

begin_fixture() {
  fixture_rel=$1
  mkdir -p "$temp_dir/$(dirname "$fixture_rel")"
  : >"$temp_dir/$fixture_rel"
  fixture_lines=0
}

emit() {
  printf '%s\n' "$1" >>"$temp_dir/$fixture_rel"
  fixture_lines=$((fixture_lines + 1))
}

site() {
  emit "$2"
  site_names+=("$1")
  site_refs+=("$fixture_rel:$fixture_lines")
}

clean() {
  emit "$2"
  clean_names+=("$1")
  clean_refs+=("$fixture_rel:$fixture_lines")
}

# ---- 1. Pipefail script: true positives and true negatives -------------------

begin_fixture scripts/cases.test.sh
emit '#!/usr/bin/env bash'
emit 'set -euo pipefail'
emit ''
site 'printf | grep -q' 'printf "%s\n" "$out" | grep -q foo'
site 'negated printf | grep -qF' '! printf "%s\n" "$out" | grep -qF -- "$1"'
site 'echo | grep -Eq' 'echo "$out" | grep -Eq "^bar"'
site 'separate -F -q' 'echo "$out" | grep -F -q foo'
site 'option -q after pattern' 'echo "$out" | grep -e foo -q'
site 'long --quiet' 'echo "$out" | grep --quiet foo'
site 'long --silent' 'echo "$out" | grep --silent foo'
site 'egrep -q' 'echo "$out" | egrep -q "a|b"'
site 'fgrep -q' 'echo "$out" | fgrep -q "lit"'
site 'full path /usr/bin/grep -q' 'echo "$out" | /usr/bin/grep -q foo'
site 'env prefix LC_ALL=C grep -q' 'echo "$out" | LC_ALL=C grep -q foo'
site 'command grep -q' 'echo "$out" | command grep -q foo'
site 'multi-stage pipeline into grep -q' 'monorepo_human | tail -n1 | grep -q "^Repo"'
site 'if pipeline into grep -q' 'if lsblk "$dev" | grep -q .; then echo mounted; fi'
site 'subshell after pipe' 'echo "$out" | (grep -q foo)'
site 'brace group after pipe' 'echo "$out" | { grep -q foo; }'
site 'command substitution with piped grep -q' 'x=$(echo "$out" | grep -q foo)'
site 'double-quoted command substitution with piped grep -q' 'echo "res=$(echo "$out" | grep -q foo)"'
site 'stderr pipe | and & into grep -q' 'cmd |''& grep -q foo'
emit 'grep -A1 "^Repo" "$f" '\\
site 'continuation line starting with | grep -q' '  | grep -q "^ *hint"'
emit 'echo "$out" |'
site 'line after trailing |' '  grep -q foo'
emit 'echo "$out" |'
emit '  # comment between | and grep'
site 'line after trailing | and comment' '  grep -q foo'
site 'multiline grep with -q on continuation line' 'echo "$out" | grep '\\
emit '  -q foo'
emit ''
clean 'here-string grep -q' 'grep -qF -- "$1" <<<"$out"'
clean 'negated here-string grep -q' '! grep -qF -- "$1" <<<"$out"'
clean 'file argument grep -q' 'grep -q "^ok" "$file"'
clean 'logical OR || grep -q (not a pipe)' 'if grep -qxF "$a" <<<"$out" || grep -q "^B" <<<"$out"; then :; fi'
clean 'pipe inside regex quotes' 'grep -qE "foo|bar" <<<"$out"'
clean 'pipe inside single quotes before grep' 'grep -q "| tee " <<<"$step_block"'
clean 'piped grep -q inside double quotes' 'echo "printf x | grep -q foo"'
clean 'piped grep -q inside single quotes' "echo 'printf x | grep -q foo'"
clean 'commented piped grep -q' '# printf "%s\n" "$out" | grep -q foo'
clean 'trailing comment with piped grep -q' 'grep -q foo "$file" # echo "$x" | grep -q foo'
clean 'piped grep -c before -eq' '[[ $(printf "%s\n" "$out" | grep -c "^ok ") -eq 1 ]]'
clean 'piped grep -E without -q' 'printf "%s\n" "$out" | grep -E "^ok"'
clean 'piped grep -v without -q' 'printf "%s\n" "$out" | grep -v "^#"'
clean 'piped grep searching for literal -q after --' 'printf "%s\n" "$out" | grep -F -- -q'
clean 'piped grep with -e -q pattern' 'printf "%s\n" "$out" | grep -e -q'
clean 'piped grep with attached -eq pattern' 'printf "%s\n" "$out" | grep -eq'
clean 'piped non-grep command with -q' 'printf "%s\n" "$out" | mygrep -q foo'
clean 'case pattern alternation before grep -q' 'case "$x" in a|b) grep -q foo "$file" ;; esac'
clean 'unpaired double quote in single quotes inside $()' 'echo "$(tr -d '\''"'\'')"'
site 'finding after unpaired quote inside $() still caught' 'echo "$out" | grep -q after_subshell'
emit "cat <<'EOF'"
clean 'heredoc body is data, not executed by outer pipefail' 'printf "%s\n" "$out" | grep -q inside_heredoc'
emit 'EOF'
emit "cat <<-INDENT"
clean 'tab-stripped heredoc body is ignored' $'\techo "$out" | grep -q inside_tab_heredoc'
emit $'\tINDENT'
emit 'x=$(( 1 << 2 ))'
site 'arithmetic << does not open a heredoc' 'echo "$out" | grep -q after_arith'

# ---- 2. Function defined before `set -o pipefail` ----------------------------

begin_fixture scripts/late-pipefail.sh
emit '#!/usr/bin/env bash'
emit 'helper() {'
site 'function defined above set -o pipefail' '  printf "%s\n" "$1" | grep -q ok'
emit '}'
emit 'set -o pipefail'

# ---- 3. `set -opipefail` compact form & infra/ scan --------------------------

begin_fixture infra/sccache/check.sh
emit '#!/usr/bin/env bash'
emit 'set -e -opipefail'
site 'infra script with set -opipefail' 'lsblk "$dev" | grep -qx linux_raid_member'

# ---- 4. Non-pipefail scripts must be ignored ---------------------------------

begin_fixture scripts/no-pipefail.sh
emit '#!/usr/bin/env bash'
emit 'set -eu'
emit '# set -euo pipefail'
emit 'set +o pipefail'
emit 'echo "set -euo pipefail"'
emit "cat <<'SH'"
emit 'set -euo pipefail'
emit 'SH'
clean 'piped grep -q in non-pipefail script' 'rustup component list --installed | grep -q "^rustfmt-"'

# ---- 5. Self-test file itself is skipped during default repo scan ------------

begin_fixture scripts/lint-pipefail-grep-q.test.sh
emit '#!/usr/bin/env bash'
emit 'set -euo pipefail'
clean 'self-test skipped on default scan' 'echo x | grep -q x'

# ---- Run default repo scan and assert exact findings -------------------------

if run_check; then
  fail "expected findings on fixture repo, got exit 0"
fi

for ((i = 0; i < ${#site_refs[@]}; i++)); do
  grep -qF "${site_refs[i]}: error:" <<<"$check_output" ||
    fail "missed '${site_names[i]}' (${site_refs[i]}); output was:"$'\n'"$check_output"
done

for ((i = 0; i < ${#clean_refs[@]}; i++)); do
  if grep -qF "${clean_refs[i]}:" <<<"$check_output"; then
    fail "false positive on '${clean_names[i]}' (${clean_refs[i]}); output was:"$'\n'"$check_output"
  fi
done

actual_count=$(grep -c ': error: piped `grep -q`' <<<"$check_output")
[[ "$actual_count" -eq "${#site_refs[@]}" ]] ||
  fail "expected ${#site_refs[@]} findings, got $actual_count:"$'\n'"$check_output"

# ---- Explicit file argument scans even files named like self-test ------------

if run_check scripts/lint-pipefail-grep-q.test.sh; then
  fail "explicit file argument should not skip self-test filename"
fi
grep -qF "scripts/lint-pipefail-grep-q.test.sh:3: error:" <<<"$check_output" ||
  fail "explicit file argument did not report line 3:"$'\n'"$check_output"

# ---- Clean script passes with exit 0 and empty output ------------------------

if ! run_check scripts/no-pipefail.sh; then
  fail "non-pipefail script failed:"$'\n'"$check_output"
fi
[[ -z "$check_output" ]] || fail "clean check printed unexpected output: $check_output"

# ---- Missing file argument exits 2 -------------------------------------------

missing_status=0
run_check scripts/does-not-exist.sh || missing_status=$?
[[ "$missing_status" -eq 2 ]] || fail "missing file exited $missing_status, expected 2"

echo "lint-pipefail-grep-q tests passed under $("$script_bash" -c 'echo "bash $BASH_VERSION"') (${#site_refs[@]} positive, ${#clean_refs[@]} negative)"
[[ -z "${LINT_PIPEFAIL_GREP_Q_TEST_BASH:-}" ]] || exit 0

# ---- Bash 3.2 compatibility gate & parity check ------------------------------

bash -n "$script" || fail "lint-pipefail-grep-q.sh does not parse"
bash -n "${BASH_SOURCE[0]}" || fail "lint-pipefail-grep-q.test.sh does not parse"
bash4_constructs='(^|[^A-Za-z0-9_])(declare|local|typeset)([[:blank:]]+-[A-Za-z]+)*[[:blank:]]+-[A-Za-z]*[An][A-Za-z]*([^A-Za-z]|$)|(^|[^A-Za-z0-9_])(mapfile|readarray|coproc)([^A-Za-z0-9_]|$)|\$\{([A-Za-z_][A-Za-z_0-9]*|[0-9]+|[@*#?!$-])(\[[^]]*\])?(\^\^?|,,?)[^}]*\}|&>>|\|&|;;?&'
gate_matches() {
  local file
  for file in "$@"; do
    sed "/<<'AWK'/,/^AWK\$/s/.*//" "$file" | grep -nE "$bash4_constructs" | sed "s|^|$file:|" || true
  done | grep -vE '^([^:]*:)?[0-9]+:[[:blank:]]*#' | grep -v -F 'bash4_constructs' || true
}
gate_hits=$(gate_matches "$script" "${BASH_SOURCE[0]}")
[[ -z "$gate_hits" ]] || fail "Bash 4+ constructs found (stock macOS bash is 3.2):"$'\n'"$gate_hits"

# shellcheck source=scripts/find-bash3.sh
source "$repo_root/scripts/find-bash3.sh"

if [[ "${BASH_VERSINFO[0]}" -eq 3 ]]; then
  :
elif bash3=$(find_bash3); then
  bash3_transcript=$temp_dir/bash3-transcript
  LINT_PIPEFAIL_GREP_Q_TEST_BASH="$bash3" LINT_PIPEFAIL_GREP_Q_TEST_TRANSCRIPT="$bash3_transcript" \
    "$bash3" "${BASH_SOURCE[0]}"
  cmp -s "$transcript" "$bash3_transcript" ||
    fail "lint-pipefail-grep-q.sh output differs between bash $BASH_VERSION and $bash3:"$'\n'"$(diff "$transcript" "$bash3_transcript" || true)"
  echo "lint-pipefail-grep-q.sh output is identical under bash $BASH_VERSION and $bash3"
elif [[ -n "${REQUIRE_BASH3:-}" ]]; then
  fail "no Bash 3 interpreter found and REQUIRE_BASH3 is set ($(bash3_missing_hint); or unset REQUIRE_BASH3 to skip the real 3.2 run)"
else
  echo "lint-pipefail-grep-q tests: no Bash 3 interpreter found ($(bash3_missing_hint)); real 3.2 run skipped, static gate only"
fi
