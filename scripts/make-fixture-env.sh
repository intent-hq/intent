# shellcheck shell=bash
# The shell form of scripts/make_fixture_env.py, with the same allow-list
# (scripts/test_make_fixture_env.py checks they agree): the environment for
# suites that run make on a copy of the monorepo Makefile, so a setting the
# caller exported cannot steer the recipes under test (intent#10413). Source
# it, then either run one command:
#   make_fixture_env [--forward NAME]... [--] [NAME=VALUE]... COMMAND [ARG]...
# or, first thing in a suite, rerun the whole suite once in that environment:
#   make_fixture_env_reexec [--forward NAME]... -- "${BASH_SOURCE[0]}" "$@"
# --forward passes one more caller setting on purpose (a suite knob).
# Must parse and run under Bash 3.2 (stock macOS).

make_fixture_env_names="PATH HOME TMPDIR LANG LANGUAGE GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL LD_LIBRARY_PATH DYLD_LIBRARY_PATH"

# Sets make_fixture_env_args to NAME=VALUE for each allowed or forwarded name
# that is set, and make_fixture_env_shift to the number of option arguments.
make_fixture_env_collect() {
  local names=$make_fixture_env_names name
  make_fixture_env_args=()
  make_fixture_env_shift=0
  while [ "${1-}" = --forward ]; do
    names="$names $2"
    shift 2
    make_fixture_env_shift=$((make_fixture_env_shift + 2))
  done
  if [ "${1-}" = -- ]; then
    make_fixture_env_shift=$((make_fixture_env_shift + 1))
  fi
  for name in $names ${!LC_@}; do
    if [ -n "${!name+set}" ]; then
      make_fixture_env_args+=("$name=${!name}")
    fi
  done
}

make_fixture_env() {
  make_fixture_env_collect "$@"
  shift "$make_fixture_env_shift"
  env -i ${make_fixture_env_args[@]+"${make_fixture_env_args[@]}"} "$@"
}

make_fixture_env_reexec() {
  if [ "${MAKE_FIXTURE_ENV_CLEAN-}" = 1 ]; then
    return 0
  fi
  make_fixture_env_collect "$@"
  shift "$make_fixture_env_shift"
  exec env -i ${make_fixture_env_args[@]+"${make_fixture_env_args[@]}"} MAKE_FIXTURE_ENV_CLEAN=1 "$BASH" "$@"
}
