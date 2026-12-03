// Tests for the mirror-tab part of scripts/sandbox-seed.mjs — node:test only, no live daemon.
// Run: node --test scripts/sandbox-seed.test.mjs

import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  MIRROR_CLIENT_ID,
  connectHost,
  mirrorTabInput,
  parseMirror,
  seedMirror,
  serveMirrorHost,
} from './sandbox-seed.mjs';

// A fake daemon: records every frame per connection and answers requests with
// `answer(frame)` (a result object, or `{ error }`). `send` pushes a frame to
// the newest connection, as the daemon does for a reverse request.
async function startDaemon(answer) {
  const socketPath = path.join(os.tmpdir(), `seed-${crypto.randomBytes(6).toString('hex')}.sock`);
  const connections = [];
  const waiters = [];
  const server = net.createServer((c) => {
    const conn = { frames: [], socket: c };
    connections.push(conn);
    let buf = '';
    c.on('error', () => {});
    c.on('data', (chunk) => {
      buf += chunk;
      let nl;
      while ((nl = buf.indexOf('\n')) !== -1) {
        const frame = JSON.parse(buf.slice(0, nl));
        buf = buf.slice(nl + 1);
        conn.frames.push(frame);
        for (const w of waiters.splice(0)) w();
        if (!frame.method) continue;
        const reply = answer(frame) ?? {};
        const out = reply.error
          ? { jsonrpc: '2.0', id: frame.id, error: { code: -32602, message: reply.error } }
          : { jsonrpc: '2.0', id: frame.id, result: reply };
        c.write(JSON.stringify(out) + '\n');
      }
    });
  });
  await new Promise((resolve) => server.listen(socketPath, resolve));
  return {
    socketPath,
    connections,
    send: (frame) => connections.at(-1).socket.write(JSON.stringify(frame) + '\n'),
    async waitFor(predicate) {
      while (!predicate()) await new Promise((resolve) => waiters.push(resolve));
    },
    close: () => {
      for (const { socket } of connections) socket.destroy();
      return new Promise((resolve) => server.close(resolve));
    },
  };
}

const helloOk = (frame) =>
  frame.method === 'client.hello' ? { clientId: frame.params.clientId, protocolVersion: '10.0' } : undefined;

function defaultAnswer(frame) {
  if (frame.method === 'browser.upsertTab') {
    return { tab: { ...frame.params.tab, workspaceId: frame.params.workspaceId, hostClientId: MIRROR_CLIENT_ID } };
  }
  if (frame.method === 'browser.syncTabs') return { drop: [] };
  if (frame.method === 'browser.removeTab') return { ok: true };
  return helloOk(frame);
}

test('parseMirror: off, user and agent; anything else is rejected', () => {
  for (const off of [undefined, '', '0']) assert.equal(parseMirror(off), null);
  assert.equal(parseMirror('1'), 'user');
  assert.equal(parseMirror('user'), 'user');
  assert.equal(parseMirror('agent'), 'agent');
  assert.throws(() => parseMirror('yes'), /MIRROR must be 1, user or agent/);
});

test('seedMirror: hello, reset and upsert run in order on one connection', async (t) => {
  const daemon = await startDaemon(defaultAnswer);
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());

  const tab = await seedMirror({ conn, workspaceId: 'ws-1', kind: 'user' });

  assert.equal(daemon.connections.length, 1);
  const frames = daemon.connections[0].frames;
  assert.deepEqual(
    frames.map((f) => f.method),
    ['client.hello', 'browser.syncTabs', 'browser.upsertTab'],
  );
  assert.equal(frames[0].params.clientId, MIRROR_CLIENT_ID);
  assert.equal(frames[0].params.capabilities, undefined, 'an offline-style host must not offer browserExec');
  assert.deepEqual(frames[1].params, { tabs: [] });
  assert.equal(frames[2].params.workspaceId, 'ws-1');
  assert.deepEqual(frames[2].params.tab, mirrorTabInput('user'));
  assert.equal(frames[2].params.tab.ownerAgentId, undefined);
  assert.equal(tab.hostClientId, MIRROR_CLIENT_ID);
});

test('seedMirror: the agent variant carries an owner, and hold offers browserExec', async (t) => {
  const daemon = await startDaemon(defaultAnswer);
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());

  await seedMirror({ conn, workspaceId: 'ws-1', kind: 'agent', hold: true });

  const [hello, , upsert] = daemon.connections[0].frames;
  assert.deepEqual(hello.params.capabilities, { browserExec: true });
  assert.equal(typeof upsert.params.tab.ownerAgentId, 'string');
  assert.ok(upsert.params.tab.ownerAgentId.length > 0);
  assert.notEqual(upsert.params.tab.tabId, mirrorTabInput('user').tabId);
});

test('seedMirror: a hello that assigns another clientId fails before any tab is written', async (t) => {
  const daemon = await startDaemon((frame) =>
    frame.method === 'client.hello' ? { clientId: 'cli-someone-else' } : defaultAnswer(frame),
  );
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());

  await assert.rejects(seedMirror({ conn, workspaceId: 'ws-1', kind: 'user' }), /cli-someone-else/);
  assert.deepEqual(
    daemon.connections[0].frames.map((f) => f.method),
    ['client.hello'],
  );
});

test('seedMirror: a daemon error surfaces its message', async (t) => {
  const daemon = await startDaemon((frame) =>
    frame.method === 'browser.upsertTab' ? { error: 'browser tab x is hosted by client y' } : defaultAnswer(frame),
  );
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());

  await assert.rejects(
    seedMirror({ conn, workspaceId: 'ws-1', kind: 'user' }),
    /browser\.upsertTab: browser tab x is hosted by client y/,
  );
});

test('serveMirrorHost: a routed closeTab removes the row, then answers the reverse request', async (t) => {
  const daemon = await startDaemon(defaultAnswer);
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());
  await seedMirror({ conn, workspaceId: 'ws-1', kind: 'user', hold: true });
  const logs = [];
  serveMirrorHost({ conn, workspaceId: 'ws-1', tabs: [mirrorTabInput('user')], log: (l) => logs.push(l) });

  const { tabId } = mirrorTabInput('user');
  daemon.send({
    jsonrpc: '2.0',
    id: 'rev-1',
    method: 'browser.exec',
    params: { workspaceId: 'ws-1', tabId, actions: [{ action: 'closeTab', tabId }] },
  });
  const frames = daemon.connections[0].frames;
  await daemon.waitFor(() => frames.some((f) => f.id === 'rev-1'));

  const removeAt = frames.findIndex((f) => f.method === 'browser.removeTab');
  const replyAt = frames.findIndex((f) => f.id === 'rev-1');
  assert.ok(removeAt !== -1 && removeAt < replyAt, 'removeTab must precede the reply');
  assert.deepEqual(frames[removeAt].params, { tabId });
  assert.deepEqual(frames[replyAt].result, {
    success: true,
    results: [{ action: 'closeTab', success: true }],
  });
  assert.ok(logs.some((l) => l.includes('closeTab') && l.includes(tabId)));
});

test('serveMirrorHost: navigate re-reports the tab; unsupported actions fail without hanging', async (t) => {
  const daemon = await startDaemon(defaultAnswer);
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());
  await seedMirror({ conn, workspaceId: 'ws-1', kind: 'user', hold: true });
  serveMirrorHost({ conn, workspaceId: 'ws-1', tabs: [mirrorTabInput('user')], log: () => {} });
  const { tabId } = mirrorTabInput('user');
  const frames = daemon.connections[0].frames;

  daemon.send({
    jsonrpc: '2.0',
    id: 'rev-2',
    method: 'browser.exec',
    params: { workspaceId: 'ws-1', tabId, actions: [{ action: 'navigate', tabId, url: 'https://example.net/' }] },
  });
  await daemon.waitFor(() => frames.some((f) => f.id === 'rev-2'));
  const upserts = frames.filter((f) => f.method === 'browser.upsertTab');
  assert.equal(upserts.at(-1).params.tab.url, 'https://example.net/');
  assert.equal(upserts.at(-1).params.tab.tabId, tabId);
  assert.equal(frames.find((f) => f.id === 'rev-2').result.success, true);

  daemon.send({
    jsonrpc: '2.0',
    id: 'rev-3',
    method: 'browser.exec',
    params: { workspaceId: 'ws-1', tabId, actions: [{ action: 'screenshot', tabId }] },
  });
  await daemon.waitFor(() => frames.some((f) => f.id === 'rev-3'));
  const reply = frames.find((f) => f.id === 'rev-3').result;
  assert.equal(reply.success, false);
  assert.equal(reply.results[0].success, false);
  assert.match(reply.results[0].error, /screenshot/);
});

test('connectHost: a reverse request before the host handler is installed gets an error reply', async (t) => {
  const daemon = await startDaemon(defaultAnswer);
  t.after(() => daemon.close());
  const conn = await connectHost(daemon.socketPath);
  t.after(() => conn.close());
  await conn.call('client.hello', { clientId: MIRROR_CLIENT_ID });

  daemon.send({ jsonrpc: '2.0', id: 'rev-9', method: 'browser.exec', params: { actions: [{ action: 'openTab' }] } });
  const frames = daemon.connections[0].frames;
  await daemon.waitFor(() => frames.some((f) => f.id === 'rev-9'));

  const reply = frames.find((f) => f.id === 'rev-9');
  assert.equal(reply.error.code, -32601);
  assert.equal(reply.result, undefined);
});
