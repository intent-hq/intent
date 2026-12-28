#!/usr/bin/env bash
# Optional local compiler caching and shared sccache server health guard.
#
# Modes:
#   with-sccache.sh [--cwd DIR] [--] <command> [args...]
#       Opt into sccache when SCCACHE_WEBDAV_ENDPOINT is configured (never
#       downloading tools or overriding an explicit RUSTC_WRAPPER, and honoring
#       INTENT_SCCACHE_DISABLED from intentd's scripts/setup-sccache.py).
#       Whenever sccache is active (via env or Cargo config), ensure the shared
#       sccache daemon runs with a durable host temp dir rather than a
#       per-worktree TMPDIR, and restart it if an existing daemon points at a
#       deleted/unwritable temp dir or fails a quick rustc/clippy-driver health
#       probe (e.g. a stale cached clippy-driver wrapper path). Then exec
#       the command with the caller's original TMPDIR/TEMP/TMP untouched.
#   with-sccache.sh --ensure-server [--cwd DIR]
#       Run only the active-sccache detection and server health guard without
#       changing RUSTC_WRAPPER or exec'ing a command.
#
# Must parse and run under Bash 3.2 (stock macOS).
set -euo pipefail

ensure_only=0
probe_cwd=$PWD
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ensure-server)
      ensure_only=1
      shift
      ;;
    --cwd)
      if [[ $# -lt 2 ]]; then
        echo "[with-sccache] --cwd requires a directory argument" >&2
        exit 2
      fi
      probe_cwd=$2
      shift 2
      ;;
    --)
      shift
      break
      ;;
    *)
      break
      ;;
  esac
done

if [[ $ensure_only -eq 0 && -z ${RUSTC_WRAPPER+x} && -z ${INTENT_SCCACHE_DISABLED:-} && -n ${SCCACHE_WEBDAV_ENDPOINT:-} ]] &&
  command -v sccache >/dev/null 2>&1; then
  export RUSTC_WRAPPER=sccache SCCACHE_GHA_ENABLED=false CARGO_INCREMENTAL=0 \
    CMAKE_C_COMPILER_LAUNCHER=sccache CMAKE_CXX_COMPILER_LAUNCHER=sccache
fi

is_sccache_name() {
  local base=${1##*/}
  base=${base##*\\}
  case "$base" in
    sccache | sccache.exe) return 0 ;;
    *) return 1 ;;
  esac
}

trim_ws() {
  local s=$1
  while :; do
    case "$s" in
      [[:space:]]*) s=${s#?} ;;
      *) break ;;
    esac
  done
  while :; do
    case "$s" in
      *[[:space:]]) s=${s%?} ;;
      *) break ;;
    esac
  done
  printf '%s' "$s"
}

read_cargo_config_wrapper() {
  local file=$1 line section="" trimmed key val first=1 bom
  bom=$(printf '\357\273\277')
  while IFS= read -r line || [[ -n $line ]]; do
    line=${line%$'\r'}
    if [[ $first -eq 1 ]]; then
      line=${line#"$bom"}
      first=0
    fi
    trimmed=$(trim_ws "$line")
    case "$trimmed" in
      '' | '#'*) continue ;;
      '[['*)
        section=""
        continue
        ;;
      '['*']'*)
        section=${trimmed#\[}
        section=${section%%\]*}
        section=$(trim_ws "$section")
        continue
        ;;
    esac
    key=""
    val=""
    if [[ $section == "build" ]]; then
      case "$trimmed" in
        rustc-wrapper[[:space:]]*=* | rustc-wrapper=*)
          key=1
          val=${trimmed#*=}
          ;;
      esac
    elif [[ -z $section ]]; then
      case "$trimmed" in
        build.rustc-wrapper[[:space:]]*=* | build.rustc-wrapper=*)
          key=1
          val=${trimmed#*=}
          ;;
      esac
    fi
    if [[ -n $key ]]; then
      val=$(trim_ws "$val")
      case "$val" in
        '"'*)
          val=${val#\"}
          val=${val%%\"*}
          printf '%s' "$val"
          return 0
          ;;
        "'"*)
          val=${val#\'}
          val=${val%%\'*}
          printf '%s' "$val"
          return 0
          ;;
      esac
    fi
  done <"$file"
  return 1
}

cargo_config_rustc_wrapper() {
  local dir=$1 cfg found cargo_home
  if [[ -d $dir ]]; then
    dir=$(cd "$dir" 2>/dev/null && pwd -P) || dir=$1
  fi
  while [[ -n $dir ]]; do
    cfg=""
    if [[ -f "$dir/.cargo/config" ]]; then
      cfg="$dir/.cargo/config"
    elif [[ -f "$dir/.cargo/config.toml" ]]; then
      cfg="$dir/.cargo/config.toml"
    fi
    if [[ -n $cfg ]]; then
      if found=$(read_cargo_config_wrapper "$cfg"); then
        printf '%s' "$found"
        return 0
      fi
    fi
    if [[ $dir == "/" ]]; then
      break
    fi
    case "$dir" in
      */*) dir=${dir%/*}; [[ -n $dir ]] || dir="/" ;;
      *) break ;;
    esac
  done

  if [[ -n ${CARGO_HOME:-} ]]; then
    case "$CARGO_HOME" in
      /*) cargo_home=$CARGO_HOME ;;
      *) cargo_home="$1/$CARGO_HOME" ;;
    esac
  elif [[ -n ${HOME:-} ]]; then
    cargo_home="$HOME/.cargo"
  else
    return 1
  fi

  cfg=""
  if [[ -f "$cargo_home/config" ]]; then
    cfg="$cargo_home/config"
  elif [[ -f "$cargo_home/config.toml" ]]; then
    cfg="$cargo_home/config.toml"
  fi
  if [[ -n $cfg ]]; then
    if found=$(read_cargo_config_wrapper "$cfg"); then
      printf '%s' "$found"
      return 0
    fi
  fi
  return 1
}

resolve_active_sccache() {
  local wrapper="" base=""
  if [[ -n ${INTENT_SCCACHE_DISABLED:-} ]]; then
    return 1
  fi

  if [[ -n ${RUSTC_WRAPPER+x} ]]; then
    if [[ -z $RUSTC_WRAPPER ]]; then
      return 1
    fi
    base=${RUSTC_WRAPPER##*/}
    if [[ $base == "rustc-parallel.sh" ]]; then
      wrapper=${INTENT_PARALLEL_INNER_WRAPPER:-}
    else
      wrapper=$RUSTC_WRAPPER
    fi
  elif [[ -n ${CARGO_BUILD_RUSTC_WRAPPER+x} ]]; then
    wrapper=$CARGO_BUILD_RUSTC_WRAPPER
  else
    wrapper=$(cargo_config_rustc_wrapper "$probe_cwd" || true)
    if [[ -z $wrapper ]]; then
      if is_sccache_name "${CMAKE_C_COMPILER_LAUNCHER:-}"; then
        wrapper=$CMAKE_C_COMPILER_LAUNCHER
      elif is_sccache_name "${CMAKE_CXX_COMPILER_LAUNCHER:-}"; then
        wrapper=$CMAKE_CXX_COMPILER_LAUNCHER
      fi
    fi
  fi

  if [[ -z $wrapper ]] || ! is_sccache_name "$wrapper"; then
    return 1
  fi
  command -v "$wrapper" 2>/dev/null
}

resolve_host_tmpdir() {
  local candidate=""
  if [[ -n ${INTENT_SCCACHE_TMPDIR:-} ]]; then
    candidate=$INTENT_SCCACHE_TMPDIR
    if [[ ! -d $candidate ]] && command -v python3 >/dev/null 2>&1; then
      python3 -S -c 'import os, sys; os.makedirs(sys.argv[1], exist_ok=True)' "$candidate" 2>/dev/null || true
    fi
    if [[ -d $candidate && -w $candidate ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  fi
  if [[ -d /tmp && -w /tmp ]]; then
    printf '/tmp'
    return 0
  fi
  if [[ -n ${XDG_RUNTIME_DIR:-} && -d $XDG_RUNTIME_DIR && -w $XDG_RUNTIME_DIR ]]; then
    printf '%s' "$XDG_RUNTIME_DIR"
    return 0
  fi
  if [[ -n ${HOME:-} ]]; then
    candidate="$HOME/.cache/intent/sccache-tmp"
    if [[ ! -d $candidate ]] && command -v python3 >/dev/null 2>&1; then
      python3 -S -c 'import os, sys; os.makedirs(sys.argv[1], exist_ok=True)' "$candidate" 2>/dev/null || true
    fi
    if [[ -d $candidate && -w $candidate ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  fi
  return 1
}

ensure_sccache_server() {
  local sccache_bin=$1 host_tmp
  host_tmp=$(resolve_host_tmpdir) || return 0

  if command -v python3 >/dev/null 2>&1; then
    python3 -S -B - "$sccache_bin" "$host_tmp" "$probe_cwd" <<'PY' || true
import contextlib
import hashlib
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:
    fcntl = None

sccache_bin = sys.argv[1]
host_tmp = sys.argv[2]
probe_cwd = sys.argv[3] if len(sys.argv) > 3 else ""
uds = os.environ.get("SCCACHE_SERVER_UDS", "").strip()
port_str = os.environ.get("SCCACHE_SERVER_PORT", "").strip() or "4226"


@contextlib.contextmanager
def endpoint_lock():
    if fcntl is None:
        yield True
        return
    uid = os.getuid() if hasattr(os, "getuid") else 0
    lock_dir = os.path.join(host_tmp, f".intent-sccache-locks-{uid}")
    fd = None
    timed_out = False
    try:
        os.makedirs(lock_dir, mode=0o700, exist_ok=True)
        st = os.lstat(lock_dir)
        if not stat.S_ISDIR(st.st_mode) or (hasattr(os, "getuid") and st.st_uid != uid):
            yield True
            return
        endpoint_id = f"uds:{os.path.realpath(uds)}" if uds else f"tcp:{port_str}"
        digest = hashlib.sha256(endpoint_id.encode("utf-8")).hexdigest()[:16]
        lock_path = os.path.join(lock_dir, f"{digest}.lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + 20.0
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    fd = None
                    timed_out = True
                    break
                time.sleep(0.05)
    except OSError:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            fd = None
    try:
        yield not timed_out
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def is_listening():
    if uds:
        if not hasattr(socket, "AF_UNIX"):
            return False
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            sock.connect(uds)
            return True
        except OSError:
            return False
        finally:
            sock.close()
    try:
        port = int(port_str)
    except ValueError:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def server_env():
    env = dict(os.environ)
    env["TMPDIR"] = host_tmp
    env["TMP"] = host_tmp
    env["TEMP"] = host_tmp
    return env


def start_server():
    try:
        res = subprocess.run(
            [sccache_bin, "--start-server"],
            env=server_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def stop_server(stale_pids):
    try:
        subprocess.run(
            [sccache_bin, "--stop-server"],
            env=server_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if not is_listening():
            return
        time.sleep(0.05)
    for pid in stale_pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    if stale_pids:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if not is_listening():
                return
            time.sleep(0.05)


def check_dir_usable(path):
    return os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK)


def endpoint_matches(penv):
    if penv.get("SCCACHE_START_SERVER") != "1":
        return False
    p_uds = penv.get("SCCACHE_SERVER_UDS", "").strip()
    if uds:
        return p_uds == uds
    if p_uds:
        return False
    p_port = penv.get("SCCACHE_SERVER_PORT", "").strip() or "4226"
    return p_port == port_str


def inspect_proc_env():
    uid = os.getuid() if hasattr(os, "getuid") else None
    matched = []
    if os.path.isdir("/proc"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            proc_dir = f"/proc/{entry}"
            try:
                if uid is not None and os.stat(proc_dir).st_uid != uid:
                    continue
                raw = open(f"{proc_dir}/environ", "rb").read()
            except OSError:
                continue
            penv = {}
            for chunk in raw.split(b"\0"):
                if b"=" in chunk:
                    k, v = chunk.split(b"=", 1)
                    penv[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
            if endpoint_matches(penv):
                matched.append((int(entry), penv))
    elif sys.platform == "darwin" and uid is not None:
        ps = shutil.which("ps") or ("/bin/ps" if os.path.isfile("/bin/ps") else None)
        if ps:
            try:
                listing = subprocess.run(
                    [ps, "-u", str(uid), "-o", "pid=,comm="],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=3,
                    check=False,
                )
                candidates = []
                for line in listing.stdout.splitlines():
                    parts = line.strip().split(None, 1)
                    if len(parts) == 2 and parts[0].isdigit() and os.path.basename(parts[1]) == "sccache":
                        candidates.append(int(parts[0]))
                for pid in candidates:
                    eww = subprocess.run(
                        [ps, "eww", "-p", str(pid), "-o", "command="],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=3,
                        check=False,
                    )
                    text = eww.stdout.strip()
                    if "SCCACHE_START_SERVER=1" not in text:
                        continue
                    penv = {"SCCACHE_START_SERVER": "1"}
                    for key in ("SCCACHE_SERVER_UDS", "SCCACHE_SERVER_PORT", "TMPDIR", "TEMP", "TMP"):
                        m = re.search(rf"(?:^|\s){key}=(.*?)(?=\s+[A-Za-z_][A-Za-z0-9_]*=|\s*$)", text)
                        if m:
                            penv[key] = m.group(1)
                    if endpoint_matches(penv):
                        matched.append((pid, penv))
            except (OSError, subprocess.SubprocessError):
                pass

    if not matched:
        return "unknown", "", []

    pids = [pid for pid, _ in matched]
    for _, penv in matched:
        dirs = [penv.get("TMPDIR") or "/tmp"]
        for key in ("TEMP", "TMP"):
            val = penv.get(key)
            if val:
                dirs.append(val)
        for path in dirs:
            if not check_dir_usable(path):
                return "stale", f"temp dir missing or unwritable: {path}", pids
    return "healthy", "", pids


def stats_ok():
    try:
        res = subprocess.run(
            [sccache_bin, "--show-stats"],
            env=server_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _sibling_rustup(binary_path):
    if not binary_path:
        return None
    parent = os.path.dirname(os.path.abspath(binary_path))
    for name in ("rustup", "rustup.exe"):
        candidate = os.path.join(parent, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _probe_base_env():
    env = server_env()
    env.pop("RUSTC_WRAPPER", None)
    env.pop("RUSTC_WORKSPACE_WRAPPER", None)
    env.pop("CLIPPY_ARGS", None)
    env["CARGO_INCREMENTAL"] = "0"
    env["RUSTUP_AUTO_INSTALL"] = "0"
    return env


def resolve_clippy_driver(probe_env, probe_run_cwd):
    clippy_bin = shutil.which("clippy-driver")
    rustc_bin = shutil.which("rustc")
    clippy_rustup = _sibling_rustup(clippy_bin)
    if clippy_bin and not clippy_rustup:
        return os.path.realpath(clippy_bin)

    rustup_bin = clippy_rustup or _sibling_rustup(rustc_bin)
    if rustup_bin:
        try:
            res = subprocess.run(
                [rustup_bin, "which", "clippy-driver"],
                cwd=probe_run_cwd,
                env=probe_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
                check=False,
            )
            resolved = (res.stdout or "").strip()
            if res.returncode == 0 and resolved and os.path.isfile(resolved) and os.access(resolved, os.X_OK):
                return os.path.realpath(resolved)
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    if rustc_bin:
        sibling = os.path.join(os.path.dirname(os.path.realpath(rustc_bin)), "clippy-driver")
        if os.path.isfile(sibling) and os.access(sibling, os.X_OK):
            return os.path.realpath(sibling)
    return None


def _probe_compiler(compiler_bin, crate_name, label, probe_env, probe_run_cwd):
    try:
        with tempfile.TemporaryDirectory(prefix="intent-sccache-probe-", dir=host_tmp) as work:
            src = os.path.join(work, "probe.rs")
            open(src, "w", encoding="utf-8").close()
            res = subprocess.run(
                [
                    sccache_bin,
                    compiler_bin,
                    "--crate-name",
                    crate_name,
                    "--crate-type=lib",
                    "--emit=dep-info,metadata",
                    src,
                    "--out-dir",
                    work,
                ],
                cwd=probe_run_cwd,
                env=probe_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=15,
                check=False,
            )
            if res.returncode == 0:
                return True, ""
            err = res.stderr or ""
            if res.returncode == 254 or "sccache:" in err or "Failed to create temp dir" in err:
                return False, f"{label} health probe failed"
            return True, ""
    except subprocess.TimeoutExpired:
        return False, f"{label} health probe timed out"
    except OSError:
        return True, ""


def probe_compile_health(*, include_rustc):
    probe_env = _probe_base_env()
    probe_run_cwd = probe_cwd if probe_cwd and os.path.isdir(probe_cwd) else None
    if include_rustc:
        rustc = shutil.which("rustc")
        if rustc:
            ok, reason = _probe_compiler(
                rustc, "intent_sccache_probe", "rustc", probe_env, probe_run_cwd
            )
            if not ok:
                return False, reason
    clippy_driver = resolve_clippy_driver(probe_env, probe_run_cwd)
    if clippy_driver:
        ok, reason = _probe_compiler(
            clippy_driver, "intent_sccache_clippy_probe", "clippy-driver", probe_env, probe_run_cwd
        )
        if not ok:
            return False, reason
    return True, ""


def restart(reason, pids):
    sys.stderr.write(f"[with-sccache] restarting sccache server ({reason})\n")
    sys.stderr.flush()
    stop_server(pids)
    start_server()


with endpoint_lock() as lock_ok:
    if not lock_ok:
        sys.exit(0)
    if not is_listening():
        if start_server() or not is_listening():
            sys.exit(0)

    status, reason, pids = inspect_proc_env()
    if not stats_ok():
        restart("server did not answer --show-stats", pids)
        sys.exit(0)

    if os.environ.get("INTENT_SCCACHE_FORCE_PROBE") == "1":
        status = "unknown"

    if status == "stale":
        restart(reason, pids)
    else:
        ok, probe_reason = probe_compile_health(include_rustc=(status == "unknown"))
        if not ok:
            restart(probe_reason, pids)
PY
  else
    TMPDIR="$host_tmp" TMP="$host_tmp" TEMP="$host_tmp" \
      "$sccache_bin" --start-server >/dev/null 2>&1 || true
  fi
}

if active_sccache=$(resolve_active_sccache); then
  ensure_sccache_server "$active_sccache"
fi

if [[ $ensure_only -eq 1 ]]; then
  exit 0
fi

if [[ $# -eq 0 ]]; then
  echo "[with-sccache] usage: with-sccache.sh [--ensure-server] [--cwd DIR] [--] <command> [args...]" >&2
  exit 2
fi

exec "$@"
