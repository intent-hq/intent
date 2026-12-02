// Environment for Node children spawned by the scripts/*.test.mjs suites.
//
// Hosts with APM auto-instrumentation set NODE_OPTIONS (preloading a tracer)
// and DD_* variables; the tracer then writes its startup banner to the child's
// stderr, which breaks exact-stderr assertions. Keys are deleted rather than set
// to undefined because child_process stringifies undefined env values. Hosts
// that inject through /etc/ld.so.preload load the tracer regardless of the
// environment, so the tracer is also told to stay off explicitly.

export function cleanNodeEnv(overrides = {}) {
  const env = { ...process.env };
  delete env.NODE_OPTIONS;
  for (const key of Object.keys(env)) {
    if (key.startsWith('DD_')) delete env[key];
  }
  env.DD_TRACE_ENABLED = 'false';
  env.DD_TRACE_STARTUP_LOGS = 'false';
  return { ...env, ...overrides };
}

// The JS form of scripts/make_fixture_env.py, with the same allow-list
// (scripts/test_make_fixture_env.py checks they agree): the environment for
// suites that run make on the monorepo Makefile, so a setting the caller
// exported cannot steer the recipes under test (intent#10413). `forward` names
// caller settings passed on purpose; overrides win and can set any name.
// Unlike fixture_env it also sets the DD_TRACE_* opt-outs above (overridable).
export const MAKE_FIXTURE_ENV_ALLOWED = Object.freeze([
  'PATH', 'HOME', 'TMPDIR', 'LANG', 'LANGUAGE',
  'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL',
  'LD_LIBRARY_PATH', 'DYLD_LIBRARY_PATH',
]);
export const MAKE_FIXTURE_ENV_ALLOWED_PREFIXES = Object.freeze(['LC_']);

export function makeFixtureEnv(overrides = {}, { forward = [], base = process.env } = {}) {
  const env = {};
  for (const [key, value] of Object.entries(base)) {
    if (value === undefined) continue;
    if (MAKE_FIXTURE_ENV_ALLOWED.includes(key) || MAKE_FIXTURE_ENV_ALLOWED_PREFIXES.some((p) => key.startsWith(p)) || forward.includes(key)) {
      env[key] = value;
    }
  }
  env.DD_TRACE_ENABLED = 'false';
  env.DD_TRACE_STARTUP_LOGS = 'false';
  return { ...env, ...overrides };
}
