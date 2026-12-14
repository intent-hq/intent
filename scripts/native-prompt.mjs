// node scripts/native-prompt.mjs codex|claude > preview.html
// Uses the CLI's existing login and plan usage. Only sends the fixed example below.
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { once } from 'node:events';

const provider = process.argv[2];
if (!['claude', 'codex'].includes(provider)) throw Error('Choose claude or codex');
const cwd = await mkdtemp(join(tmpdir(), 'prompt-preview-'));
const prompts = [
  'We need a retry helper in TypeScript. First suggest a retry policy in one sentence. No tools.',
  'Use that policy. Before implementing, give me just the function signature. No tools.',
];
const controller = new AbortController();
const timeout = setTimeout(() => controller.abort(), 120000);

function start(args) {
  const child = spawn(provider, args, { cwd, signal: controller.signal, stdio: ['pipe', 'pipe', 'inherit'] });
  const ended = once(child, 'close').catch(() => [-1]);
  const lines = createInterface({ input: child.stdout });
  return { child, ended, lines };
}

async function claude() {
  let session;
  let result;
  for (const prompt of prompts) {
    const { child, lines, ended } = start([
      '-p', '--verbose', '--output-format', 'stream-json', '--tools', '',
      '--prompt-suggestions', 'true', ...(session ? ['--resume', session] : []), prompt,
    ]);
    child.stdin.end();
    result = {};
    for await (const line of lines) {
      const event = JSON.parse(line);
      if (event.type === 'result' && !event.is_error) {
        session = event.session_id;
        result.answer = event.result;
      }
      if (event.type === 'prompt_suggestion') result.suggestion = event.suggestion;
    }
    if ((await ended)[0] !== 0 || !result.answer || !session) throw Error('Claude turn failed');
  }
  return result;
}

async function codex() {
  const { child, lines } = start(['app-server']);
  const stream = lines[Symbol.asyncIterator]();
  let id = 0;
  let answer;
  const send = message => child.stdin.write(JSON.stringify(message) + '\n');
  async function receive(until) {
    while (true) {
      const line = await stream.next();
      if (line.done) throw Error('Codex connection closed');
      const event = JSON.parse(line.value);
      if (event.method && event.id != null) {
        send({ id: event.id, error: { code: -32601, message: 'Unsupported in preview' } });
        continue;
      }
      if (event.method === 'item/completed' && event.params.item.type === 'agentMessage') {
        answer = event.params.item.text;
      }
      if (until(event)) return event;
    }
  }
  async function request(method, params) {
    send({ id: ++id, method, params });
    const response = await receive(event => event.id === id);
    if (response.error) throw Error(method + ': ' + response.error.message);
    return response.result;
  }
  try {
    await request('initialize', {
      clientInfo: { name: 'intent_preview', version: '0.1' },
      capabilities: { experimentalApi: true },
    });
    send({ method: 'initialized' });
    const { thread } = await request('thread/start', {
      ephemeral: false, sandbox: 'read-only', approvalPolicy: 'never', config: { mcp_servers: {} },
    });
    const threadId = thread.id;
    let expectedTurnId;
    for (const text of prompts) {
      answer = '';
      const { turn } = await request('turn/start', { threadId, input: [{ type: 'text', text }] });
      expectedTurnId = turn.id;
      const done = await receive(e => e.method === 'turn/completed' &&
        e.params.threadId === threadId && e.params.turn.id === expectedTurnId);
      if (done.params.turn.status !== 'completed' || !answer) throw Error('Codex turn failed');
    }
    const sample = await request('thread/sample', {
      threadId, expectedTurnId, effort: 'low', disableMcp: true,
      prompt: 'Write only the most likely next user message in under 20 words. No tools. Return empty if uncertain.',
    });
    await request('thread/archive', { threadId });
    return { answer, suggestion: sample.sourceTurnId === expectedTurnId ? sample.text : null };
  } finally {
    child.kill();
  }
}

try {
  const result = await (provider === 'claude' ? claude() : codex());
  const suggestion = result.suggestion?.trim() || '';
  console.error(provider, suggestion ? 'received a prediction' : 'returned no prediction');
  const template = await readFile(new URL('./native-prompt.html', import.meta.url), 'utf8');
  const data = JSON.stringify({ provider, prompt: prompts.at(-1), answer: result.answer, suggestion });
  process.stdout.write(template.replace('/*DATA*/null', () => data.replaceAll('<', '\\u003c')));
} finally {
  clearTimeout(timeout);
  controller.abort();
  await rm(cwd, { recursive: true, force: true });
}
