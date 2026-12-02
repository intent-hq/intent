#!/usr/bin/env node
// sandbox-seed: give a running `make dev-sandbox-stack` a plain-folder workspace
// whose Spec holds sample links (external, note, file, workspace), then print the
// deep link that opens it. Re-running reuses the workspace and rewrites the notes.
// MIRROR=1|agent also adds a browser tab hosted by a fake second computer (a
// "mirror" tab); MIRROR_HOLD=1 keeps that computer online to serve routed closes.
// Stack only: app mode talks to the installed daemon, which must not be seeded.

import { createHash } from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const SEED_TITLE = 'Sandbox links';
export const LINKED_NOTE_TITLE = 'Linked note';

export function seedFolder(root = repoRoot, env = process.env) {
  // Plain folders must sit outside any git repository, so not under .dev/.
  const cache = env.XDG_CACHE_HOME || path.join(os.homedir(), '.cache');
  const key = createHash('sha256').update(root).digest('hex').slice(0, 12);
  return path.join(cache, 'intent-sandbox-seed', key);
}

export function specContent({ workspaceId, linkedNoteId }) {
  return `# Sandbox links

Sample links for UI checks. Hover a link for its hint; ⌘-click opens it in the app.

- External: [example.com](https://example.com)
- Bare URL: https://example.org/docs
- Note: [${LINKED_NOTE_TITLE}](intent://local/note/${linkedNoteId})
- File: [README.md](intent://local/file/README.md)
- Workspace: [${SEED_TITLE}](intent://local/workspace/${workspaceId})
`;
}

export function rpc(socketPath, method, params, timeoutMs = 30_000) {
  return new Promise((resolve, reject) => {
    const sock = net.connect(socketPath);
    let buf = '';
    const timer = setTimeout(() => {
      sock.destroy();
      reject(new Error(`${method} timed out after ${timeoutMs} ms`));
    }, timeoutMs);
    const done = (fn, value) => {
      clearTimeout(timer);
      sock.destroy();
      fn(value);
    };
    sock.on('connect', () => sock.write(JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }) + '\n'));
    sock.on('error', (err) => done(reject, new Error(`intentd socket ${socketPath}: ${err.code || err.message}`)));
    sock.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      let nl;
      while ((nl = buf.indexOf('\n')) !== -1) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + 1);
        let frame;
        try {
          frame = JSON.parse(line);
        } catch {
          continue;
        }
        if (frame?.id !== 1) continue;
        if (frame.error) return done(reject, new Error(`${method}: ${frame.error.message}`));
        return done(resolve, frame.result);
      }
    });
  });
}

async function listAll(call, method, params, key) {
  const rows = [];
  let nextToken;
  do {
    const page = await call(method, { ...params, ...(nextToken ? { nextToken } : {}) });
    rows.push(...(page[key] ?? []));
    nextToken = page.nextToken;
  } while (nextToken);
  return rows;
}

export async function seed({ call, folder: requested }) {
  fs.mkdirSync(requested, { recursive: true });
  // The daemon stores the canonical path; match it so a symlinked cache reuses the workspace.
  const folder = fs.realpathSync(requested);
  fs.writeFileSync(path.join(folder, 'README.md'), '# Sandbox seed\n\nTarget of the file link in the Spec.\n');

  const workspaces = await listAll(call, 'workspace.list', {}, 'workspaces');
  let workspace = workspaces.find((w) => w.plainFolder && w.repositoryPath === folder);
  workspace ??= (await call('workspace.create', { plainFolder: true, repositoryPath: folder, title: SEED_TITLE }))
    .workspace;
  const workspaceId = workspace.id;

  const notes = await listAll(call, 'note.list', { workspaceId, projection: 'slim' }, 'notes');
  let linkedNoteId = notes.find((n) => n.title === LINKED_NOTE_TITLE)?.id;
  linkedNoteId ??= (
    await call('note.create', {
      workspaceId,
      title: LINKED_NOTE_TITLE,
      content: `# ${LINKED_NOTE_TITLE}\n\nOpened from a link in the Spec.\n`,
    })
  ).note.id;

  await call('note.setContent', {
    workspaceId,
    noteId: 'spec',
    content: specContent({ workspaceId, linkedNoteId }),
    confirmReplacement: true,
  });
  return { workspaceId, noteId: 'spec', linkedNoteId };
}

export const MIRROR_CLIENT_ID = 'cli-other-mac';
export const MIRROR_HOST_NAME = 'Other Mac';

export function parseMirror(value) {
  if (value === undefined || value === '' || value === '0') return null;
  if (value === '1' || value === 'user') return 'user';
  if (value === 'agent') return 'agent';
  throw new Error(`MIRROR must be 1, user or agent (got "${value}")`);
}

export function mirrorTabInput(kind) {
  if (kind === 'agent') {
    return {
      tabId: 'sandbox-mirror-agent-tab',
      url: 'https://example.com/?from=other-mac-agent',
      title: `${MIRROR_HOST_NAME} agent tab`,
      visibility: 'visible',
      ownerAgentId: 'sandbox-mirror-agent',
      ownerAgentName: 'Mirror agent',
    };
  }
  return {
    tabId: 'sandbox-mirror-tab',
    url: 'https://example.com/?from=other-mac',
    title: `${MIRROR_HOST_NAME} tab`,
    visibility: 'visible',
  };
}

// One long-lived connection: tab reports are keyed by the connection's
// client.hello identity, and a held host must answer the daemon's reverse requests.
export function connectHost(socketPath, timeoutMs = 30_000) {
  return new Promise((resolve, reject) => {
    const sock = net.connect(socketPath);
    const pending = new Map();
    let nextId = 1;
    let buf = '';
    const send = (frame) => sock.write(JSON.stringify(frame) + '\n');
    // Until a host handler is installed, a reverse request still gets an answer
    // instead of waiting out the daemon's reverse-request timeout.
    let onRequest = (frame) =>
      send({ jsonrpc: '2.0', id: frame.id, error: { code: -32601, message: `${frame.method} is not served yet` } });
    const closed = new Promise((done) => sock.on('close', done));
    const conn = {
      closed,
      call(method, params) {
        const id = nextId++;
        return new Promise((ok, fail) => {
          const timer = setTimeout(() => {
            pending.delete(id);
            fail(new Error(`${method} timed out after ${timeoutMs} ms`));
          }, timeoutMs);
          pending.set(id, { method, ok, fail, timer });
          send({ jsonrpc: '2.0', id, method, params });
        });
      },
      respond: (id, result) => send({ jsonrpc: '2.0', id, result }),
      respondError: (id, code, message) => send({ jsonrpc: '2.0', id, error: { code, message } }),
      onRequest(handler) {
        onRequest = handler;
      },
      close: () => sock.destroy(),
    };
    sock.on('connect', () => resolve(conn));
    sock.on('error', (err) => reject(new Error(`intentd socket ${socketPath}: ${err.code || err.message}`)));
    sock.on('close', () => {
      for (const { method, fail, timer } of pending.values()) {
        clearTimeout(timer);
        fail(new Error(`${method}: intentd closed the connection`));
      }
      pending.clear();
    });
    sock.on('data', (chunk) => {
      buf += chunk.toString('utf8');
      let nl;
      while ((nl = buf.indexOf('\n')) !== -1) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + 1);
        let frame;
        try {
          frame = JSON.parse(line);
        } catch {
          continue;
        }
        if (frame?.method) {
          if (frame.id !== undefined) onRequest(frame);
          continue;
        }
        const entry = pending.get(frame?.id);
        if (!entry) continue;
        pending.delete(frame.id);
        clearTimeout(entry.timer);
        if (frame.error) entry.fail(new Error(`${entry.method}: ${frame.error.message}`));
        else entry.ok(frame.result);
      }
    });
  });
}

// Become the fake second computer and report one tab. The empty sync first
// clears this host's earlier rows and tombstones, so a re-run after × in the
// app reports the tab again instead of being told to drop it.
export async function seedMirror({ conn, workspaceId, kind, hold = false }) {
  const hello = await conn.call('client.hello', {
    clientId: MIRROR_CLIENT_ID,
    name: MIRROR_HOST_NAME,
    hostname: 'other-mac.local',
    prettyHostname: MIRROR_HOST_NAME,
    ...(hold ? { capabilities: { browserExec: true } } : {}),
  });
  if (hello?.clientId !== MIRROR_CLIENT_ID) {
    // A non-administrator connection gets a principal-prefixed id (client.hello §5.17).
    throw new Error(
      `client.hello assigned ${hello?.clientId} instead of ${MIRROR_CLIENT_ID}; seed through the stack daemon's own socket`,
    );
  }
  await conn.call('browser.syncTabs', { tabs: [] });
  const { tab } = await conn.call('browser.upsertTab', { workspaceId, tab: mirrorTabInput(kind) });
  return tab;
}

// Answer routed browser.exec requests the way a real host does: report the
// change through the registry first, then reply to the reverse request.
export function serveMirrorHost({ conn, workspaceId, tabs, log }) {
  const open = new Map(tabs.map((t) => [t.tabId, { ...t }]));
  async function run(action, fallbackTabId) {
    const name = action?.action;
    const tabId = action?.tabId ?? fallbackTabId;
    if (name === 'closeTab') {
      await conn.call('browser.removeTab', { tabId });
      open.delete(tabId);
      return { action: name, success: true };
    }
    if (name === 'navigate' && open.has(tabId)) {
      const tab = { ...open.get(tabId), url: action.url };
      await conn.call('browser.upsertTab', { workspaceId, tab });
      open.set(tabId, tab);
      return { action: name, success: true, result: { url: action.url } };
    }
    return {
      action: name,
      success: false,
      error: `the sandbox mirror host (MIRROR_HOLD) cannot run ${name}; stop it to restore browser routing`,
    };
  }
  conn.onRequest(async (frame) => {
    if (frame.method !== 'browser.exec') {
      conn.respondError(frame.id, -32601, `${frame.method} is not served by the sandbox mirror host`);
      return;
    }
    const { tabId, actions = [] } = frame.params ?? {};
    const results = [];
    for (const action of actions) {
      log(`${MIRROR_HOST_NAME} received ${action?.action} for ${action?.tabId ?? tabId}`);
      try {
        results.push(await run(action, tabId));
      } catch (err) {
        results.push({ action: action?.action, success: false, error: err.message });
      }
    }
    const failed = results.find((r) => !r.success);
    conn.respond(frame.id, { success: !failed, results, ...(failed ? { error: failed.error } : {}) });
  });
}

async function main() {
  const statePath = path.join(repoRoot, '.dev/sandbox/stack.json');
  let state;
  try {
    state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  } catch {
    console.error('[sandbox-seed] no stack sandbox is running; start `make dev-sandbox-stack` (MOCK_AGENT=1 optional) first.');
    process.exit(1);
  }
  const kind = parseMirror(process.env.MIRROR);
  const hold = process.env.MIRROR_HOLD === '1';
  if (hold && !kind) throw new Error('MIRROR_HOLD=1 needs MIRROR=1 or MIRROR=agent');
  const call = (method, params) => rpc(state.socket, method, params);
  const result = await seed({ call, folder: seedFolder() });
  const url = `${state.daemonLocalhostUrl.replace(/\/$/, '')}/workspace/${result.workspaceId}?note=spec`;
  let conn;
  let mirror;
  if (kind) {
    conn = await connectHost(state.socket);
    const tab = await seedMirror({ conn, workspaceId: result.workspaceId, kind, hold });
    mirror = { tabId: tab.tabId, hostClientId: tab.hostClientId, ...(tab.ownerAgentId ? { ownerAgentId: tab.ownerAgentId } : {}) };
    if (!hold) conn.close();
  }
  if (process.env.SEED_JSON === '1') {
    console.log(JSON.stringify({ ...result, url, ...(mirror ? { mirror } : {}) }));
  } else {
    console.log(`[sandbox-seed] workspace ${result.workspaceId}: Spec with sample links`);
    if (mirror) {
      const owner = mirror.ownerAgentId ? ` owned by ${mirror.ownerAgentId}` : '';
      const presence = hold ? 'online' : 'offline';
      console.log(`[sandbox-seed] mirror tab ${mirror.tabId}${owner}, hosted by ${presence} ${mirror.hostClientId}`);
    }
    console.log(`[sandbox-seed] open ${url}`);
  }
  if (!hold) return;
  const log = (line) => console.log(`[sandbox-seed] ${line}`);
  serveMirrorHost({ conn, workspaceId: result.workspaceId, tabs: [mirrorTabInput(kind)], log });
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => {
      conn.close();
      process.exit(0);
    });
  }
  log(`holding ${MIRROR_CLIENT_ID} online; stop with Ctrl-C`);
  await conn.closed;
  throw new Error('intentd closed the mirror host connection');
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error(`[sandbox-seed] error: ${err.message}`);
    process.exit(1);
  });
}
