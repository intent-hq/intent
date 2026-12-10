#!/usr/bin/env node
// Shared condensed-timeline classification and surfacing cases: offline
// validation, and exact-byte copies in component test suites through the
// shared fixture-copy tool (scripts/lib/fixture-copy.mjs). No component code
// is imported.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import {
  SOURCE_REPOSITORY, defineFixtureCopy, fixtureCopyMain, jsonBytes, readJsonBytes, runScript, sha256,
} from './lib/fixture-copy.mjs';

export { SOURCE_REPOSITORY, jsonBytes, sha256 };
export const SOURCE_PATH = 'docs/protocol/fixtures/condensed-timeline/v1';
export const CASES_FILE = 'cases.json';
export const MIRRORS = {
  intentd: {
    directory: 'crates/intent-services/tests/fixtures/condensed-timeline/v1',
    lock: 'crates/intent-services/tests/fixtures/condensed-timeline.lock.json',
  },
  'cloudlands-fe': {
    directory: 'tests/fixtures/condensed-timeline/v1',
    lock: 'tests/fixtures/condensed-timeline.lock.json',
  },
  ios: {
    directory: 'IntentTests/Fixtures/condensed-timeline/v1',
    lock: 'IntentTests/Fixtures/condensed-timeline.lock.json',
  },
};
export const CONSUMERS = Object.keys(MIRRORS);
export const REQUIRED_CASES = [
  'unanswered-human-tool-only-stays-grouped',
  'parent-agent-messages-are-requests',
  'promoted-message-splits-runs',
  'closing-answer-skips-no-change-note',
  'all-no-change-surfaces-nothing',
  'standout-rich-and-question-surface-mid-request',
  'bookkeeping-wakes-excluded-unless-failed-or-replied',
  'structured-failure-counts-and-senders',
  'turn-failure-run-and-echo-folding',
  'reasoning-as-text-claude-code',
  'reasoning-as-text-claude-code-vs-other',
  'explicit-human-metadata-overrides-automatic-block',
  'direct-reply-after-updates-suppresses-closing-lift',
];

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const ROLES = new Set(['user', 'assistant', 'tool', 'system']);
const ITEM_KINDS = new Set(['request', 'reply', 'updates', 'notice']);
const SENDER_KINDS = new Set(['workspace', 'agent', 'chief', 'hook', 'pr', 'script', 'archive', 'system']);
const SURFACED_REASONS = new Set(['closing', 'standout']);
const NOTICE_KINDS = new Set([
  'turn-failure', 'blocker-report', 'discussion-request', 'interruption',
  'model-changed', 'goal-command', 'context-compaction', 'other',
]);

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}
function equal(actual, expected, label) {
  requireValue(isDeepStrictEqual(actual, expected),
    `${label}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}
function object(value, label) {
  requireValue(value !== null && typeof value === 'object' && !Array.isArray(value), `${label} must be an object`);
}
function keys(value, required, optional, label) {
  object(value, label);
  const actual = Object.keys(value);
  for (const key of required) requireValue(actual.includes(key), `${label} is missing ${key}`);
  for (const key of actual) requireValue(required.includes(key) || optional.includes(key), `${label} has unknown key ${key}`);
}
function nonEmptyString(value, label) {
  requireValue(typeof value === 'string' && value.trim().length > 0, `${label} must be a non-empty string`);
}
function nonNegInt(value, label) {
  requireValue(Number.isInteger(value) && value >= 0, `${label} must be a non-negative integer`);
}

function validateItem(item, index, messageIds, maxSeq, caseLabel) {
  const label = `${caseLabel}.expect.items[${index}]`;
  object(item, label);
  requireValue(ITEM_KINDS.has(item.kind), `${label}.kind must be one of ${[...ITEM_KINDS].join(', ')}`);
  nonEmptyString(item.id, `${label}.id`);
  nonNegInt(item.startSeq, `${label}.startSeq`);
  nonNegInt(item.endSeq, `${label}.endSeq`);
  requireValue(item.startSeq <= item.endSeq && item.endSeq <= maxSeq,
    `${label}: startSeq (${item.startSeq}) <= endSeq (${item.endSeq}) <= maxSeq (${maxSeq})`);

  if (item.kind === 'request') {
    keys(item, ['kind', 'id', 'startSeq', 'endSeq', 'messageId', 'fromAgent'], [], label);
    requireValue(messageIds.has(item.messageId), `${label}.messageId ${item.messageId} not in input.messages`);
    requireValue(typeof item.fromAgent === 'boolean', `${label}.fromAgent must be a boolean`);
    return;
  }

  if (item.kind === 'reply') {
    keys(item, ['kind', 'id', 'startSeq', 'endSeq', 'inputMessageId', 'messageIds'], ['surfacedFrom', 'surfacedReason'], label);
    requireValue(item.inputMessageId === null || messageIds.has(item.inputMessageId),
      `${label}.inputMessageId must be null or a message id`);
    requireValue(Array.isArray(item.messageIds) && item.messageIds.length > 0,
      `${label}.messageIds must be a non-empty array`);
    for (const id of item.messageIds) requireValue(messageIds.has(id), `${label}.messageIds contains unknown id ${id}`);
    if (item.surfacedFrom !== undefined || item.surfacedReason !== undefined) {
      nonEmptyString(item.surfacedFrom, `${label}.surfacedFrom`);
      requireValue(SURFACED_REASONS.has(item.surfacedReason), `${label}.surfacedReason must be closing or standout`);
    }
    return;
  }

  if (item.kind === 'updates') {
    keys(
      item,
      ['kind', 'id', 'startSeq', 'endSeq', 'totalSectionCount', 'visibleUpdateCount', 'failureCount', 'recentSenders', 'surfacedSectionIds'],
      ['pendingInputMessageId'],
      label,
    );
    nonNegInt(item.totalSectionCount, `${label}.totalSectionCount`);
    nonNegInt(item.visibleUpdateCount, `${label}.visibleUpdateCount`);
    nonNegInt(item.failureCount, `${label}.failureCount`);
    requireValue(item.totalSectionCount > 0, `${label}.totalSectionCount must be > 0`);
    requireValue(item.visibleUpdateCount <= item.totalSectionCount, `${label}.visibleUpdateCount exceeds totalSectionCount`);
    requireValue(item.failureCount <= item.visibleUpdateCount, `${label}.failureCount exceeds visibleUpdateCount`);
    if (item.pendingInputMessageId !== undefined) {
      requireValue(messageIds.has(item.pendingInputMessageId), `${label}.pendingInputMessageId not in input.messages`);
    }
    requireValue(Array.isArray(item.recentSenders) && item.recentSenders.length <= 5,
      `${label}.recentSenders must be an array of at most 5 entries`);
    for (const [si, sender] of item.recentSenders.entries()) {
      const sLabel = `${label}.recentSenders[${si}]`;
      keys(sender, ['kind', 'label', 'count'], ['agentId'], sLabel);
      requireValue(SENDER_KINDS.has(sender.kind), `${sLabel}.kind unknown: ${sender.kind}`);
      nonEmptyString(sender.label, `${sLabel}.label`);
      requireValue(Number.isInteger(sender.count) && sender.count >= 1, `${sLabel}.count must be >= 1`);
      if (sender.agentId !== undefined) nonEmptyString(sender.agentId, `${sLabel}.agentId`);
    }
    requireValue(Array.isArray(item.surfacedSectionIds), `${label}.surfacedSectionIds must be an array`);
    for (const sid of item.surfacedSectionIds) nonEmptyString(sid, `${label}.surfacedSectionIds entry`);
    return;
  }

  keys(item, ['kind', 'id', 'startSeq', 'endSeq', 'messageId', 'noticeKind'], ['failureRun'], label);
  requireValue(messageIds.has(item.messageId), `${label}.messageId ${item.messageId} not in input.messages`);
  requireValue(NOTICE_KINDS.has(item.noticeKind), `${label}.noticeKind unknown: ${item.noticeKind}`);
  if (item.failureRun !== undefined) {
    requireValue(item.noticeKind === 'turn-failure', `${label}.failureRun requires noticeKind turn-failure`);
    const fLabel = `${label}.failureRun`;
    keys(item.failureRun, ['recordedFailureCount', 'foldedEchoCount', 'latestReason', 'recordMessageIds', 'echoMessageIds'], [], fLabel);
    requireValue(Number.isInteger(item.failureRun.recordedFailureCount) && item.failureRun.recordedFailureCount >= 1,
      `${fLabel}.recordedFailureCount must be >= 1`);
    nonNegInt(item.failureRun.foldedEchoCount, `${fLabel}.foldedEchoCount`);
    nonEmptyString(item.failureRun.latestReason, `${fLabel}.latestReason`);
    requireValue(Array.isArray(item.failureRun.recordMessageIds)
      && item.failureRun.recordMessageIds.length === item.failureRun.recordedFailureCount,
      `${fLabel}.recordMessageIds length must match recordedFailureCount`);
    for (const id of item.failureRun.recordMessageIds) requireValue(messageIds.has(id), `${fLabel}.recordMessageIds unknown ${id}`);
    requireValue(Array.isArray(item.failureRun.echoMessageIds)
      && item.failureRun.echoMessageIds.length === item.failureRun.foldedEchoCount,
      `${fLabel}.echoMessageIds length must match foldedEchoCount`);
    for (const id of item.failureRun.echoMessageIds) requireValue(messageIds.has(id), `${fLabel}.echoMessageIds unknown ${id}`);
  }
}

export function validateCases(doc) {
  keys(doc, ['fixtureFormatVersion', 'description', 'consumers', 'cases'], [], 'cases file');
  equal(doc.fixtureFormatVersion, 1, 'fixtureFormatVersion');
  nonEmptyString(doc.description, 'description');
  equal(doc.consumers, CONSUMERS, 'consumers');
  requireValue(Array.isArray(doc.cases) && doc.cases.length > 0, 'cases must be a non-empty array');

  const seenCases = new Set();
  for (const [index, testCase] of doc.cases.entries()) {
    const label = `cases[${index}]${typeof testCase?.id === 'string' ? ` (${testCase.id})` : ''}`;
    keys(testCase, ['id', 'origin', 'input', 'expect'], ['divergences'], label);
    requireValue(typeof testCase.id === 'string' && ID.test(testCase.id), `${label}: id must be kebab-case`);
    requireValue(!seenCases.has(testCase.id), `${label}: duplicate id`);
    seenCases.add(testCase.id);
    nonEmptyString(testCase.origin, `${label}.origin`);

    keys(testCase.input, ['session', 'messages'], [], `${label}.input`);
    keys(testCase.input.session, ['agentId', 'parentAgentId', 'provider', 'promotedMessageIds'], ['streaming'], `${label}.input.session`);
    nonEmptyString(testCase.input.session.agentId, `${label}.input.session.agentId`);
    requireValue(testCase.input.session.parentAgentId === null || typeof testCase.input.session.parentAgentId === 'string',
      `${label}.input.session.parentAgentId must be string or null`);
    nonEmptyString(testCase.input.session.provider, `${label}.input.session.provider`);
    requireValue(Array.isArray(testCase.input.session.promotedMessageIds), `${label}.input.session.promotedMessageIds must be an array`);
    if (testCase.input.session.streaming !== undefined) {
      requireValue(typeof testCase.input.session.streaming === 'boolean', `${label}.input.session.streaming must be boolean`);
    }

    const { messages } = testCase.input;
    requireValue(Array.isArray(messages) && messages.length > 0, `${label}.input.messages must be non-empty`);
    const messageIds = new Set();
    for (const [mi, msg] of messages.entries()) {
      const mLabel = `${label}.input.messages[${mi}]`;
      keys(msg, ['id', 'seq', 'role', 'timestamp', 'contentBlocks'], ['metadata'], mLabel);
      nonEmptyString(msg.id, `${mLabel}.id`);
      requireValue(!messageIds.has(msg.id), `${mLabel}: duplicate message id ${msg.id}`);
      messageIds.add(msg.id);
      equal(msg.seq, mi, `${mLabel}.seq (dense 0..N-1)`);
      requireValue(ROLES.has(msg.role), `${mLabel}.role unknown: ${msg.role}`);
      nonEmptyString(msg.timestamp, `${mLabel}.timestamp`);
      requireValue(Array.isArray(msg.contentBlocks), `${mLabel}.contentBlocks must be an array`);
      if (msg.metadata !== undefined) object(msg.metadata, `${mLabel}.metadata`);
    }
    for (const pid of testCase.input.session.promotedMessageIds) {
      requireValue(messageIds.has(pid), `${label}.input.session.promotedMessageIds contains unknown id ${pid}`);
    }

    keys(testCase.expect, ['items'], [], `${label}.expect`);
    requireValue(Array.isArray(testCase.expect.items) && testCase.expect.items.length > 0,
      `${label}.expect.items must be non-empty`);
    const itemIds = new Set();
    const declaredSurfaced = new Set();
    const liftedSurfaced = new Set();
    for (const [ii, item] of testCase.expect.items.entries()) {
      validateItem(item, ii, messageIds, messages.length - 1, label);
      requireValue(!itemIds.has(item.id), `${label}.expect.items[${ii}]: duplicate item id ${item.id}`);
      itemIds.add(item.id);
      if (item.kind === 'updates') for (const sid of item.surfacedSectionIds) declaredSurfaced.add(sid);
      if (item.kind === 'reply' && item.surfacedFrom) liftedSurfaced.add(item.surfacedFrom);
    }
    equal([...liftedSurfaced].sort(), [...declaredSurfaced].sort(), `${label}: surfacedFrom items must match surfacedSectionIds`);

    if (testCase.divergences !== undefined) {
      object(testCase.divergences, `${label}.divergences`);
      const entries = Object.entries(testCase.divergences);
      requireValue(entries.length > 0, `${label}.divergences must not be empty`);
      for (const [consumer, reason] of entries) {
        requireValue(CONSUMERS.includes(consumer), `${label}.divergences: unknown consumer ${consumer}`);
        nonEmptyString(reason, `${label}.divergences.${consumer}`);
      }
    }
  }

  for (const id of REQUIRED_CASES) requireValue(seenCases.has(id), `required case ${id} is missing`);
  return doc;
}

export function readCases(directory, { validate = true } = {}) {
  const file = path.join(directory, CASES_FILE);
  const bytes = fs.readFileSync(file);
  const doc = readJsonBytes(bytes, file);
  if (validate) validateCases(doc);
  return { doc, bytes, digest: sha256(bytes) };
}

export const COPY = defineFixtureCopy({
  name: 'condensed-timeline',
  script: 'scripts/condensed-timeline-contract.mjs',
  sourcePath: SOURCE_PATH,
  provenance: 'commit',
  files: [CASES_FILE],
  copies: MIRRORS,
  lockFields: (bytes) => ({ casesSha256: sha256(bytes[CASES_FILE]) }),
  validate: (directory) => {
    const { doc, digest } = readCases(directory);
    return `${doc.cases.length} cases sha256 ${digest}`;
  },
});

export const exportMirror = (options) => COPY.exportCopy(options);
export const verifyMirror = (options) => COPY.verifyCopy(options);
export const checkConsumers = (root) => COPY.checkCopies(root).report;

export function main(args = process.argv.slice(2), options = {}) {
  return fixtureCopyMain(COPY, args, { script: 'condensed-timeline-contract.mjs', defaultRoot: ROOT, ...options });
}

runScript(import.meta.url, 'condensed-timeline-contract', () => main());
