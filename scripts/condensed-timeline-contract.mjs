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
  'oversized-authored-reply-omits-prefix',
  'oversized-timeline-delta-resets-tail-window',
  'partial-initial-page-fitting-delta-reconciles-cursor',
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

function uniqueStrings(list, label) {
  const seen = new Set();
  for (const item of list) {
    requireValue(!seen.has(item), `${label} contains duplicate id ${item}`);
    seen.add(item);
  }
}

function validateOmittedRange(range, item, label) {
  keys(range, ['startSeq', 'endSeq', 'messageCount'], [], label);
  nonNegInt(range.startSeq, `${label}.startSeq`);
  nonNegInt(range.endSeq, `${label}.endSeq`);
  requireValue(Number.isInteger(range.messageCount) && range.messageCount >= 1,
    `${label}.messageCount must be >= 1`);
  requireValue(range.startSeq <= range.endSeq, `${label}: startSeq must be <= endSeq`);
  requireValue(range.startSeq >= item.startSeq && range.endSeq <= item.endSeq,
    `${label}: [${range.startSeq}, ${range.endSeq}] must lie within reply [${item.startSeq}, ${item.endSeq}]`);
  requireValue(range.messageCount <= range.endSeq - range.startSeq + 1,
    `${label}.messageCount (${range.messageCount}) exceeds seq span`);
}

function validateItem(item, index, seqById, maxSeq, caseLabel) {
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
    requireValue(seqById.has(item.messageId), `${label}.messageId ${item.messageId} not in input.messages`);
    const seq = seqById.get(item.messageId);
    equal(item.startSeq, seq, `${label}.startSeq`);
    equal(item.endSeq, seq, `${label}.endSeq`);
    requireValue(typeof item.fromAgent === 'boolean', `${label}.fromAgent must be a boolean`);
    return;
  }

  if (item.kind === 'reply') {
    keys(
      item,
      ['kind', 'id', 'startSeq', 'endSeq', 'inputMessageId', 'messageIds'],
      ['surfacedFrom', 'surfacedReason', 'omittedActivity', 'omittedMessages'],
      label,
    );
    requireValue(item.inputMessageId === null || seqById.has(item.inputMessageId),
      `${label}.inputMessageId must be null or a message id`);
    if (item.surfacedFrom !== undefined || item.surfacedReason !== undefined) {
      nonEmptyString(item.surfacedFrom, `${label}.surfacedFrom`);
      requireValue(SURFACED_REASONS.has(item.surfacedReason), `${label}.surfacedReason must be closing or standout`);
    }
    const isSurfaced = item.surfacedFrom !== undefined;
    requireValue(Array.isArray(item.messageIds), `${label}.messageIds must be an array`);
    if (item.messageIds.length === 0) {
      requireValue(isSurfaced && item.omittedMessages !== undefined,
        `${label}.messageIds may be empty only on a surfaced reply with omittedMessages`);
    }
    uniqueStrings(item.messageIds, `${label}.messageIds`);
    const seqs = item.messageIds.map((id) => {
      requireValue(seqById.has(id), `${label}.messageIds contains unknown id ${id}`);
      return seqById.get(id);
    });
    if (item.omittedActivity !== undefined) {
      validateOmittedRange(item.omittedActivity, item, `${label}.omittedActivity`);
    }
    if (item.omittedMessages !== undefined) {
      validateOmittedRange(item.omittedMessages, item, `${label}.omittedMessages`);
      equal(item.omittedMessages.startSeq, item.startSeq,
        `${label}.omittedMessages.startSeq must match reply startSeq`);
      if (seqs.length > 0) {
        requireValue(item.omittedMessages.endSeq < Math.min(...seqs),
          `${label}.omittedMessages must strictly precede retained messageIds`);
      } else {
        equal(item.omittedMessages.endSeq, item.endSeq,
          `${label}.omittedMessages.endSeq must cover reply endSeq when messageIds is empty`);
      }
      if (item.omittedActivity !== undefined) {
        requireValue(item.omittedMessages.endSeq < item.omittedActivity.startSeq,
          `${label}.omittedMessages and omittedActivity must be disjoint`);
      }
    }
    const allSeqs = [...seqs];
    if (item.omittedActivity !== undefined) allSeqs.push(item.omittedActivity.startSeq, item.omittedActivity.endSeq);
    if (item.omittedMessages !== undefined) allSeqs.push(item.omittedMessages.startSeq, item.omittedMessages.endSeq);
    equal(item.startSeq, Math.min(...allSeqs), `${label}.startSeq`);
    equal(item.endSeq, Math.max(...allSeqs), `${label}.endSeq`);
    return;
  }

  if (item.kind === 'updates') {
    keys(
      item,
      ['kind', 'id', 'startSeq', 'endSeq', 'totalSectionCount', 'visibleUpdateCount', 'failureCount', 'recentSenders', 'surfacedSectionIds'],
      ['pendingInputMessageId', 'surfacedTruncated'],
      label,
    );
    if (item.surfacedTruncated !== undefined) {
      requireValue(typeof item.surfacedTruncated === 'boolean', `${label}.surfacedTruncated must be boolean`);
    }
    nonNegInt(item.totalSectionCount, `${label}.totalSectionCount`);
    nonNegInt(item.visibleUpdateCount, `${label}.visibleUpdateCount`);
    nonNegInt(item.failureCount, `${label}.failureCount`);
    requireValue(item.totalSectionCount > 0, `${label}.totalSectionCount must be > 0`);
    requireValue(item.visibleUpdateCount <= item.totalSectionCount, `${label}.visibleUpdateCount exceeds totalSectionCount`);
    requireValue(item.failureCount <= item.visibleUpdateCount, `${label}.failureCount exceeds visibleUpdateCount`);
    if (item.pendingInputMessageId !== undefined) {
      requireValue(seqById.has(item.pendingInputMessageId), `${label}.pendingInputMessageId not in input.messages`);
    }
    requireValue(Array.isArray(item.recentSenders) && item.recentSenders.length <= 5,
      `${label}.recentSenders must be an array of at most 5 entries`);
    if (item.visibleUpdateCount === 0) {
      equal(item.recentSenders, [], `${label}.recentSenders must be empty when visibleUpdateCount is 0`);
    }
    const seenSenders = new Set();
    let senderCountSum = 0;
    for (const [si, sender] of item.recentSenders.entries()) {
      const sLabel = `${label}.recentSenders[${si}]`;
      keys(sender, ['kind', 'label', 'count'], ['agentId'], sLabel);
      requireValue(SENDER_KINDS.has(sender.kind), `${sLabel}.kind unknown: ${sender.kind}`);
      nonEmptyString(sender.label, `${sLabel}.label`);
      requireValue(Number.isInteger(sender.count) && sender.count >= 1, `${sLabel}.count must be >= 1`);
      if (sender.agentId !== undefined) nonEmptyString(sender.agentId, `${sLabel}.agentId`);
      const sKey = `${sender.kind}\0${sender.label}`;
      requireValue(!seenSenders.has(sKey), `${sLabel}: duplicate sender entry ${sender.kind}/${sender.label}`);
      seenSenders.add(sKey);
      senderCountSum += sender.count;
    }
    requireValue(senderCountSum <= item.visibleUpdateCount,
      `${label}.recentSenders count sum (${senderCountSum}) exceeds visibleUpdateCount (${item.visibleUpdateCount})`);
    requireValue(Array.isArray(item.surfacedSectionIds), `${label}.surfacedSectionIds must be an array`);
    for (const sid of item.surfacedSectionIds) nonEmptyString(sid, `${label}.surfacedSectionIds entry`);
    uniqueStrings(item.surfacedSectionIds, `${label}.surfacedSectionIds`);
    return;
  }

  keys(item, ['kind', 'id', 'startSeq', 'endSeq', 'messageId', 'noticeKind'], ['failureRun'], label);
  requireValue(seqById.has(item.messageId), `${label}.messageId ${item.messageId} not in input.messages`);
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
    uniqueStrings(item.failureRun.recordMessageIds, `${fLabel}.recordMessageIds`);
    equal(item.failureRun.recordMessageIds[0], item.messageId, `${fLabel}.recordMessageIds[0] must equal notice messageId`);
    requireValue(Array.isArray(item.failureRun.echoMessageIds)
      && item.failureRun.echoMessageIds.length === item.failureRun.foldedEchoCount,
      `${fLabel}.echoMessageIds length must match foldedEchoCount`);
    uniqueStrings(item.failureRun.echoMessageIds, `${fLabel}.echoMessageIds`);
    const recordSet = new Set(item.failureRun.recordMessageIds);
    const allSeqs = [];
    for (const id of item.failureRun.recordMessageIds) {
      requireValue(seqById.has(id), `${fLabel}.recordMessageIds unknown ${id}`);
      allSeqs.push(seqById.get(id));
    }
    for (const id of item.failureRun.echoMessageIds) {
      requireValue(seqById.has(id), `${fLabel}.echoMessageIds unknown ${id}`);
      requireValue(!recordSet.has(id), `${fLabel}.echoMessageIds overlaps recordMessageIds on ${id}`);
      allSeqs.push(seqById.get(id));
    }
    equal(item.startSeq, Math.min(...allSeqs), `${label}.startSeq`);
    equal(item.endSeq, Math.max(...allSeqs), `${label}.endSeq`);
  } else {
    const seq = seqById.get(item.messageId);
    equal(item.startSeq, seq, `${label}.startSeq`);
    equal(item.endSeq, seq, `${label}.endSeq`);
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

    keys(testCase.input, ['session', 'messages'], ['budget'], `${label}.input`);
    keys(testCase.input.session, ['agentId', 'parentAgentId', 'provider', 'promotedMessageIds'], ['streaming'], `${label}.input.session`);
    nonEmptyString(testCase.input.session.agentId, `${label}.input.session.agentId`);
    requireValue(
      testCase.input.session.parentAgentId === null
        || (typeof testCase.input.session.parentAgentId === 'string' && testCase.input.session.parentAgentId.trim().length > 0),
      `${label}.input.session.parentAgentId must be a non-empty string or null`,
    );
    nonEmptyString(testCase.input.session.provider, `${label}.input.session.provider`);
    requireValue(Array.isArray(testCase.input.session.promotedMessageIds), `${label}.input.session.promotedMessageIds must be an array`);
    uniqueStrings(testCase.input.session.promotedMessageIds, `${label}.input.session.promotedMessageIds`);
    if (testCase.input.session.streaming !== undefined) {
      requireValue(typeof testCase.input.session.streaming === 'boolean', `${label}.input.session.streaming must be boolean`);
    }

    const { messages } = testCase.input;
    requireValue(Array.isArray(messages) && messages.length > 0, `${label}.input.messages must be non-empty`);
    const seqById = new Map();
    for (const [mi, msg] of messages.entries()) {
      const mLabel = `${label}.input.messages[${mi}]`;
      keys(msg, ['id', 'seq', 'role', 'timestamp', 'contentBlocks'], ['metadata'], mLabel);
      nonEmptyString(msg.id, `${mLabel}.id`);
      requireValue(!seqById.has(msg.id), `${mLabel}: duplicate message id ${msg.id}`);
      seqById.set(msg.id, msg.seq);
      equal(msg.seq, mi, `${mLabel}.seq (dense 0..N-1)`);
      requireValue(ROLES.has(msg.role), `${mLabel}.role unknown: ${msg.role}`);
      nonEmptyString(msg.timestamp, `${mLabel}.timestamp`);
      requireValue(Array.isArray(msg.contentBlocks), `${mLabel}.contentBlocks must be an array`);
      for (const [bi, block] of msg.contentBlocks.entries()) object(block, `${mLabel}.contentBlocks[${bi}]`);
      if (msg.metadata !== undefined) object(msg.metadata, `${mLabel}.metadata`);
    }
    for (const pid of testCase.input.session.promotedMessageIds) {
      requireValue(seqById.has(pid), `${label}.input.session.promotedMessageIds contains unknown id ${pid}`);
    }
    if (testCase.input.budget !== undefined) {
      const bLabel = `${label}.input.budget`;
      keys(
        testCase.input.budget,
        ['maxBytes', 'mode', 'simulatedMessageBytes'],
        ['replaceFromSeq', 'initialPageLimit', 'initialEndSeq'],
        bLabel,
      );
      requireValue(Number.isInteger(testCase.input.budget.maxBytes) && testCase.input.budget.maxBytes > 0,
        `${bLabel}.maxBytes must be a positive integer`);
      requireValue(testCase.input.budget.mode === 'page' || testCase.input.budget.mode === 'timeline_delta',
        `${bLabel}.mode must be page or timeline_delta`);
      if (testCase.input.budget.mode === 'timeline_delta') {
        nonNegInt(testCase.input.budget.replaceFromSeq, `${bLabel}.replaceFromSeq`);
        requireValue(testCase.input.budget.replaceFromSeq < messages.length,
          `${bLabel}.replaceFromSeq must lie within input.messages`);
      } else {
        requireValue(testCase.input.budget.replaceFromSeq === undefined,
          `${bLabel}.replaceFromSeq is only valid in timeline_delta mode`);
      }
      if (testCase.input.budget.initialPageLimit !== undefined || testCase.input.budget.initialEndSeq !== undefined) {
        requireValue(testCase.input.budget.mode === 'timeline_delta',
          `${bLabel}.initialPageLimit/initialEndSeq require timeline_delta mode`);
        requireValue(Number.isInteger(testCase.input.budget.initialPageLimit) && testCase.input.budget.initialPageLimit >= 1,
          `${bLabel}.initialPageLimit must be >= 1`);
        nonNegInt(testCase.input.budget.initialEndSeq, `${bLabel}.initialEndSeq`);
        requireValue(testCase.input.budget.initialEndSeq < messages.length,
          `${bLabel}.initialEndSeq must lie within input.messages`);
      }
      object(testCase.input.budget.simulatedMessageBytes, `${bLabel}.simulatedMessageBytes`);
      for (const [mid, bytes] of Object.entries(testCase.input.budget.simulatedMessageBytes)) {
        requireValue(seqById.has(mid), `${bLabel}.simulatedMessageBytes references unknown message id ${mid}`);
        requireValue(Number.isInteger(bytes) && bytes > 0, `${bLabel}.simulatedMessageBytes.${mid} must be a positive integer`);
      }
    }

    keys(testCase.expect, ['items'], ['delivery', 'olderPageItems'], `${label}.expect`);
    if (testCase.expect.delivery !== undefined) {
      requireValue(testCase.input.budget?.mode === 'timeline_delta',
        `${label}.expect.delivery requires input.budget.mode === 'timeline_delta'`);
      const dLabel = `${label}.expect.delivery`;
      keys(testCase.expect.delivery, ['frameKind', 'hasOlder'], ['resumed', 'replaceFromSeq', 'nextCursorBeforeSeq'], dLabel);
      requireValue(testCase.expect.delivery.frameKind === 'timeline_delta' || testCase.expect.delivery.frameKind === 'snapshot',
        `${dLabel}.frameKind must be timeline_delta or snapshot`);
      requireValue(typeof testCase.expect.delivery.hasOlder === 'boolean', `${dLabel}.hasOlder must be boolean`);
      if (testCase.expect.delivery.frameKind === 'snapshot') {
        equal(testCase.expect.delivery.resumed, false, `${dLabel}.resumed must be false on reset snapshot`);
      } else {
        nonNegInt(testCase.expect.delivery.replaceFromSeq, `${dLabel}.replaceFromSeq`);
      }
      if (testCase.expect.delivery.nextCursorBeforeSeq !== undefined) {
        requireValue(testCase.expect.delivery.hasOlder === true,
          `${dLabel}.nextCursorBeforeSeq requires hasOlder: true`);
        nonNegInt(testCase.expect.delivery.nextCursorBeforeSeq, `${dLabel}.nextCursorBeforeSeq`);
        requireValue(testCase.expect.delivery.nextCursorBeforeSeq > 0
          && testCase.expect.delivery.nextCursorBeforeSeq <= testCase.expect.items[0].startSeq,
        `${dLabel}.nextCursorBeforeSeq must lie in (0, items[0].startSeq]`);
      }
    }
    requireValue(Array.isArray(testCase.expect.items) && testCase.expect.items.length > 0,
      `${label}.expect.items must be non-empty`);
    const itemIds = new Set();
    let prevNonSurfacedEnd = -1;
    let activeUpdates = null;
    const seenSurfacedForActive = [];
    const flushActiveUpdates = () => {
      if (!activeUpdates) return;
      equal(seenSurfacedForActive, activeUpdates.surfacedSectionIds,
        `${label}: surfaced replies after ${activeUpdates.id} must match its surfacedSectionIds in order`);
      activeUpdates = null;
      seenSurfacedForActive.length = 0;
    };
    for (const [ii, item] of testCase.expect.items.entries()) {
      validateItem(item, ii, seqById, messages.length - 1, label);
      requireValue(!itemIds.has(item.id), `${label}.expect.items[${ii}]: duplicate item id ${item.id}`);
      itemIds.add(item.id);
      if (item.kind === 'reply' && item.surfacedFrom !== undefined) {
        requireValue(activeUpdates !== null,
          `${label}.expect.items[${ii}]: surfaced reply ${item.id} must immediately follow its updates stub`);
        requireValue(item.startSeq >= activeUpdates.startSeq && item.endSeq <= activeUpdates.endSeq,
          `${label}.expect.items[${ii}]: surfaced reply [${item.startSeq}, ${item.endSeq}] must nest within ${activeUpdates.id} [${activeUpdates.startSeq}, ${activeUpdates.endSeq}]`);
        seenSurfacedForActive.push(item.surfacedFrom);
      } else {
        flushActiveUpdates();
        requireValue(item.startSeq > prevNonSurfacedEnd,
          `${label}.expect.items[${ii}]: non-surfaced items must be strictly ordered and non-overlapping (startSeq ${item.startSeq} <= previous endSeq ${prevNonSurfacedEnd})`);
        prevNonSurfacedEnd = item.endSeq;
        if (item.kind === 'updates') activeUpdates = item;
      }
    }
    flushActiveUpdates();

    if (testCase.expect.olderPageItems !== undefined) {
      requireValue(Array.isArray(testCase.expect.olderPageItems) && testCase.expect.olderPageItems.length > 0,
        `${label}.expect.olderPageItems must be a non-empty array`);
      requireValue(testCase.expect.delivery?.nextCursorBeforeSeq !== undefined,
        `${label}.expect.olderPageItems requires expect.delivery.nextCursorBeforeSeq`);
      const boundary = testCase.expect.delivery.nextCursorBeforeSeq;
      let prevOlderEnd = -1;
      for (const [oi, item] of testCase.expect.olderPageItems.entries()) {
        validateItem(item, oi, seqById, messages.length - 1, `${label}.olderPage`);
        requireValue(!itemIds.has(item.id), `${label}.expect.olderPageItems[${oi}]: duplicate item id ${item.id}`);
        itemIds.add(item.id);
        requireValue(item.endSeq < boundary,
          `${label}.expect.olderPageItems[${oi}]: older page item endSeq (${item.endSeq}) must be < nextCursorBeforeSeq (${boundary})`);
        if (!(item.kind === 'reply' && item.surfacedFrom !== undefined)) {
          requireValue(item.startSeq > prevOlderEnd,
            `${label}.expect.olderPageItems[${oi}]: older page items must be strictly ordered`);
          prevOlderEnd = item.endSeq;
        }
      }
    }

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
