#!/usr/bin/env bash
#
# Lint for `| grep -q` (and `--quiet` / `--silent`) in shell scripts that
# enable `pipefail`.
#
# Under `set -o pipefail`, piping into `grep -q` is a latent flake (or silent
# false negative inside `if ...`): `grep -q` exits as soon as it finds a match,
# closing its stdin pipe. If the upstream writer has not finished writing, it
# receives SIGPIPE (exit 141) and `pipefail` fails the pipeline even though the
# expected text matched (e.g. run 50329594105 on intent#11738).
#
# Fix: capture the output into a variable or file and pass it without a pipe
# (`grep -q ... <<<"$output"` or `grep -q ... "$file"`).
#
# Usage:
#   scripts/lint-pipefail-grep-q.sh              # scan repo shell scripts
#   scripts/lint-pipefail-grep-q.sh <file>...    # scan specific files
#
# Pure Bash (3.2 compatible) + POSIX awk; requires no submodules.

set -euo pipefail
export LC_ALL=C

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
self_test=scripts/lint-pipefail-grep-q.test.sh

if [ "$#" -gt 0 ]; then
  case "$1" in
    -h|--help)
      printf 'usage: %s [file...]\n' "$0"
      exit 0
      ;;
  esac
  files=("$@")
else
  cd "$repo_root"
  files=()
  for f in scripts/*.sh scripts/lib/*.sh infra/*/*.sh; do
    [ -f "$f" ] || continue
    [ "$f" = "$self_test" ] && continue
    files+=("$f")
  done
  if [ "${#files[@]}" -eq 0 ]; then
    printf 'error: no shell scripts found under %s\n' "$repo_root" >&2
    exit 1
  fi
fi

read -r -d '' scan_awk <<'AWK' || true
function trim(s) {
  sub(/^[ \t]+/, "", s)
  sub(/[ \t]+$/, "", s)
  return s
}

function is_grep_cmd(word) {
  return word == "grep" || word == "egrep" || word == "fgrep" ||
         word ~ /\/(e|f)?grep$/
}

function is_grep_long_arg_opt(word) {
  return word == "--regexp" || word == "--file" || word == "--max-count" ||
         word == "--after-context" || word == "--before-context" ||
         word == "--context" || word == "--devices" ||
         word == "--directories" || word == "--label" ||
         word == "--binary-files" || word == "--exclude" ||
         word == "--exclude-from" || word == "--exclude-dir" ||
         word == "--include"
}

function record_finding() {
  if (grep_reported) return
  grep_reported = 1
  n_findings++
  find_line[n_findings] = grep_line
  find_text[n_findings] = grep_text
}

function reset_cmd(keep_pipe) {
  in_piped_grep = 0
  grep_end_opts = 0
  grep_skip_arg = 0
  grep_reported = 0
  in_set = 0
  set_expect_opt = 0
  redir_arg = 0
  cmd_pos = 1
  if (!keep_pipe) after_pipe = 0
}

function handle_word(word, lineno, raw_line,   k, ch, wlen) {
  if (expect_hd_delim) {
    if (word != "") {
      hd_n++
      hd_delim[hd_n] = word
      hd_strip[hd_n] = pending_hd_strip
    }
    expect_hd_delim = 0
    pending_hd_strip = 0
    return
  }

  if (redir_arg) {
    redir_arg = 0
    return
  }

  if (cmd_pos) {
    if (word == "{" || word == "!" || word == "if" || word == "elif" ||
        word == "then" || word == "else" || word == "do" ||
        word == "while" || word == "until") {
      if (word != "{") after_pipe = 0
      cmd_pos = 1
      return
    }
    if (word ~ /^[A-Za-z_][A-Za-z0-9_]*=/ ||
        word == "command" || word == "builtin" || word == "exec" ||
        word == "time") {
      cmd_pos = 1
      return
    }
    if (is_grep_cmd(word)) {
      if (after_pipe) {
        in_piped_grep = 1
        grep_line = lineno
        grep_text = trim(raw_line)
        grep_end_opts = 0
        grep_skip_arg = 0
        grep_reported = 0
      }
      cmd_pos = 0
      after_pipe = 0
      return
    }
    if (word == "set") {
      in_set = 1
      set_expect_opt = 0
      cmd_pos = 0
      after_pipe = 0
      return
    }
    cmd_pos = 0
    after_pipe = 0
    return
  }

  if (in_set) {
    if (set_expect_opt) {
      if (word == "pipefail") has_pipefail = 1
      set_expect_opt = 0
    } else if (word == "--") {
      in_set = 0
    } else if (word ~ /^-[A-Za-z]*opipefail$/) {
      has_pipefail = 1
    } else if (word ~ /^-[A-Za-z]*o$/) {
      set_expect_opt = 1
    }
    return
  }

  if (in_piped_grep) {
    if (grep_end_opts) return
    if (grep_skip_arg) {
      grep_skip_arg = 0
      return
    }
    if (word == "--") {
      grep_end_opts = 1
      return
    }
    if (word == "--quiet" || word == "--silent") {
      record_finding()
      return
    }
    if (substr(word, 1, 2) == "--") {
      if (is_grep_long_arg_opt(word)) grep_skip_arg = 1
      return
    }
    if (substr(word, 1, 1) == "-" && length(word) > 1) {
      wlen = length(word)
      for (k = 2; k <= wlen; k++) {
        ch = substr(word, k, 1)
        if (ch == "q") {
          record_finding()
          return
        }
        if (ch == "e" || ch == "f" || ch == "m" ||
            ch == "A" || ch == "B" || ch == "C" ||
            ch == "d" || ch == "D") {
          if (k == wlen) grep_skip_arg = 1
          return
        }
      }
    }
  }
}

function flush_word(lineno, raw_line) {
  if (has_word) {
    handle_word(cur_word, lineno, raw_line)
    cur_word = ""
    has_word = 0
  }
}

FNR == 1 {
  has_pipefail = 0
  n_findings = 0
  in_sq = 0
  in_dq = 0
  in_ansi_sq = 0
  hd_n = 0
  hd_at = 1
  expect_hd_delim = 0
  pending_hd_strip = 0
  pd = 0
  na = 0
  dq_sp = 0
  split("", arith)
  split("", dq_pd)
  cur_word = ""
  has_word = 0
  reset_cmd(0)
}

{
  if (hd_at <= hd_n) {
    term = $0
    if (hd_strip[hd_at]) sub(/^\t+/, "", term)
    if (term == hd_delim[hd_at]) hd_at++
    if (hd_at > hd_n) { hd_n = 0; hd_at = 1 }
    next
  }

  line = $0
  len = length(line)
  line_cont = 0
  saw_code = 0
  i = 1

  while (i <= len) {
    c = substr(line, i, 1)

    if (in_sq) {
      has_word = 1
      if (c == "'") in_sq = 0
      else cur_word = cur_word c
      i++
      continue
    }

    if (in_ansi_sq) {
      has_word = 1
      if (c == "\\" && i < len) {
        cur_word = cur_word substr(line, i + 1, 1)
        i += 2
        continue
      }
      if (c == "'") in_ansi_sq = 0
      else cur_word = cur_word c
      i++
      continue
    }

    if (in_dq) {
      has_word = 1
      if (c == "\\") {
        if (i == len) {
          line_cont = 1
          i++
          break
        }
        cur_word = cur_word substr(line, i + 1, 1)
        i += 2
        continue
      }
      if (c == "$" && i < len && substr(line, i + 1, 1) == "(") {
        dq_sp++
        dq_pd[dq_sp] = pd
        in_dq = 0
        pd++
        arith[pd] = 0
        if (i + 2 <= len && substr(line, i + 2, 1) == "(") {
          pd++
          arith[pd - 1] = 1; na++
          arith[pd] = 1; na++
          i += 3
        } else {
          flush_word(FNR, line)
          reset_cmd(0)
          i += 2
        }
        continue
      }
      if (c == "\"") in_dq = 0
      else cur_word = cur_word c
      i++
      continue
    }

    if (c == " " || c == "\t") {
      flush_word(FNR, line)
      i++
      continue
    }

    if (c == "#" && !has_word) {
      break
    }

    saw_code = 1

    if (c == "\\") {
      if (i == len) {
        line_cont = 1
        i++
        break
      }
      has_word = 1
      cur_word = cur_word substr(line, i + 1, 1)
      i += 2
      continue
    }

    if (c == "$" && i < len && substr(line, i + 1, 1) == "'") {
      in_ansi_sq = 1
      has_word = 1
      i += 2
      continue
    }

    if (c == "$" && i < len && substr(line, i + 1, 1) == "(") {
      flush_word(FNR, line)
      pd++
      arith[pd] = 0
      if (i + 2 <= len && substr(line, i + 2, 1) == "(") {
        pd++
        arith[pd - 1] = 1; na++
        arith[pd] = 1; na++
        i += 3
      } else {
        reset_cmd(0)
        i += 2
      }
      continue
    }

    if (c == "'") {
      in_sq = 1
      has_word = 1
      i++
      continue
    }

    if (c == "\"") {
      in_dq = 1
      has_word = 1
      i++
      continue
    }

    if (c == "|") {
      flush_word(FNR, line)
      if (i < len && substr(line, i + 1, 1) == "|") {
        reset_cmd(0)
        i += 2
      } else if (i < len && substr(line, i + 1, 1) == "&") {
        reset_cmd(0)
        after_pipe = 1
        i += 2
      } else {
        reset_cmd(0)
        after_pipe = 1
        i++
      }
      continue
    }

    if (c == "&") {
      flush_word(FNR, line)
      if (i < len && substr(line, i + 1, 1) == "&") {
        reset_cmd(0)
        i += 2
      } else if (i < len && substr(line, i + 1, 1) == ">") {
        redir_arg = 1
        i += 2
        if (i <= len && substr(line, i, 1) == ">") i++
      } else {
        reset_cmd(0)
        i++
      }
      continue
    }

    if (c == ";") {
      flush_word(FNR, line)
      reset_cmd(0)
      if (i < len && substr(line, i + 1, 1) == ";") i += 2
      else i++
      continue
    }

    if (c == "(") {
      flush_word(FNR, line)
      pd++
      arith[pd] = 0
      if (i < len && substr(line, i + 1, 1) == "(") {
        pd++
        arith[pd - 1] = 1; na++
        arith[pd] = 1; na++
        i += 2
      } else {
        # Preserve after_pipe for `cmd | (grep -q ...)`.
        reset_cmd(after_pipe)
        i++
      }
      continue
    }

    if (c == ")") {
      flush_word(FNR, line)
      if (pd > 0) {
        if (arith[pd]) na--
        pd--
      }
      reset_cmd(0)
      if (dq_sp > 0 && pd == dq_pd[dq_sp]) {
        dq_sp--
        in_dq = 1
        has_word = 1
      }
      i++
      continue
    }

    if (c == "<") {
      flush_word(FNR, line)
      if (i + 2 <= len && substr(line, i + 1, 2) == "<<") {
        redir_arg = 1
        i += 3
      } else if (i < len && substr(line, i + 1, 1) == "<") {
        if (na > 0) {
          i += 2
        } else {
          i += 2
          pending_hd_strip = 0
          if (i <= len && substr(line, i, 1) == "-") {
            pending_hd_strip = 1
            i++
          }
          expect_hd_delim = 1
        }
      } else if (i < len && substr(line, i + 1, 1) == "(") {
        pd++
        arith[pd] = 0
        reset_cmd(0)
        i += 2
      } else if (i < len && (substr(line, i + 1, 1) == "&" || substr(line, i + 1, 1) == ">")) {
        redir_arg = 1
        i += 2
      } else {
        redir_arg = 1
        i++
      }
      continue
    }

    if (c == ">") {
      flush_word(FNR, line)
      if (i < len && substr(line, i + 1, 1) == "(") {
        pd++
        arith[pd] = 0
        reset_cmd(0)
        i += 2
      } else if (i < len && (substr(line, i + 1, 1) == ">" || substr(line, i + 1, 1) == "&" || substr(line, i + 1, 1) == "|")) {
        redir_arg = 1
        i += 2
      } else {
        redir_arg = 1
        i++
      }
      continue
    }

    has_word = 1
    cur_word = cur_word c
    i++
  }

  if (!in_sq && !in_dq && !in_ansi_sq) {
    if (!line_cont) {
      flush_word(FNR, line)
      if (after_pipe) {
        # A trailing `|` / `|&` (or a blank/comment line after one) continues the pipeline.
      } else if (saw_code) {
        reset_cmd(0)
      }
    }
  }
}

END {
  if (has_pipefail) {
    for (k = 1; k <= n_findings; k++) {
      printf "%d:%s\n", find_line[k], find_text[k]
    }
  }
}
AWK

failed=0
for file in "${files[@]}"; do
  if [ ! -f "$file" ]; then
    printf '%s: error: file not found\n' "$file" >&2
    exit 2
  fi
  findings=$(awk "$scan_awk" "$file")
  if [ -n "$findings" ]; then
    failed=1
    while IFS= read -r record; do
      [ -n "$record" ] || continue
      lineno=${record%%:*}
      text=${record#*:}
      printf '%s:%s: error: piped `grep -q` in a `pipefail` script can fail with SIGPIPE when grep exits on the first match: %s\n' \
        "$file" "$lineno" "$text" >&2
      printf '  fix: capture the command output first and feed grep without a pipe (e.g. `grep -q ... <<<"$out"` or a file).\n' >&2
    done <<<"$findings"
  fi
done

exit "$failed"
