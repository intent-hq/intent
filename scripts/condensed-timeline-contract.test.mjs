import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  CONSUMERS, REQUIRED_CASES, SOURCE_PATH, exportMirror, jsonBytes, main, readCases, validateCases, verifyMirror,
} from './condensed-timeline-contract.mjs';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const canonical = () => structuredClone(readCases(path.join(ROOT, SOURCE_PATH)).doc);
const byId = (doc, id) => doc.cases.find((c) => c.id === id);

function tempRoot(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'condensed-timeline-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

const git = (root, ...args) => execFileSync('git', ['-C', root, '-c', 'user.name=t', '-c', 'user.email=t@t',
  '-c', 'commit.gpgsign=false', ...args], { stdio: ['ignore', 'pipe', 'pipe'] }).toString().trim();

function commitSource(root, doc) {
  const dir = path.join(root, SOURCE_PATH);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'cases.json'), jsonBytes(doc));
  if (!fs.existsSync(path.join(root, '.git'))) git(root, 'init', '-q');
  git(root, 'add', '-A');
  git(root, 'commit', '-q', '-m', 'cases');
  return git(root, 'rev-parse', 'HEAD');
}

test('canonical cases are valid and cover every required case', () => {
  const { doc } = readCases(path.join(ROOT, SOURCE_PATH));
  const ids = doc.cases.map((c) => c.id);
  for (const id of REQUIRED_CASES) assert.ok(ids.includes(id), id);
  assert.match(main(['validate']), /canonical valid \(\d+ cases sha256 [0-9a-f]{64}\)/);
});

const mutations = {
  'duplicate case id': (doc) => { doc.cases[1].id = doc.cases[0].id; },
  'non-kebab case id': (doc) => { doc.cases[0].id = 'Bad Id'; },
  'missing required case': (doc) => { doc.cases = doc.cases.filter((c) => c.id !== 'turn-failure-run-and-echo-folding'); },
  'non-dense seq': (doc) => { doc.cases[0].input.messages[1].seq = 5; },
  'unknown messageId in request': (doc) => { doc.cases[0].expect.items[0].messageId = 'missing'; },
  'visibleUpdateCount exceeds totalSectionCount': (doc) => {
    const u = byId(doc, 'bookkeeping-wakes-excluded-unless-failed-or-replied').expect.items[2];
    u.visibleUpdateCount = u.totalSectionCount + 1;
  },
  'failureCount exceeds visibleUpdateCount': (doc) => {
    const u = byId(doc, 'structured-failure-counts-and-senders').expect.items[0];
    u.failureCount = u.visibleUpdateCount + 1;
  },
  'mismatched surfacedSectionIds and surfacedFrom': (doc) => {
    byId(doc, 'closing-answer-skips-no-change-note').expect.items[2].surfacedSectionIds = [];
  },
  'failureRun on non-turn-failure notice': (doc) => {
    const n = byId(doc, 'direct-reply-after-updates-suppresses-closing-lift').expect.items[3];
    n.failureRun = {
      recordedFailureCount: 1,
      foldedEchoCount: 0,
      latestReason: 'err',
      recordMessageIds: ['m4'],
      echoMessageIds: [],
    };
  },
  'unknown consumer list': (doc) => { doc.consumers = ['intentd']; },
  'half-present surfacedFrom without surfacedReason': (doc) => {
    delete byId(doc, 'closing-answer-skips-no-change-note').expect.items[3].surfacedReason;
  },
  'orphaned surfaced reply not following updates': (doc) => {
    const items = byId(doc, 'closing-answer-skips-no-change-note').expect.items;
    items.push(items.splice(3, 1)[0]);
    items.splice(3, 0, {
      kind: 'request',
      id: 'request-extra',
      startSeq: 5,
      endSeq: 5,
      messageId: 'm5',
      fromAgent: false,
    });
  },
  'overlapping non-surfaced items': (doc) => {
    byId(doc, 'unanswered-human-tool-only-stays-grouped').expect.items[1].startSeq = 0;
  },
  'mismatched request startSeq': (doc) => {
    byId(doc, 'unanswered-human-tool-only-stays-grouped').expect.items[0].endSeq = 1;
  },
  'blank parentAgentId': (doc) => { doc.cases[0].input.session.parentAgentId = '  '; },
  'invalid streaming flag': (doc) => { doc.cases[0].input.session.streaming = 'yes'; },
  'non-object contentBlock': (doc) => { doc.cases[0].input.messages[0].contentBlocks.push('bad'); },
  'invalid divergences consumer': (doc) => { doc.cases[0].divergences = { web: 'reason' }; },
  'duplicate recentSenders entry': (doc) => {
    const u = byId(doc, 'structured-failure-counts-and-senders').expect.items[0];
    u.recentSenders.push({ kind: 'hook', label: 'CI Watch', count: 1 });
  },
  'duplicate reply messageIds': (doc) => {
    byId(doc, 'unanswered-human-tool-only-stays-grouped').expect.items[2].messageIds.push('m3');
  },
  'empty messageIds on direct reply with omittedMessages': (doc) => {
    byId(doc, 'oversized-authored-reply-omits-prefix').expect.items[1].messageIds = [];
  },
  'overlapping omittedMessages and retained messageIds': (doc) => {
    byId(doc, 'oversized-authored-reply-omits-prefix').expect.items[1].omittedMessages.endSeq = 4;
  },
  'snapshot delivery without resumed false': (doc) => {
    byId(doc, 'oversized-timeline-delta-resets-tail-window').expect.delivery.resumed = true;
  },
  'olderPageItems overlapping reconciled cursor boundary': (doc) => {
    const c = byId(doc, 'partial-initial-page-fitting-delta-reconciles-cursor');
    c.expect.olderPageItems.push({
      kind: 'request',
      id: 'request-dup',
      startSeq: 2,
      endSeq: 2,
      messageId: 'm2',
      fromAgent: false,
    });
  },
};

for (const [name, mutate] of Object.entries(mutations)) {
  test(`rejects ${name}`, () => {
    const doc = canonical();
    mutate(doc);
    assert.throws(() => validateCases(doc));
  });
}

test('export and verify round-trip for every consumer', (t) => {
  const sourceRoot = tempRoot(t);
  const sourceCommit = commitSource(sourceRoot, canonical());
  for (const component of CONSUMERS) {
    const componentRoot = tempRoot(t);
    exportMirror({ sourceRoot, sourceCommit, component, componentRoot });
    const report = verifyMirror({ sourceRoot, sourceCommit, component, componentRoot });
    assert.match(report, /matches/);
  }
});
