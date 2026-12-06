#!/usr/bin/env node
// Local gate wrapper for the assistant app guide consumer checks: when the
// intentd checkout's assistant-app-guide.md differs from BASE (default
// origin/main), run check-app-ui-targets and check-app-guide-sources
// (--format-only on the checked-out file plus --upstream on the checkout
// HEADs) so route/slash-command, format, version, and citation errors fail
// locally in `make check` before CI (intentd#4128).
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const GUIDE_PATH = 'crates/intent-services/resources/assistant-app-guide.md';
const DEFAULT_BASE = 'origin/main';

class UsageError extends Error {}

function git(args, cwd) {
  return spawnSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
}

function guideChanged({ intentdDir, base, explicitBase }) {
  const inside = git(['rev-parse', '--is-inside-work-tree'], intentdDir);
  if (inside.status !== 0 || inside.stdout.trim() !== 'true') {
    if (explicitBase) {
      throw new UsageError(`${intentdDir} is not a git worktree`);
    }
    return { changed: false, label: base };
  }

  let compareRef;
  let label = base;
  const mergeBase = git(['merge-base', 'HEAD', base], intentdDir);
  if (mergeBase.status === 0 && mergeBase.stdout.trim()) {
    compareRef = mergeBase.stdout.trim();
  } else if (explicitBase) {
    const detail = (mergeBase.stderr || '').trim().split('\n')[0];
    throw new UsageError(`cannot find merge-base with '${base}' in ${intentdDir}${detail ? `: ${detail}` : ''}`);
  } else {
    const head = git(['rev-parse', '--verify', 'HEAD'], intentdDir);
    if (head.status !== 0) {
      return { changed: false, label: 'HEAD' };
    }
    compareRef = 'HEAD';
    label = 'HEAD';
  }

  const diff = git(['diff', '--quiet', compareRef, '--', GUIDE_PATH], intentdDir);
  if (diff.status === 1) return { changed: true, label };
  if (diff.status !== 0) {
    const detail = (diff.stderr || '').trim().split('\n')[0];
    throw new UsageError(`git diff failed in ${intentdDir}${detail ? `: ${detail}` : ''}`);
  }

  const untracked = git(['ls-files', '--others', '--exclude-standard', '--', GUIDE_PATH], intentdDir);
  if (untracked.status === 0 && untracked.stdout.trim().length > 0) {
    return { changed: true, label };
  }
  return { changed: false, label };
}

function runNode(scriptPath, args) {
  const result = spawnSync(process.execPath, [scriptPath, ...args], { stdio: 'inherit' });
  if (result.error) throw result.error;
  return result.status ?? 1;
}

function main() {
  const here = fileURLToPath(new URL('../', import.meta.url));
  const scriptsDir = fileURLToPath(new URL('./', import.meta.url));
  let values;
  try {
    ({ values } = parseArgs({
      options: {
        root: { type: 'string' },
        'intentd-dir': { type: 'string' },
        'fe-dir': { type: 'string' },
        base: { type: 'string' },
      },
    }));
  } catch (error) {
    console.error(`check-app-guide: ${error.message}\nusage: check-app-guide.mjs [--root <monorepo>] [--intentd-dir <dir>] [--fe-dir <dir>] [--base <ref>]`);
    return 2;
  }

  const root = path.resolve(values.root ?? here);
  const intentdDir = path.resolve(root, values['intentd-dir'] ?? 'packages/intentd');
  const feDir = path.resolve(root, values['fe-dir'] ?? 'packages/cloudlands-fe');
  const explicitBase = values.base !== undefined && values.base.length > 0;
  const base = explicitBase ? values.base : DEFAULT_BASE;

  try {
    const { changed, label } = guideChanged({ intentdDir, base, explicitBase });
    if (!changed) {
      console.log(`check-app-guide: assistant-app-guide.md unchanged vs ${label}; skipping guide checks`);
      return 0;
    }
    console.log(`check-app-guide: assistant-app-guide.md changed vs ${label}; running guide checks`);

    let status = 0;
    const uiStatus = runNode(path.join(scriptsDir, 'check-app-ui-targets.mjs'), [
      '--root', root,
      '--intentd-dir', intentdDir,
      '--fe-dir', feDir,
    ]);
    if (uiStatus !== 0) status = uiStatus;

    const formatStatus = runNode(path.join(scriptsDir, 'check-app-guide-sources.mjs'), [
      '--format-only', path.join(intentdDir, GUIDE_PATH),
    ]);
    if (formatStatus !== 0) {
      status = status === 0 ? formatStatus : status;
    } else {
      const sourcesStatus = runNode(path.join(scriptsDir, 'check-app-guide-sources.mjs'), [
        '--upstream',
        '--root', root,
        '--intentd-dir', intentdDir,
        '--fe-dir', feDir,
      ]);
      if (sourcesStatus !== 0) status = status === 0 ? sourcesStatus : status;
    }

    return status;
  } catch (error) {
    if (error instanceof UsageError) {
      console.error(`check-app-guide: ${error.message}`);
      return 2;
    }
    throw error;
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = main();
}
