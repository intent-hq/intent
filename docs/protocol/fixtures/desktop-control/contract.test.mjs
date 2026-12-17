// Static checks of the shipped contract's examples. Component tests must execute
// these cases against real code; this suite is not runtime/native evidence.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');
const [fixture, doc, catalog, events, eventDoc, routing] = await Promise.all([
  read('./lifecycle.json').then(JSON.parse),
  read('../../methods/desktop.md'),
  read('../../05-method-catalog.md'),
  read('../../event-types.json').then(JSON.parse),
  read('../../06-events.md'),
  read('../../workspace-routing.md'),
]);
const errorCatalog = await read('../../09-error-codes.md');
const byId = id => {
  const entry = [...fixture.cases, ...fixture.races].find(c => c.id === id);
  assert.ok(entry, `missing required acceptance scenario: ${id}`);
  return entry;
};
const expected = id => byId(id).expect;

function validateState(state) {
  if (state.status === 'active') {
    assert.equal(typeof state.sessionId, 'string');
    assert.equal(typeof state.computerName, 'string');
    assert.equal(state.hint, fixture.releaseHint);
  } else {
    assert.ok(['inactive', 'pending_permission'].includes(state.status));
    assert.equal(Object.hasOwn(state, 'hint'), false);
    assert.equal(Object.hasOwn(state, 'sessionId'), false);
    if (state.status === 'pending_permission') assert.equal(typeof state.requestId, 'string');
  }
}

test('shipped contract has catalog, routing and event documentation', () => {
  assert.equal(fixture.status, 'shipped-static-examples');
  assert.deepEqual(fixture.platforms, ['macos', 'windows']);
  assert.deepEqual(fixture.capability, { desktopControl: 1 });
  assert.match(doc, /shipped additive contract/);
  assert.doesNotMatch(doc, /prepared additive contract|not implemented or qualified/);
  assert.match(doc, /Linux is\s+not supported/);
  for (const method of fixture.routerMethods) {
    assert.ok(doc.includes(`| ${method} |`), method);
    assert.ok(routing.includes(`\`${method}\``), method);
  }
  assert.match(catalog, /\| desktop \| 5 \| getState, pushFrame, respondPermission, revoke, setPermission —/);
  assert.deepEqual(fixture.reverseMethods, ['desktop.control']);
  assert.match(catalog, /- `desktop.control` —/);
  for (const type of fixture.eventTypes) {
    assert.ok(events.types.includes(type), type);
    assert.ok(doc.includes(type), type);
    assert.ok(eventDoc.includes(type), type);
  }
  const ids = [...fixture.cases, ...fixture.races].map(c => c.id);
  assert.equal(new Set(ids).size, ids.length);
});

test('start examples distinguish pending, fresh activation and already-granted activation', () => {
  const pending = expected('start-unremembered');
  const repeated = expected('start-pending-again');
  assert.equal(pending.result.status, 'pending_permission');
  assert.deepEqual(pending.result, repeated.result);
  assert.equal(pending.promptCount, 1);
  assert.equal(repeated.promptCount, 0);
  assert.equal(repeated.executionAllowed, false);
  assert.equal(Object.hasOwn(repeated.result, 'alreadyGranted'), false);
  for (const [id, alreadyGranted] of [['start-remembered', false], ['start-active-again', true]]) {
    const c = expected(id);
    validateState(c.result);
    assert.equal(c.localReady, true);
    assert.equal(c.result.alreadyGranted, alreadyGranted);
    assert.equal(c.startToastCount, alreadyGranted ? 0 : 1);
  }
  assert.equal(expected('start-active-again').result.message, 'Control is already granted');
  assert.ok(doc.includes(fixture.releaseHint));
});

test('end results separate teardown, no-op, withdrawal and errors', () => {
  assert.deepEqual(expected('end-active').result, { ended: true, withdrawn: false });
  assert.equal(expected('end-active').localTeardownConfirmed, true);
  assert.deepEqual(expected('end-inactive').result, { ended: false, withdrawn: false });
  assert.deepEqual(expected('withdraw-pending').result, { ended: false, withdrawn: true });
  assert.equal(Object.hasOwn(expected('end-failed'), 'result'), false);
  assert.equal(expected('end-failed').error.data.code, 'desktop-execution-failed');
  assert.equal(expected('stale-approval-after-withdrawal').error.data.code, 'desktop-stale-request');
  assert.equal(expected('stale-approval-after-withdrawal').remembered, false);
});

test('error examples reject forged ownership, fallback routing and false action success', () => {
  assert.equal(expected('forged-agent-id').error.data.code, 'invalid-params');
  assert.equal(expected('foreign-primary-approval').error.code, -32003);
  for (const id of ['primary-offline', 'primary-incapable', 'desktop-owned-by-other-backend', 'native-not-ready']) {
    assert.equal(expected(id).fallbackClientSelected, false);
    assert.equal(Object.hasOwn(expected(id), 'result'), false);
  }
  for (const c of fixture.cases.filter(c => c.expect.error)) {
    assert.equal(Object.hasOwn(c.expect, 'result'), false, c.id);
    assert.ok(doc.includes(`\`${c.expect.error.data.code}\``) || ['forbidden', 'invalid-params'].includes(c.expect.error.data.code), c.id);
    if (c.call.binding && !c.call.binding.endsWith('Control')) {
      assert.ok(['not_started', 'partial', 'unknown'].includes(c.expect.error.data.execution), c.id);
    }
  }
  assert.equal(expected('input-transport-timeout').retry, false);
  assert.equal(expected('partial-drag').heldInputReleased, true);
});

test('race fixtures retain early grants, invalidate late grants and respect local Stop', () => {
  const grant = byId('grant-before-turn-end');
  assert.ok(grant.steps.indexOf('local-ready') < grant.steps.indexOf('queue-grant'));
  assert.ok(grant.steps.indexOf('queue-grant') < grant.steps.indexOf('end-turn'));
  assert.ok(grant.steps.indexOf('end-turn') < grant.steps.indexOf('deliver-grant'));
  assert.equal(grant.expect.wakeCount, 1);
  assert.equal(grant.expect.concurrentTurns, false);
  assert.equal(expected('stop-before-grant-delivery').activeGrantDelivered, false);
  assert.equal(expected('withdraw-before-ready').activationAccepted, false);
  assert.equal(expected('primary-change').activationAccepted, false);
  assert.equal(expected('stop-offline').remembered, true);
  assert.equal(expected('stop-offline').overlayVisible, false);
  for (const id of ['stop-offline', 'lease-expiry']) {
    assert.equal(expected(id).queuedInputExecuted, false);
    assert.equal(expected(id).automaticRestart, false);
  }
  assert.equal(expected('ordinary-turn-boundary').state.status, 'active');
  assert.equal(expected('agent-termination').state.status, 'inactive');
  assert.equal(expected('permission-off-while-active').state.status, 'active');
  assert.equal(expected('permission-off-while-active').remembered, false);
});

test('active snapshot hints cannot survive revocation in any example', () => {
  for (const c of [...fixture.cases, ...fixture.races]) {
    for (const state of [c.expect.after, c.expect.state].filter(Boolean)) validateState(state);
  }
  assert.throws(() => validateState({ status: 'inactive', hint: fixture.releaseHint }));
  assert.throws(() => validateState({ status: 'active', sessionId: 'a', computerName: 'Studio' }));
});

test('capture and click fixtures exercise mixed DPI, negative origins, right click and successful-only pulse', () => {
  const capture = expected('mixed-dpi-screenshot');
  assert.equal(capture.overlayExcluded, true);
  assert.equal(capture.pulseCount, 1);
  assert.equal(expected('screenshot-save-failure').pulseCount, 0);
  const { displays, layoutId } = capture.result;
  assert.equal(new Set(displays.map(d => d.displayId)).size, displays.length);
  assert.ok(displays.some(d => d.originX < 0));
  assert.ok(new Set(fixture.displaySelection.lists.at(-1).result.displays.map(d => d.scaleFactor)).size > 1);
  for (const d of displays) {
    assert.ok(Number.isInteger(d.width) && d.width > 0);
    assert.ok(Number.isInteger(d.height) && d.height > 0);
    assert.ok(Number.isFinite(d.scaleFactor) && d.scaleFactor > 0);
    assert.equal(d.mimeType, 'image/png');
    assert.equal(d.url, `workspace-asset://ws-a/${d.assetId}`);
  }
  const click = byId('right-double-click').call.args;
  const display = displays.find(d => d.displayId === click.displayId);
  assert.ok(display);
  assert.equal(click.layoutId, layoutId);
  assert.ok(click.x >= 0 && click.x < display.width && click.y >= 0 && click.y < display.height);
  assert.equal(click.button, 'right');
  assert.equal(click.clickCount, 2);
});

test('deadline wire contract supplies a local ticket instead of requiring an undefined clock calibration', () => {
  assert.match(doc, /\| `prepareCommand` \|/);
  assert.match(doc, /\| `execute` \| `computerId, sessionId, commandId, sequence, deadlineId`/);
  assert.match(doc, /expiresInMs: 10000/);
  assert.doesNotMatch(doc, /desktop-clock-uncertain/);
});

test('prepared deadline wire exchange correlates a single retained action and ticket', () => {
  const { prepare, prepared, execute } = fixture.deadlines.wire;
  assert.equal(prepare.method, 'desktop.control');
  assert.equal(execute.method, 'desktop.control');
  assert.equal(prepare.params.operation, 'prepareCommand');
  assert.equal(execute.params.operation, 'execute');
  assert.equal(prepared.id, prepare.id);
  assert.equal(prepared.result.expiresInMs, 10000);
  assert.equal(execute.params.deadlineId, prepared.result.deadlineId);
  for (const key of ['workspaceId', 'agentId', 'principalId', 'connectionEpoch', 'computerId', 'sessionId', 'commandId', 'sequence']) {
    assert.deepEqual(prepare.params[key], execute.params[key], key);
  }
  for (const key of ['commandId', 'sequence']) assert.equal(prepared.result[key], execute.params[key]);
  assert.ok(prepare.params.action);
  assert.equal(Object.hasOwn(execute.params, 'action'), false);
  assert.equal(Object.hasOwn(execute.params, 'expiresAt'), false);
});

// Arithmetic oracle for prepared examples, not a native executor implementation.
function deadlineOutcome(c) {
  if (c.clockSafe === false || c.executeMonoMs < c.preparedMonoMs) {
    return ['desktop-deadline-unavailable', 'not_started'];
  }
  if (!c.knownTicket || c.consumed || c.bindingMatches === false) {
    return ['desktop-stale-command', 'not_started'];
  }
  if (c.executeMonoMs - c.preparedMonoMs >= 10000) {
    return ['desktop-command-expired', c.stepsCompleted > 0 ? 'partial' : 'not_started'];
  }
  return ['execute', undefined];
}

test('deadline examples cover skew, latency, exact expiry, missing tickets and invalid clocks', () => {
  const cases = fixture.deadlines.cases;
  assert.equal(new Set(cases.map(c => c.id)).size, cases.length);
  for (const c of cases) assert.deepEqual(deadlineOutcome(c), [c.expect, c.execution], c.id);
  const select = id => {
    const c = cases.find(c => c.id === id);
    assert.ok(c, id);
    return c;
  };
  assert.equal(select('opposite-clock-skew').expect, 'execute');
  assert.equal(select('wall-clock-jump').expect, 'execute');
  const latency = select('response-and-transit-latency');
  assert.equal(latency.executeMonoMs - latency.preparedMonoMs, latency.responseLatencyMs + latency.executeTransitMs);
  assert.deepEqual(deadlineOutcome({ ...latency, executeMonoMs: latency.executeMonoMs + 1 }), ['desktop-command-expired', 'not_started']);
  assert.equal(select('exact-expiry').expect, 'desktop-command-expired');
  assert.equal(select('expiry-between-drag-steps').execution, 'partial');
  assert.equal(select('unprepared-ticket').expect, 'desktop-stale-command');
  assert.equal(select('consumed-ticket-replay').expect, 'desktop-stale-command');
  assert.equal(select('connection-replaced').expect, 'desktop-stale-command');
  assert.equal(select('monotonic-regression').expect, 'desktop-deadline-unavailable');
  assert.equal(select('resume-without-safe-clock').expect, 'desktop-deadline-unavailable');
  // Changing a peer's UTC clock must never extend the native deadline.
  assert.deepEqual(deadlineOutcome({ ...select('queued-too-long'), daemonWallMs: 0, executorWallMs: 0 }), ['desktop-command-expired', 'not_started']);
});

test('offline Stop records an authenticated terminal report and the required rescission wake', () => {
  assert.match(doc, /### Offline Stop reconciliation/);
  const stopped = expected('stop-offline');
  assert.equal(stopped.reconciliationAuthenticated, true);
  assert.equal(stopped.wake.message, 'Desktop control permission was rescinded by the user. Respect the interruption; do not automatically restart or retry desktop control.');
  assert.equal(stopped.wake.outcome, 'revoked');
  assert.deepEqual(stopped.wake.state, { status: 'inactive' });
  assert.equal(stopped.automaticRestart, false);
});

test('terminal Stop wire examples preserve the old authenticated tuple on a new connection', () => {
  const { retained, request, cases } = fixture.stopReports;
  assert.equal(request.method, 'desktop.revoke');
  assert.equal(request.params.reason, 'user_stop');
  assert.equal(request.params.workspaceId, retained.workspaceId);
  assert.equal(request.params.sessionId, retained.sessionId);
  for (const key of ['computerId', 'connectionEpoch', 'stopReportToken']) {
    assert.equal(request.params.stopReport[key], retained[key]);
  }
  assert.equal(Buffer.from(retained.stopReportToken, 'base64url').length, 32);
  assert.match(doc, /leaseMs: 15000, stopReportToken/);
  assert.equal(new Set(cases.map(c => c.id)).size, cases.length);
  for (const c of cases) {
    assert.notEqual(c.transportEpoch, retained.connectionEpoch, c.id);
    assert.equal(c.expect.resurrected, false, c.id);
    const authorized = c.principalId === retained.principalId && c.tokenMatches !== false;
    if (!authorized) {
      assert.equal(c.expect.error.code, -32003, c.id);
      assert.equal(Object.hasOwn(c.expect, 'result'), false, c.id);
      assert.equal(c.expect.newWakeCount, 0, c.id);
      continue;
    }
    assert.equal(c.expect.result.revoked, false, c.id);
    assert.equal(c.expect.result.reported, !c.alreadyReported, c.id);
    assert.equal(c.expect.remembered, true, c.id);
    assert.equal(c.expect.newWakeCount, c.alreadyReported || c.agentCompleted ? 0 : 1, c.id);
    const notification = c.expect.wake ?? c.expect.conversationNotification;
    if (notification) {
      assert.ok(notification.message.startsWith(fixture.stopReports.rescissionMessage), c.id);
      assert.equal(notification.sessionId, retained.sessionId, c.id);
      assert.equal(notification.outcome, 'revoked', c.id);
      assert.deepEqual(notification.state, { status: 'inactive' }, c.id);
      assert.equal(JSON.stringify(notification).includes(retained.stopReportToken), false, c.id);
    }
    validateState(c.expect.currentState);
    assert.equal(c.expect.currentState.status, c.successor ? 'active' : 'inactive', c.id);
    if (c.successor) {
      assert.equal(c.expect.currentState.sessionId, c.successor);
      assert.ok(notification.message.includes(`newer explicit session ${c.successor} is unchanged`));
    }
  }
  const byReportId = id => {
    const c = cases.find(c => c.id === id);
    assert.ok(c, id);
    return c;
  };
  assert.equal(byReportId('reconnect-after-disconnected').expect.replacesUndelivered, true);
  assert.equal(byReportId('reconnect-after-lease-expired-delivered').expect.replacesUndelivered, false);
  assert.equal(byReportId('retry-after-lost-ack').expect.newWakeCount, 0);
  assert.equal(byReportId('duplicate-with-different-report-id').expect.newWakeCount, 0);
  assert.equal(byReportId('restart-keeps-report-only').expect.currentState.status, 'inactive');
  assert.ok(byReportId('terminal-agent-not-restarted').expect.conversationNotification);
});

test('ambiguous not-found retains terminal Stop reports until authenticated acknowledgement or explicit local discard', () => {
  assert.ok(doc.includes('An ambiguous `not-found` response never authorizes local deletion'));
  assert.ok(!doc.includes('discards the orphaned report'));
});

test('retention examples cannot distinguish hidden from deleted targets or lose reports during access loss', () => {
  const { ambiguousResponse, cases } = fixture.stopReportRetention;
  assert.equal(ambiguousResponse.error.code, -32602);
  assert.equal(ambiguousResponse.error.data.code, 'not-found');
  assert.equal(new Set(cases.map(c => c.id)).size, cases.length);
  for (const c of cases) {
    let queued = true;
    for (const step of c.steps) {
      const acknowledged = ['ack-first', 'ack-duplicate'].includes(step.response);
      const explicitDiscard = step.localAction === 'discard-undelivered-notification' && step.userInitiated === true;
      if (acknowledged || explicitDiscard) queued = false;
      assert.equal(step.expectQueued, queued, `${c.id}: ${step.response ?? step.localAction}`);
      assert.equal(step.expectWakeCount, step.response === 'ack-first' ? 1 : 0, c.id);
      if (step.response === 'not-found') {
        assert.equal(step.expectQueued, true, c.id);
        assert.equal(Object.hasOwn(step, 'deletionAcknowledged'), false, c.id);
      }
    }
    assert.equal(c.expectReportId, c.initialReportId, c.id);
    assert.equal(c.expectSessionResurrected, false, c.id);
  }
  const select = id => {
    const c = cases.find(c => c.id === id);
    assert.ok(c, id);
    return c;
  };
  const restored = select('access-lost-then-restored');
  assert.equal(restored.steps.at(-1).accessRestored, true);
  assert.equal(restored.steps.at(-1).expectWakeCount, 1);
  assert.equal(restored.expectRemembered, true);
  assert.deepEqual(restored.steps[0], select('deleted-target-stays-ambiguous').steps[0]);
  const cleanup = select('deleted-target-explicit-local-cleanup');
  assert.equal(cleanup.expectDeliveryAcknowledged, false);
  assert.equal(cleanup.expectSuccessorUnchanged, true);
  assert.equal(select('lost-ack-then-duplicate-ack').expectDeliveryAcknowledged, true);
  assert.equal(select('auth-failure-and-signout-retain').steps.at(-1).expectQueued, true);
});

test('desktop ownership uses the persisted workspace owner rather than a manager or message sender', () => {
  assert.ok(doc.includes('workspace.owner_principal_id'));
  assert.ok(doc.includes('require_agent_owner'));
  assert.ok(doc.includes('Owner changes invalidate pending requests and active sessions'));
});

test('ownership boundary examples reject every identity fallback and invalidate old authority', () => {
  const { source, cases } = fixture.desktopOwners;
  assert.equal(source, 'workspace.owner_principal_id');
  assert.equal(new Set(cases.map(c => c.id)).size, cases.length);
  for (const c of cases) {
    const allowed = Boolean(c.workspaceOwner) && c.workspaceOwner === c.connectionPrincipal;
    assert.equal(c.expect.allowed, allowed, c.id);
    assert.equal(c.expect.fallbackSelected, false, c.id);
    if (allowed) assert.equal(c.expect.boundPrincipal, c.workspaceOwner, c.id);
    else assert.equal(c.expect.errorCode, 'forbidden', c.id);
    if (c.originalOwner) {
      assert.notEqual(c.workspaceOwner, c.originalOwner, c.id);
      assert.equal(c.expect.reason, 'owner_changed', c.id);
      assert.equal(c.expect.grantTransferred, false, c.id);
      if (c.stage === 'decision') assert.equal(c.expect.requestInvalidated, true, c.id);
      else {
        assert.deepEqual(c.expect.state, { status: 'inactive' }, c.id);
        validateState(c.expect.state);
      }
    }
    if (c.rememberedGrantPrincipal) {
      assert.notEqual(c.workspaceOwner, c.rememberedGrantPrincipal);
      assert.equal(c.expect.rememberedConsentApplies, false);
      assert.equal(c.expect.status, 'pending_permission');
    }
  }
  for (const id of ['workspace-owner-primary', 'delegate-uses-own-workspace-owner', 'manager-is-not-owner', 'administrator-is-not-owner', 'message-sender-is-not-owner', 'missing-persisted-owner', 'owner-changed-before-decision', 'owner-changed-before-renew', 'owner-changed-before-action', 'new-owner-needs-own-consent']) {
    assert.ok(cases.some(c => c.id === id), id);
  }
});

test('desktop feature is documented in settings, default on and independent of consent and capabilities', async () => {
  const settings = await read('../../methods/settings.md');
  assert.ok(doc.includes('agentFeatures.desktopControl'));
  assert.ok(settings.includes('**Desktop control agent feature:** `agentFeatures.desktopControl` *(boolean, default `true`'));
  const feature = fixture.agentFeature;
  assert.equal(feature.path, 'agentFeatures.desktopControl');
  assert.equal(feature.defaultValue, true);
  assert.equal(feature.label, 'Desktop control');
  assert.equal(feature.capabilityGrantsConsent, false);
  assert.equal(feature.defaultGrantsConsent, false);
});

test('new sessions and delegates capture defaults while persisted feature snapshots survive setting changes', () => {
  const cases = fixture.agentFeature.sessions;
  for (const c of cases) {
    const captured = (c.persisted ?? c.atCreation).desktopControl ?? true;
    assert.equal(c.expectEffective, captured, c.id);
    assert.equal(c.expectConsentGranted, false, c.id);
  }
  for (const id of ['omitted-settings', 'explicit-off', 'existing-on-after-disable', 'existing-off-after-enable', 'new-session-after-disable', 'delegate-after-disable', 'recreated-bridge-preserves-off', 'legacy-snapshot-missing-key']) {
    assert.ok(cases.some(c => c.id === id), id);
  }
});

test('disabled desktop denies every acquisition and action while cleanup remains authorized', () => {
  const { disabled } = fixture.agentFeature;
  assert.equal(disabled.namespaceAdvertised, false);
  assert.equal(disabled.operationalHelpAvailable, false);
  for (const method of ['startControl', 'listDisplay', 'screenshot', 'click', 'type', 'keypress', 'scroll', 'drag']) {
    const c = disabled.calls.find(c => c.method === method);
    assert.ok(c, method);
    assert.equal(c.forgedDispatchDenied, true);
    assert.equal(c.expectNativeDispatchCount, 0);
    assert.equal(c.expectPromptCount, 0);
  }
  assert.deepEqual(disabled.cleanup, ['endControl', 'desktop.revoke', 'terminal-stop-report', 'native-stop', 'lease-teardown']);
  assert.equal(disabled.cleanupBypassesCallerAuthority, false);
  assert.equal(disabled.settingChangeRevokesExistingSession, false);
  assert.equal(disabled.rememberedConsentOverridesFeature, false);
});

test('desktop consent and release hints survive unrelated feature toggles', () => {
  for (const c of fixture.agentFeature.independence) {
    assert.equal(c.structuredQuestions, false);
    assert.equal(c.stateSnapshot, false);
    assert.equal(c.expectDesktopConsentAvailable, true, c.id);
    assert.equal(c.expectAutomaticSnapshot, false);
    for (const surface of ['startHint', 'grantHint', 'helpHint', 'explicitSnapshotHint']) {
      assert.equal(c[surface], fixture.releaseHint, `${c.id}: ${surface}`);
    }
  }
  assert.ok(fixture.agentFeature.independence.some(c => c.isDelegate));
});

test('unassigned desktop consent claims the shared primary atomically, without first-connected authority', () => {
  assert.ok(doc.includes('first-connected fallback is not an assignment'));
  assert.ok(doc.includes('claimsPrimary: boolean'));
  assert.ok(doc.includes('same transaction'));
  assert.ok(doc.includes('Remembered consent never silently claims an unassigned workspace'));
});

test('primary-claim examples preserve assignments and permit only one authenticated winning candidate', () => {
  const { scenarios, prompt, agentPending } = fixture.primaryClaims;
  assert.equal(prompt.claimsPrimary, true);
  assert.equal(agentPending.requestId, prompt.requestId);
  assert.equal(Object.hasOwn(agentPending, 'computerName'), false);
  validateState(agentPending);
  for (const c of scenarios) {
    let primary = c.initialPin ?? c.activeClient ?? c.agentTabHost;
    let generation = 0;
    let finished = false;
    let winner;
    const denied = new Set();
    for (const step of c.steps) {
      if (step.kind === 'assignment-change') { primary = step.clientId; generation++; }
      if (step.kind === 'owner-change') { generation++; }
      if (step.kind === 'deny') denied.add(step.clientId);
      if (step.kind !== 'allow') continue;
      const candidate = c.candidates.find(x => x.clientId === step.clientId);
      const authorized = candidate && candidate.principalId === c.owner && candidate.connected && candidate.capable;
      const wins = Boolean(authorized && !primary && !finished && generation === 0 && !denied.has(step.clientId) && !step.transactionFails);
      assert.equal(step.expectWinner, wins, c.id);
      if (wins) { winner = step.clientId; primary = winner; finished = true; }
      assert.equal(step.expectGrantSaved, wins && step.remember, c.id);
    }
    assert.equal(c.expectPrimary, primary ?? null, c.id);
    assert.equal(c.expectWinner, winner ?? null, c.id);
    assert.equal(c.expectActivationCount, winner && !c.nativeFailure ? 1 : 0, c.id);
    assert.equal(c.expectTakeover, false, c.id);
  }
  for (const id of ['first-connected-is-not-assigned', 'simultaneous-allows', 'deny-one-allow-other', 'all-deny', 'saved-offline-pin', 'agent-hidden-tab-host', 'active-desktop', 'foreign-principal', 'owner-changed', 'explicit-pin-race', 'tab-claim-race', 'disconnected-candidate', 'remembered-unassigned-still-prompts', 'native-failure-keeps-selection']) {
    assert.ok(scenarios.some(c => c.id === id), id);
  }
});

test('primary sidebar selection remains discoverable while machine labels follow actual activity', () => {
  for (const c of fixture.primaryClaims.sidebar) {
    assert.equal(c.expectMenuVisible, true, c.id);
    assert.equal(c.expectMenuEnabled, c.authorized && c.available && !c.currentClientSelected, c.id);
    assert.equal(c.expectLabelVisible, Boolean(c.activeClient || c.agentTabHost), c.id);
    assert.equal(c.expectLabelClient, c.activeClient ?? c.agentTabHost ?? null, c.id);
  }
});

test('display enumeration is a gated metadata-only binding and screenshots no longer capture every display', () => {
  assert.ok(doc.includes('ws.desktop.listDisplay()'));
  assert.ok(!doc.includes('Capture every attached supported display'));
  const { lists, gateFailures } = fixture.displaySelection;
  assert.deepEqual(lists.map(c => c.result.displays.length), [0, 1, 2]);
  for (const c of lists) {
    assert.equal(typeof c.result.layoutId, 'string');
    assert.equal(new Set(c.result.displays.map(d => d.displayId)).size, c.result.displays.length);
    for (const d of c.result.displays) {
      assert.ok(Number.isInteger(d.width) && d.width > 0);
      assert.ok(Number.isInteger(d.height) && d.height > 0);
      assert.ok(Number.isFinite(d.originX) && Number.isFinite(d.originY));
      assert.ok(Number.isFinite(d.scaleFactor) && d.scaleFactor > 0);
      for (const key of ['assetId', 'url', 'mimeType', 'image']) assert.equal(Object.hasOwn(d, key), false);
    }
    assert.deepEqual(c.expectEffects, { capture: 0, input: 0, assets: 0, pulse: 0 });
  }
  for (const c of gateFailures) {
    assert.equal(c.expectMetadataDispatch, 0, c.id);
    assert.equal(c.expectAutoStart, false, c.id);
  }
});

test('all display-coordinate actions require explicit selection on multiple monitors and reject before effects', () => {
  const { selectionError } = fixture.displaySelection;
  const cases = fixture.displaySelection.cases.flatMap(c => c.actions.map(action => ({ ...c, action })));
  assert.equal(selectionError.code, -32602);
  assert.equal(selectionError.data.code, 'desktop-display-selection-required');
  assert.equal(selectionError.data.execution, 'not_started');
  assert.ok(selectionError.data.detail.includes('ws.desktop.listDisplay()'));
  assert.ok(selectionError.data.detail.includes('ask the user'));
  for (const c of cases) {
    const available = c.displays;
    const layoutStale = c.suppliedLayout && c.suppliedLayout !== c.layout;
    const code = layoutStale ? 'desktop-stale-layout'
      : available.length === 0 ? 'desktop-display-unavailable'
      : c.displayId === undefined && available.length > 1 ? 'desktop-display-selection-required'
      : c.displayId !== undefined && !available.includes(c.displayId) ? 'desktop-display-unavailable'
      : c.changedBeforeExecute ? 'desktop-stale-layout' : undefined;
    assert.equal(c.expectError, code, c.id);
    if (code) {
      assert.deepEqual(c.expectEffects, { capture: 0, input: 0, assets: 0, pulse: 0 }, c.id);
      assert.equal(c.expectFallback, false, c.id);
    } else {
      assert.equal(c.expectSelectedId, c.displayId ?? available[0], c.id);
      assert.equal(c.expectSelectedOnly, true, c.id);
    }
  }
  for (const action of ['screenshot', 'move', 'click', 'scroll', 'drag']) {
    assert.ok(cases.some(c => c.action === action && c.expectError === 'desktop-display-selection-required'));
    assert.ok(cases.some(c => c.action === action && c.expectSelectedId && c.displayId === undefined));
  }
});

test('explicit screenshots capture one selected monitor while mixed-DPI metadata describes the whole layout', () => {
  const c = byId('mixed-dpi-screenshot');
  assert.equal(c.call.args.displayId, 'display-left');
  assert.deepEqual(c.expect.result.displays.map(d => d.displayId), ['display-left']);
  const { displays, layoutId } = fixture.displaySelection.lists.at(-1).result;
  assert.equal(c.expect.result.layoutId, layoutId);
  assert.ok(new Set(displays.map(d => d.scaleFactor)).size > 1);
  assert.ok(displays.some(d => d.displayId === 'display-main'));
  assert.ok(displays.some(d => d.originX < 0));
});

// Prepared examples describe obligations; component tests exercise real execution.
test('cursor move is button-free and uses the existing desktop execution safeguards', () => {
  const move = fixture.cursorMove;
  assert.equal(move.binding, 'ws.desktop.move');
  assert.equal(move.actionKind, 'move');
  assert.deepEqual(move.requiredArguments, ['x', 'y', 'layoutId']);
  assert.deepEqual(move.optionalArguments, ['displayId', 'windowId']);
  assert.deepEqual(move.result, { ok: true });
  assert.equal(move.buttonEvents, 0);
  assert.equal(move.implicitStart, false);
  assert.ok(doc.includes('ws.desktop.move(args)'));
  assert.ok(doc.includes('{ kind: "move", x, y, layoutId, displayId?, windowId? }'));
  for (const key of ['button', 'clickCount', 'from', 'to', 'agentId', 'clientId', 'sessionId'])
    assert.ok(move.forbiddenArguments.includes(key));
  for (const c of move.cases) {
    assert.deepEqual(c.expectResult, { ok: true });
    assert.equal(c.expectButtonEvents, 0);
    assert.ok(c.args.x >= 0 && c.args.y >= 0 && c.args.layoutId);
  }
  for (const id of ['inactive', 'revoked', 'missing-layout', 'nonfinite', 'negative', 'out-of-bounds', 'button-argument', 'stale-layout', 'multiple-without-id', 'missing-display']) {
    const c = move.refusals.find(c => c.id === id);
    assert.ok(c, id);
    assert.equal(c.execution, 'not_started');
    assert.equal(c.nativeMoves, 0);
    assert.equal(c.buttonEvents, 0);
  }
});

const windowReasons = ['window_unavailable', 'not_frontmost', 'outside_window', 'obscured', 'not_focused'];
const coordinateActions = ['move', 'click', 'scroll', 'drag'];

function inside(w, p) {
  return w.x <= p.x && p.x < w.x + w.width && w.y <= p.y && p.y < w.y + w.height;
}

// Reference model of the documented check order; component tests run the real executor.
function targetReason(state, action, args) {
  const target = state.windows.find(w => w.windowId === args.windowId);
  if (!target) return 'window_unavailable';
  if (target.pid !== state.frontmostPid) return 'not_frontmost';
  if (!coordinateActions.includes(action)) return undefined;
  const point = action === 'drag' ? args.from : { x: args.x, y: args.y };
  if (!inside(target, point)) return 'outside_window';
  const topmost = state.windows.find(w => inside(w, point));
  return topmost.windowId === args.windowId ? undefined : 'obscured';
}

test('screenshots describe the frontmost app and visible windows front-to-back without Intent overlays', () => {
  const { screenshot, overlayWindowIds } = fixture.windowTargeting;
  assert.ok(doc.includes('### Window metadata and targeted actions'));
  assert.ok(doc.includes('windows: WindowMetadata[];'));
  assert.ok(doc.includes('frontmost?: FrontmostApp;'));
  const [display] = screenshot.displays;
  assert.equal(screenshot.displays.length, 1);
  const ids = screenshot.windows.map(w => w.windowId);
  assert.equal(new Set(ids).size, ids.length);
  for (const id of overlayWindowIds) assert.ok(!ids.includes(id), id);
  for (const w of screenshot.windows) {
    assert.ok(typeof w.windowId === 'string' && w.windowId.length > 0);
    assert.ok(typeof w.appName === 'string' && w.appName.length > 0);
    assert.ok(Number.isInteger(w.pid) && w.pid > 0);
    for (const k of ['x', 'y']) assert.ok(Number.isInteger(w[k]));
    for (const k of ['width', 'height']) assert.ok(Number.isInteger(w[k]) && w[k] > 0);
    assert.equal(typeof w.focused, 'boolean');
    if (Object.hasOwn(w, 'title')) assert.ok(w.title.length > 0);
    for (const v of Object.values(w)) assert.notEqual(v, null);
    const intersects = w.x < display.width && w.x + w.width > 0 && w.y < display.height && w.y + w.height > 0;
    assert.ok(intersects, w.windowId);
  }
  assert.ok(screenshot.windows.some(w => w.x < 0 || w.x + w.width > display.width), 'frames are not clipped');
  const focused = screenshot.windows.filter(w => w.focused);
  assert.equal(focused.length, 1);
  assert.equal(focused[0].windowId, screenshot.frontmost.windowId);
  assert.equal(focused[0].pid, screenshot.frontmost.pid);
  assert.equal(screenshot.windows[0].windowId, screenshot.frontmost.windowId, 'first entry is topmost');
});

test('windowId targets refuse in the documented order and inject nothing on mismatch', () => {
  const { error, cases, states, untargeted } = fixture.windowTargeting;
  assert.equal(error.code, -32602);
  assert.equal(error.data.code, 'desktop-target-mismatch');
  assert.equal(error.data.execution, 'not_started');
  assert.ok(error.data.detail.includes('ws.desktop.focusWindow({ windowId })'));
  assert.ok(doc.includes(error.data.detail));
  for (const c of cases) {
    const state = states[c.state];
    assert.ok(state, c.id);
    const reason = targetReason(state, c.action, c.args);
    assert.equal(c.expectReason, reason ?? null, c.id);
    if (reason) {
      assert.equal(c.expectExecution, 'not_started', c.id);
      assert.deepEqual(c.expectEffects, { input: 0, focusChanges: 0 }, c.id);
    } else {
      assert.deepEqual(c.expectResult, { ok: true }, c.id);
    }
  }
  for (const action of ['move', 'click', 'scroll', 'drag', 'type', 'keypress']) {
    assert.ok(cases.some(c => c.action === action && c.expectReason === null), `${action} success`);
    assert.ok(cases.some(c => c.action === action && c.expectReason === 'not_frontmost'), `${action} not_frontmost`);
  }
  for (const reason of windowReasons.filter(r => r !== 'not_focused')) assert.ok(cases.some(c => c.expectReason === reason), reason);
  assert.ok(!cases.some(c => c.expectReason === 'not_focused'), 'targeted input stays process-level');
  for (const action of ['type', 'keypress'])
    assert.ok(!cases.some(c => c.action === action && ['outside_window', 'obscured'].includes(c.expectReason)));
  assert.ok(cases.some(c => c.action === 'drag' && c.expectReason === null && c.toOutsideTarget), 'drag checks from only');
  for (const c of untargeted) assert.deepEqual(c.expectResult, { ok: true }, c.id);
  for (const c of fixture.windowTargeting.invalidIds) assert.equal(c.expectError, 'invalid-params', c.id);
});

test('focus lost between typing steps stops input as partial and releases held keys', () => {
  const c = fixture.windowTargeting.midTypeFocusLoss;
  assert.equal(c.expectError, 'desktop-target-mismatch');
  assert.equal(c.expectReason, 'not_frontmost');
  assert.equal(c.expectExecution, 'partial');
  assert.ok(c.expectStepsInjected > 0 && c.expectStepsInjected < c.steps);
  assert.equal(c.expectHeldInputReleased, true);
  assert.equal(c.expectReplaySafe, false);
  const catalogEntry = errorCatalog.slice(errorCatalog.indexOf('`desktop-target-mismatch`'), errorCatalog.indexOf('### Prepared provider profile errors'));
  assert.match(catalogEntry, /`execution: "not_started"`[^.]*nothing is injected/);
  assert.match(catalogEntry, /`execution: "partial"`/);
  assert.match(catalogEntry, /replay/);
  assert.match(doc, /Do not replay the whole input after a `partial` result/);
});

test('focusWindow raises without synthetic input and reports OS refusal truthfully', () => {
  const f = fixture.windowTargeting.focusWindow;
  assert.equal(f.binding, 'ws.desktop.focusWindow');
  assert.ok(doc.includes('ws.desktop.focusWindow(args)'));
  assert.ok(doc.includes('{ kind: "focusWindow", windowId }'));
  assert.deepEqual(f.requiredArguments, ['windowId']);
  for (const key of ['x', 'y', 'layoutId', 'displayId', 'text', 'key'])
    assert.ok(f.forbiddenArguments.includes(key), key);
  assert.equal(f.implicitStart, false);
  for (const c of f.cases) {
    assert.deepEqual(c.expectSyntheticInput, 0, c.id);
    if (c.expectReason) {
      assert.equal(c.expectError, 'desktop-target-mismatch', c.id);
      assert.ok(windowReasons.includes(c.expectReason), c.id);
    } else {
      assert.deepEqual(c.expectResult, { ok: true }, c.id);
    }
  }
  assert.equal(f.cases.find(c => c.id === 'focus-unknown').expectExecution, 'not_started');
  assert.equal(f.cases.find(c => c.id === 'focus-os-refused').expectExecution, 'partial');
  assert.equal(f.cases.find(c => c.id === 'focus-os-refused').expectReason, 'not_frontmost');
  const sameApp = f.cases.find(c => c.id === 'focus-same-app-other-window-keeps-focus');
  assert.ok(sameApp, 'same-process focus failure');
  assert.equal(sameApp.appFrontmost, true);
  assert.notEqual(sameApp.focusedWindowAfter, sameApp.args.windowId);
  assert.equal(sameApp.expectReason, 'not_focused');
  assert.equal(sameApp.expectExecution, 'partial');
  for (const c of f.cases.filter(c => !c.expectReason)) assert.equal(c.focusedWindowAfter, c.args.windowId, c.id);
});

test('fast desktop control extensions remain additive on desktopControl v1 with safe batch and scaling contracts', () => {
  const fast = fixture.windowTargeting.fastControl;
  assert.ok(doc.includes('### Fast execution, inline capture, batching and accessibility actions'));
  assert.ok(doc.includes('| `executeCommand` |'));
  assert.deepEqual(fixture.capability, { desktopControl: 1 });
  for (const flag of ['executeCommand', 'batch', 'inlineScreenshot', 'uiTree', 'semanticActions', 'warmCapture', 'frameDiff', 'frameStream']) {
    assert.equal(fast.prepareCapabilities[flag], true, flag);
  }
  assert.equal(fast.executeCommandWire.params.operation, 'executeCommand');
  assert.equal(fast.executeCommandWire.params.ttlMs, 10000);
  assert.equal(fast.executeCommandWire.params.action.format, 'jpeg');
  assert.equal(fast.executeCommandWire.params.action.inline, true);
  assert.equal(fast.executeCommandWire.params.action.saveAsset, false);
  for (const binding of fast.bindings) {
    assert.ok(doc.includes(`${binding}(`), binding);
  }
  assert.equal(fast.maxBatchSteps, 32);
  for (const c of fast.batchCases) {
    if (c.expectError) {
      assert.equal(c.expectHeldInputReleased, true, c.id);
      assert.equal(c.expectExecution, c.failAtStep > 0 ? 'partial' : 'not_started', c.id);
      assert.equal(c.expectCompletedSteps, c.failAtStep, c.id);
    } else {
      assert.equal(c.expectCompletedSteps, c.steps.length, c.id);
    }
  }
  for (const c of fast.coordScalingCases) {
    assert.ok(doc.includes('`cropWidth`') && doc.includes('`cropHeight`'));
    const { display, capture, action } = c;
    assert.equal(action.imageWidth, capture.imageWidth, c.id);
    assert.equal(action.imageHeight, capture.imageHeight, c.id);
    if (capture.cropOffset) {
      assert.deepEqual(action.cropOffset, capture.cropOffset, c.id);
      assert.equal(action.cropWidth, capture.cropWidth, c.id);
      assert.equal(action.cropHeight, capture.cropHeight, c.id);
      assert.ok(action.cropOffset.x + action.cropWidth <= display.width, c.id);
      assert.ok(action.cropOffset.y + action.cropHeight <= display.height, c.id);
    }
    const ox = action.cropOffset?.x ?? 0;
    const oy = action.cropOffset?.y ?? 0;
    const srcW = action.cropOffset ? action.cropWidth : display.width;
    const srcH = action.cropOffset ? action.cropHeight : display.height;
    const mappedX = ox + (action.x * srcW) / action.imageWidth;
    const mappedY = oy + (action.y * srcH) / action.imageHeight;
    assert.ok(Math.abs(mappedX - c.expectNativeX) < 0.1, c.id);
    assert.ok(Math.abs(mappedY - c.expectNativeY) < 0.1, c.id);
  }
  assert.ok(doc.includes('#### Diff-only screen updates'));
  assert.ok(doc.includes('#### Native screenshot streaming (0-RTT daemon cache)'));
  assert.ok(doc.includes('| desktop.pushFrame |'));
  for (const c of fast.frameDiffCases) {
    if (c.baseKnown === false) {
      assert.equal(c.expectFallback, 'stale_base', c.id);
      assert.equal(c.expectCrop, false, c.id);
    } else if (c.changedRatio === 0) {
      assert.equal(c.expectUnchanged, true, c.id);
      assert.equal(c.expectInlineImage, false, c.id);
    } else if (c.changedRatio < 0.55) {
      assert.equal(c.expectCrop, true, c.id);
      assert.ok(c.changedRect, c.id);
    } else {
      assert.equal(c.expectCrop, false, c.id);
      assert.equal(c.expectFallback, 'area_threshold', c.id);
    }
  }
  assert.equal(fast.frameStream.pushMethod, 'desktop.pushFrame');
  assert.equal(fast.frameStream.startControlOptInField, 'frameStream');
  assert.ok(doc.includes('startControl.frameStream'));
  assert.equal(fast.frameStream.maxFrameBytes, 524288);
  assert.equal(fast.frameStream.defaultMaxAgeMs, 500);
  for (const c of fast.frameStream.cases) {
    const hit = c.maxAgeMs > 0 && c.afterSequence >= c.lastMutatingSequence && c.ageMs <= c.maxAgeMs;
    assert.equal(hit, c.expectCacheHit, c.id);
  }
});
