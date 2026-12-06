import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { makeFixtureEnv } from './test-env.mjs';

const repoRoot = fileURLToPath(new URL('../', import.meta.url));
const script = path.join(repoRoot, 'scripts/check-app-guide.mjs');
const GUIDE = 'crates/intent-services/resources/assistant-app-guide.md';
const BINDING = 'crates/intent-acp/src/mcp_server/bindings/app/ui.rs';
const CATALOG = 'crates/intent-acp/resources/app-ui-targets.json';
const FRONTEND = 'src/shared/app-ui-targets.ts';

const VALID_GUIDE = [
  '# Assistant App Guide',
  '<!-- Sources: packages/intentd/crates/x/a.rs; packages/cloudlands-fe/src/one.ts. -->',
  'Change theme in `/settings?tab=display#theme`.',
  '',
].join('\n');

const GIT_ENV = makeFixtureEnv({
  GIT_AUTHOR_NAME: 'test',
  GIT_AUTHOR_EMAIL: 'test@example.com',
  GIT_COMMITTER_NAME: 'test',
  GIT_COMMITTER_EMAIL: 'test@example.com',
  GIT_CONFIG_GLOBAL: '/dev/null',
  GIT_CONFIG_NOSYSTEM: '1',
});

function makeFixture(t, { guide = VALID_GUIDE } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'check-app-guide-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const run = (cwd, ...args) =>
    execFileSync('git', args, { cwd, env: GIT_ENV, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  const init = (dir) => {
    mkdirSync(dir, { recursive: true });
    run(dir, 'init', '-q', '-b', 'main');
    run(dir, 'config', 'commit.gpgsign', 'false');
  };
  const write = (dir, rel, text) => {
    mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    writeFileSync(path.join(dir, rel), text);
  };
  const commit = (dir, files, message = 'snapshot') => {
    for (const [rel, text] of files) write(dir, rel, text);
    run(dir, 'add', '-A');
    run(dir, 'commit', '-q', '--allow-empty', '-m', message);
    return run(dir, 'rev-parse', 'HEAD');
  };

  init(root);
  const intentd = path.join(root, 'packages/intentd');
  const fe = path.join(root, 'packages/cloudlands-fe');
  init(intentd);
  init(fe);

  const intentdPin = commit(intentd, [
    [BINDING, readFileSync(path.join(repoRoot, 'packages/intentd', BINDING), 'utf8')],
    [CATALOG, readFileSync(path.join(repoRoot, 'packages/intentd', CATALOG), 'utf8')],
    [GUIDE, guide],
    ['crates/x/a.rs', 'pub fn a() {}\n'],
  ], 'base intentd');
  run(intentd, 'update-ref', 'refs/remotes/origin/main', intentdPin);

  const fePin = commit(fe, [
    [FRONTEND, readFileSync(path.join(repoRoot, 'packages/cloudlands-fe', FRONTEND), 'utf8')],
    ['src/one.ts', 'export const one = 1;\n'],
  ], 'base fe');
  run(fe, 'update-ref', 'refs/remotes/origin/main', fePin);

  run(root, 'update-index', '--add', '--cacheinfo', `160000,${intentdPin},packages/intentd`);
  run(root, 'update-index', '--add', '--cacheinfo', `160000,${fePin},packages/cloudlands-fe`);
  run(root, 'commit', '-q', '-m', 'pins');

  return { root, intentd, fe, write, commit, run };
}

const runChecker = (root, ...args) =>
  spawnSync(process.execPath, [script, '--root', root, ...args], { env: GIT_ENV, encoding: 'utf8' });

test('skips guide checks when assistant-app-guide.md is unchanged vs origin/main', (t) => {
  // Put a broken backticked slash command on origin/main itself so running the
  // checks would fail; unchanged branch must skip and exit 0.
  const fx = makeFixture(t, { guide: `${VALID_GUIDE}Run \`/login\`.\n` });
  const result = runChecker(fx.root);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /unchanged.*skipping/i);
});

test('skips when only origin/main moved ahead and edited the guide', (t) => {
  const fx = makeFixture(t, { guide: `${VALID_GUIDE}Run \`/login\`.\n` });
  fx.run(fx.intentd, 'checkout', '-q', '-b', 'feature');
  fx.commit(fx.intentd, [['crates/x/a.rs', 'pub fn a() -> u8 { 1 }\n']], 'rust only');
  fx.run(fx.intentd, 'checkout', '-q', 'main');
  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}Upstream edit.\n`]], 'upstream guide edit');
  fx.run(fx.intentd, 'update-ref', 'refs/remotes/origin/main', 'HEAD');
  fx.run(fx.intentd, 'checkout', '-q', 'feature');

  const result = runChecker(fx.root);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /unchanged.*skipping/i);
});

test('fails with slash-command guidance on uncommitted backticked /login', (t) => {
  const fx = makeFixture(t);
  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}Sign in with \`/login\`.\n`);
  const result = runChecker(fx.root);
  assert.equal(result.status, 1, result.stdout + result.stderr);
  assert.match(
    result.stderr,
    /guide route missing from supported catalog: \/login \(if this is a CLI slash command rather than an app route, write it without backticks\)/,
  );
});

test('fails on committed backticked /login on a branch and passes once removed', (t) => {
  const fx = makeFixture(t);
  fx.run(fx.intentd, 'checkout', '-q', '-b', 'scratch');
  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}Sign in with \`/login\`.\n`]], 'add slash command');
  const failed = runChecker(fx.root);
  assert.equal(failed.status, 1, failed.stdout + failed.stderr);
  assert.match(
    failed.stderr,
    /guide route missing from supported catalog: \/login \(if this is a CLI slash command rather than an app route, write it without backticks\)/,
  );

  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}Sign in with its login command.\n`]], 'reword login');
  const passed = runChecker(fx.root);
  assert.equal(passed.status, 0, passed.stdout + passed.stderr);
  assert.match(passed.stdout, /app-ui-targets:/);
  assert.match(passed.stdout, /app-guide-sources: ok/);
});

test('fails on uncommitted malformed Sources comment and exact app version', (t) => {
  const fx = makeFixture(t);
  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}<!-- Sources (bad header, paths relative to packages/intentd): crates/x/a.rs -->\n`);
  const malformed = runChecker(fx.root);
  assert.equal(malformed.status, 1, malformed.stdout + malformed.stderr);
  assert.match(malformed.stderr, /malformed Sources comment/);

  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}Desktop v2.359.0 adds this.\n`);
  const versioned = runChecker(fx.root);
  assert.equal(versioned.status, 1, versioned.stdout + versioned.stderr);
  assert.match(versioned.stderr, /exact app version 'v2\.359\.0'/);
});

test('fails on uncommitted or committed missing intentd citation, passes once fixed in working copy, and warns on missing cloudlands-fe citation', (t) => {
  const fx = makeFixture(t);
  fx.run(fx.intentd, 'checkout', '-q', '-b', 'citations');

  // Uncommitted addition of a nonexistent intentd source path must fail.
  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}<!-- Sources: packages/intentd/crates/x/uncommitted-gone.rs. -->\n`);
  const uncommittedMissing = runChecker(fx.root);
  assert.equal(uncommittedMissing.status, 1, uncommittedMissing.stdout + uncommittedMissing.stderr);
  assert.match(uncommittedMissing.stderr, /packages\/intentd\/crates\/x\/uncommitted-gone\.rs is missing/);

  // Committed missing intentd path fails, and fixing it in the working copy passes.
  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}<!-- Sources: packages/intentd/crates/x/gone.rs. -->\n`]], 'missing intentd file');
  const missingIntentd = runChecker(fx.root);
  assert.equal(missingIntentd.status, 1, missingIntentd.stdout + missingIntentd.stderr);
  assert.match(missingIntentd.stderr, /packages\/intentd\/crates\/x\/gone\.rs is missing/);

  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}Sign in with its login command.\n`);
  const fixedInWorkingCopy = runChecker(fx.root);
  assert.equal(fixedInWorkingCopy.status, 0, fixedInWorkingCopy.stdout + fixedInWorkingCopy.stderr);

  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}<!-- Sources: packages/cloudlands-fe/src/pending.ts. -->\n`]], 'pending fe file');
  const pendingFe = runChecker(fx.root);
  assert.equal(pendingFe.status, 0, pendingFe.stdout + pendingFe.stderr);
  assert.match(pendingFe.stdout, /::warning::app-guide-sources: .*packages\/cloudlands-fe\/src\/pending\.ts is missing/);
});

test('does not walk up into enclosing monorepo when intentdDir is not its own git repository', (t) => {
  const fx = makeFixture(t);
  rmSync(fx.intentd, { recursive: true, force: true });
  mkdirSync(fx.intentd, { recursive: true });
  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}Run \`/login\`.\n`);
  // Make the enclosing monorepo have origin/main so walking up would appear to succeed.
  fx.run(fx.root, 'update-ref', 'refs/remotes/origin/main', 'HEAD');

  const defaultBase = runChecker(fx.root);
  assert.equal(defaultBase.status, 0, defaultBase.stdout + defaultBase.stderr);
  assert.match(defaultBase.stdout, /unchanged.*skipping/i);

  const explicitBase = runChecker(fx.root, '--base', 'origin/main');
  assert.equal(explicitBase.status, 2, explicitBase.stdout + explicitBase.stderr);
  assert.match(explicitBase.stderr, /not a checked-out git repository/);
});

test('falls back to HEAD when origin/main is absent and rejects an explicit missing --base', (t) => {
  const fx = makeFixture(t);
  fx.run(fx.intentd, 'update-ref', '-d', 'refs/remotes/origin/main');

  const clean = runChecker(fx.root);
  assert.equal(clean.status, 0, clean.stdout + clean.stderr);
  assert.match(clean.stdout, /unchanged.*skipping/i);

  fx.write(fx.intentd, GUIDE, `${VALID_GUIDE}Run \`/login\`.\n`);
  const dirty = runChecker(fx.root);
  assert.equal(dirty.status, 1, dirty.stdout + dirty.stderr);
  assert.match(dirty.stderr, /guide route missing from supported catalog: \/login/);

  const badBase = runChecker(fx.root, '--base', 'refs/heads/does-not-exist');
  assert.equal(badBase.status, 2, badBase.stdout + badBase.stderr);
  assert.match(badBase.stderr, /does-not-exist/);
});

test('supports an external --intentd-dir worktree', (t) => {
  const fx = makeFixture(t);
  const wtParent = mkdtempSync(path.join(tmpdir(), 'check-app-guide-wt-'));
  t.after(() => rmSync(wtParent, { recursive: true, force: true }));
  const wt = path.join(wtParent, "it's intentd");
  fx.run(fx.intentd, 'worktree', 'add', '-q', '-b', 'wt-guide', wt);

  const clean = runChecker(fx.root, '--intentd-dir', wt);
  assert.equal(clean.status, 0, clean.stdout + clean.stderr);

  fx.write(wt, GUIDE, `${VALID_GUIDE}Run \`/login\`.\n`);
  const bad = runChecker(fx.root, '--intentd-dir', wt);
  assert.equal(bad.status, 1, bad.stdout + bad.stderr);
  assert.match(bad.stderr, /guide route missing from supported catalog: \/login/);
});

test('real Makefile: make check fails on backticked /login and passes once removed', (t) => {
  const fx = makeFixture(t);
  mkdirSync(path.join(fx.root, 'scripts'), { recursive: true });
  copyFileSync(path.join(repoRoot, 'Makefile'), path.join(fx.root, 'Makefile'));
  for (const name of [
    'check-app-guide.mjs',
    'check-app-ui-targets.mjs',
    'check-app-guide-sources.mjs',
    'intentd_tree_preflight.py',
  ]) {
    copyFileSync(path.join(repoRoot, 'scripts', name), path.join(fx.root, 'scripts', name));
  }
  writeFileSync(path.join(fx.root, 'stand-in.mk'), 'stand-in-lint:\n\t@echo stand-in-lint ran\n');

  const runMake = (...extra) =>
    spawnSync(
      'make',
      ['--no-print-directory', '-f', 'Makefile', '-f', 'stand-in.mk',
        'RUST_CHECK_TARGETS=check-app-guide stand-in-lint', 'RUSTUP_CARGO=', ...extra, 'check'],
      { cwd: fx.root, env: GIT_ENV, encoding: 'utf8' },
    );

  // Scratch branch with backticked /login fails before stand-in-lint.
  fx.run(fx.intentd, 'checkout', '-q', '-b', 'scratch');
  fx.commit(fx.intentd, [[GUIDE, `${VALID_GUIDE}Use \`/login\`.\n`]], 'add /login');
  const failed = runMake();
  assert.equal(failed.status, 2, failed.stdout + failed.stderr);
  assert.match(
    failed.stderr,
    /guide route missing from supported catalog: \/login \(if this is a CLI slash command rather than an app route, write it without backticks\)/,
  );
  assert.doesNotMatch(failed.stdout, /^stand-in-lint ran$/m);

  // Removing it makes `make check` pass and run remaining steps.
  fx.commit(fx.intentd, [[GUIDE, VALID_GUIDE]], 'remove /login');
  const passed = runMake();
  assert.equal(passed.status, 0, passed.stdout + passed.stderr);
  assert.match(passed.stdout, /^stand-in-lint ran$/m);
});
