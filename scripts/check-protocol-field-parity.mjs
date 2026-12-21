#!/usr/bin/env node

// Check that every wire field an intentd serde struct emits is consumed by (or
// deliberately ignored for) its cloudlands-fe TypeScript counterpart. The Rust
// struct is the source of truth: fields are walked with their serde attributes
// (`rename_all`, `rename`, `skip` / `skip_serializing`, `flatten` into a
// same-file struct), then compared with the top-level property names of the
// named TS `interface` / `z.object` block. Each manifest pair carries an
// `ignore` map for fields the FE intentionally does not consume; a stale
// ignore entry (field no longer emitted, or now present in the TS type) is a
// warning, not an error, so an FE PR that declares a previously ignored field
// is not deadlocked against the monorepo entry (intent-hq/intent#5497).
// A daemon-first field the FE has not adopted yet is not an ignore entry: it
// is a row of the "Staged row fields (app adoption pending)" table in
// docs/protocol/versioning.md, which lands with the field's docs before the
// intentd PR (docs lead the pin). A documented AgentLite / Workspace row field
// in docs/protocol/ that the FE type lacks fails monorepo docs-check until it
// is staged there (or ignored), and every staged row must also appear in the
// contract fields extracted from docs/protocol/ so a missed or misspelled
// contract bullet cannot pass silently; `--upstream` (passed by
// consumer-checks.sh in upstream context) downgrades docs-only mismatches to
// warnings so component-first removals are not blocked. A staged field missing from the TS type is a
// warning; once the FE type declares it, the row is reported as stale (even
// before intentd emits it), and `--prune-staged` (invoked by
// scripts/auto-bump-submodules.sh when cloudlands-fe moves) drops stale rows
// from the table automatically.
// A malformed table fails closed (intent-hq/intent#7233 needed checker edits).
// Attributes the scanner cannot interpret but that may change the wire shape
// (`cfg_attr`, `cfg`, unknown serde arguments) fail closed. A pair whose
// submodule is not initialized is skipped; a manifest path missing from an
// initialized submodule fails.
//
// `--base <ref>` (the Makefile passes origin/main) is the comparison the
// upstream monorepo-consumer-checks job makes: monorepo main's staged table,
// the component under test at its own head, the other component at main's
// pin. When a component checkout is off its recorded pin (or dirty) and a
// missing field would fail, the field is compared again with the staged table
// from <ref>'s versioning.md and every component still at its pin read from the
// gitlink <ref> records. A field <ref> stages, or whose frontend type at <ref>'s
// pin declares it, is a `pin drift` warning (this monorepo worktree is older
// than <ref>); any other missing field stays an error.
// Nothing changes at the pins or when <ref> is HEAD or does not resolve.
//
// Wire enum values get the same treatment (ENUM_PAIRS): every value a daemon
// serde enum (unit variants, `rename_all` / `rename` / `skip`) or `&str` const
// array emits must be a member of the frontend string-literal union, an ignore
// entry, or a row of the "Staged enum values (app adoption pending)" table in
// docs/protocol/versioning.md (a warning until the union declares it, then a
// stale row that `--prune-staged` drops). NoMac shipped in the daemon without
// an app option (cloudlands-fe#6112).

import fs from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

import { scanMarkdown, splitRow } from './lib/markdown-tables.mjs';
import { describeCheckout, formatBanner, formatOffPinWarning, gitOrNull, short, submoduleOf } from './submodule-ref.mjs';

const MODEL_RS = 'packages/intentd/crates/intent-core/src/model.rs';

export const PAIRS = [
  {
    rust: { file: MODEL_RS, struct: 'AgentLite' },
    ts: {
      file: 'packages/cloudlands-fe/src/shared/types/agent-session.ts',
      type: 'AgentSession',
      // `interface AgentSession extends AgentNodeFields`, where
      // `type AgentNodeFields = z.infer<typeof AgentNodeFieldsSchema>`.
      inherits: [
        { file: 'packages/cloudlands-fe/src/shared/types/agent-node.ts', type: 'AgentNodeFields', schema: 'AgentNodeFieldsSchema' },
      ],
    },
    ignore: {
      contextUsage: 'not consumed by the FE today (no reader of the row field)',
      contextReferences: 'read untyped through the agent-session slice (DETAIL_ONLY_SESSION_FIELDS in agent-session-slice.ts); accepted FE typing debt, not declared on the type',
      fileBlocks: 'read untyped through the agent-session slice (DETAIL_ONLY_SESSION_FIELDS and data.fileBlocks in agent-session-slice.ts); accepted FE typing debt, not declared on the type',
    },
  },
  {
    rust: { file: MODEL_RS, struct: 'Workspace' },
    ts: { file: 'packages/cloudlands-fe/src/shared/types.ts', type: 'Workspace' },
    ignore: {
      tokenUsage: 'read via workspace.getTokenUsage and the workspace:tokenUsage-changed event into the token-usage slice, not from the row',
    },
  },
];

const MACHINES_RS = 'packages/intentd/crates/intent-core/src/machines.rs';
const CLOUD_MACHINES_TS = 'packages/cloudlands-fe/src/shared/types/cloud-machines.ts';

// Wire value sets: a daemon serde enum (`rust.enum`, unit variants only) or a
// `&str` const array (`rust.consts`), compared with the string-literal union
// `ts.type`. `name` keys the "Staged enum values" table; `ignore` maps a value
// the FE deliberately does not handle to its reason.
export const ENUM_PAIRS = [
  {
    name: 'CloudProviderKind',
    rust: { file: MACHINES_RS, consts: 'CLOUD_PROVIDER_KINDS' },
    ts: { file: CLOUD_MACHINES_TS, type: 'CloudProviderKind' },
    ignore: {},
  },
  {
    name: 'CloudMachineSize',
    rust: { file: MACHINES_RS, enum: 'CloudMachineSize' },
    ts: { file: CLOUD_MACHINES_TS, type: 'CloudMachineSize' },
    ignore: {},
  },
  {
    name: 'CloudSandboxState',
    rust: { file: MACHINES_RS, enum: 'CloudSandboxState' },
    ts: { file: CLOUD_MACHINES_TS, type: 'CloudSandboxState' },
    ignore: {},
  },
  {
    name: 'RemoteMachineState',
    rust: { file: MACHINES_RS, enum: 'RemoteMachineState' },
    ts: { file: 'packages/cloudlands-fe/src/shared/types/remote-machines.ts', type: 'RemoteMachineState' },
    ignore: {},
  },
];

export const PROTOCOL_DIR = 'docs/protocol';
export const STAGED_DOC = 'docs/protocol/versioning.md';
export const STAGED_HEADING = 'Staged row fields (app adoption pending)';
export const STAGED_ENUM_HEADING = 'Staged enum values (app adoption pending)';
const STAGED_ENUM_COLUMNS = ['Enum', 'Value', 'Contract', 'App adoption'];
const AGENTS_METHOD_DOC = 'docs/protocol/methods/agents.md';
const WORKSPACE_METHOD_DOC = 'docs/protocol/methods/workspace.md';
const FE_SUBMODULE = 'packages/cloudlands-fe';
const STAGED_COLUMNS = ['Row', 'Field', 'Contract', 'App adoption'];
// One wire name per cell, wrapped in a balanced pair of backticks or none.
const STAGED_NAME_RE = /^(`?)([^`\s|]+)\1$/;
const MD_LINK_RE = /\[[^\]]+\]\([^)\s]+\)/;
const REMOVAL_VERB_RE = /\b(?:removed|retires?|retired|drops?|dropped)\b/i;

/**
 * Parse the staged daemon-first field table under the `<STAGED_HEADING>`
 * heading in `markdown`. Headings, fenced code and the table are read by the
 * shared GFM scanner (scripts/lib/markdown-tables.mjs), so the rows are the
 * ones GitHub renders. Returns
 * `{ staged, errors }`: `staged` maps a Rust struct name to a Map of wire
 * field → `{ file, line, adoption }`. Every row must name a manifest Rust
 * struct, a wire field, a Markdown link to the contract and the app adoption
 * (cloudlands-fe PR or issue) that retires it.
 */
export function parseStagedFields(markdown, file = STAGED_DOC, pairs = PAIRS) {
  return parseStagedTable(markdown, file, {
    heading: STAGED_HEADING,
    columns: STAGED_COLUMNS,
    owners: new Map(pairs.map((p) => [p.rust.struct, p])),
    unknownOwner: (row, names) => `Row ${row} is not a checked Rust row struct (${names}); name the Rust struct, not the frontend type, or add a pair to PAIRS in scripts/check-protocol-field-parity.mjs`,
    ignoreClash: (row, field) => `${row}.${field} is also a PAIRS ignore entry; keep one: the ignore entry for a field the FE never reads, the staged row for pending adoption`,
  });
}

/**
 * Parse the staged daemon-first enum value table under `<STAGED_ENUM_HEADING>`
 * the way `parseStagedFields` parses the field table. Returns `{ staged, errors }`:
 * `staged` maps an `ENUM_PAIRS` name to a Map of wire value → `{ file, line, adoption }`.
 */
export function parseStagedEnumValues(markdown, file = STAGED_DOC, enumPairs = ENUM_PAIRS) {
  return parseStagedTable(markdown, file, {
    heading: STAGED_ENUM_HEADING,
    columns: STAGED_ENUM_COLUMNS,
    owners: new Map(enumPairs.map((p) => [p.name, p])),
    unknownOwner: (name, names) => `Enum ${name} is not a checked wire enum (${names}); add a pair to ENUM_PAIRS in scripts/check-protocol-field-parity.mjs`,
    ignoreClash: (name, value) => `${name}.${value} is also an ENUM_PAIRS ignore entry; keep one: the ignore entry for a value the FE never handles, the staged row for pending adoption`,
  });
}

function parseStagedTable(markdown, file, { heading, columns, owners, unknownOwner, ignoreClash }) {
  const staged = new Map();
  const errors = [];
  const fail = (line, message) => errors.push({ file, line, message: `${heading}: ${message}` });
  const { lines, kinds, headings, tables, brokenTables } = scanMarkdown(markdown);
  const at = headings.findIndex((h) => h.text === heading);
  if (at === -1) {
    fail(1, `heading not found; restore the section (with its ${columns.join(' | ')} table) in ${file}`);
    return { staged, errors };
  }
  const start = headings[at].line;
  const end = headings[at + 1]?.line ?? lines.length + 1;
  const tableByHeader = new Map(tables.map((t) => [t.headerLine, t]));
  const brokenByHeader = new Map(brokenTables.map((t) => [t.headerLine, t]));
  // The section's first table, broken table, or `|`-led paragraph line (a header missing its delimiter row).
  let headerLine = 0;
  for (let n = start + 1; n < end && !headerLine; n += 1) {
    if (tableByHeader.has(n) || brokenByHeader.has(n) || (kinds[n - 1] === 'paragraph' && /^\s*\|/.test(lines[n - 1]))) headerLine = n;
  }
  if (!headerLine) {
    fail(start, `no table follows the heading; expected columns ${columns.join(' | ')}`);
    return { staged, errors };
  }
  const table = tableByHeader.get(headerLine);
  const broken = brokenByHeader.get(headerLine);
  const header = (table ?? broken)?.header ?? splitRow(lines[headerLine - 1]);
  if (header.join('|') !== columns.join('|')) {
    fail(headerLine, `table columns are ${header.join(' | ')}; expected ${columns.join(' | ')}`);
    return { staged, errors };
  }
  if (broken) {
    fail(broken.delimiterLine, `the | --- | separator row has ${broken.delimiter.length} cell(s); expected ${columns.length} (GitHub renders a mismatched table as plain text)`);
    return { staged, errors };
  }
  if (!table) {
    fail(headerLine + 1, 'the header row must be followed by a | --- | separator row');
    return { staged, errors };
  }
  for (const { line, cells } of table.rows) {
    if (cells.length !== columns.length) {
      fail(line, `row has ${cells.length} cell(s); expected ${columns.length}`);
      continue;
    }
    const [rowCell, fieldCell, contract, adoption] = cells;
    const row = rowCell.match(STAGED_NAME_RE)?.[2];
    const field = fieldCell.match(STAGED_NAME_RE)?.[2];
    if (!row || !field) {
      fail(line, `${columns[0]} and ${columns[1]} must each be one name, in balanced backticks or none (got ${rowCell || '(empty)'} / ${fieldCell || '(empty)'})`);
      continue;
    }
    if (!MD_LINK_RE.test(contract) || !adoption) {
      fail(line, `${row}.${field} needs a Markdown link to its Contract and the App adoption (cloudlands-fe PR or issue) that retires it`);
      continue;
    }
    const pair = owners.get(row);
    if (!pair) {
      fail(line, unknownOwner(row, [...owners.keys()].join(', ')));
      continue;
    }
    if (Object.hasOwn(pair.ignore, field)) {
      fail(line, ignoreClash(row, field));
      continue;
    }
    if (!staged.has(row)) staged.set(row, new Map());
    if (staged.get(row).has(field)) {
      fail(line, `${row}.${field} is listed twice (first at line ${staged.get(row).get(field).line})`);
      continue;
    }
    staged.get(row).set(field, { file, line, adoption });
  }
  return { staged, errors };
}

/**
 * Deduplicated `packages/cloudlands-fe`-relative TypeScript source paths read
 * by `pairs` (both primary files and `inherits` entries) and `enumPairs`, in
 * manifest order.
 */
export function listTsFiles(pairs = PAIRS, enumPairs = ENUM_PAIRS) {
  const files = [];
  const seen = new Set();
  const add = (file) => {
    if (!file.startsWith(`${FE_SUBMODULE}/`)) return;
    const rel = file.slice(FE_SUBMODULE.length + 1);
    if (!seen.has(rel)) {
      seen.add(rel);
      files.push(rel);
    }
  };
  for (const pair of pairs) {
    add(pair.ts.file);
    for (const base of pair.ts.inherits ?? []) add(base.file);
  }
  for (const pair of enumPairs) add(pair.ts.file);
  return files;
}

/**
 * Remove the 1-based line numbers in `lineNumbers` from `markdown`, preserving
 * every other line, line ending, and trailing newline byte-for-byte.
 */
export function removeStagedRows(markdown, lineNumbers) {
  if (lineNumbers.size === 0) return markdown;
  const lines = markdown.split('\n');
  const kept = [];
  for (let i = 0; i < lines.length; i += 1) {
    if (!lineNumbers.has(i + 1)) kept.push(lines[i]);
  }
  return kept.join('\n');
}

function findStagedTableBounds(markdown) {
  const { lines, headings, tables } = scanMarkdown(markdown);
  const at = headings.findIndex((h) => h.text === STAGED_HEADING);
  if (at === -1) return null;
  const start = headings[at].line;
  const end = headings[at + 1]?.line ?? lines.length + 1;
  const table = tables.find((t) => t.headerLine > start && t.headerLine < end);
  if (!table) return null;
  const lastRowLine = table.rows.length > 0 ? table.rows.at(-1).line : table.delimiterLine;
  return { start: table.headerLine, end: lastRowLine };
}

function stripMarkdownLinkTargets(line) {
  return line.replace(/\]\([^)\s]+\)/g, ']()');
}

// Breaking-version paragraphs in docs/protocol/versioning.md may cite a retired
// `Struct.field` ("`Workspace.cowSupported` ... are removed."); map each line
// index of such a paragraph to its joined text and character range so sentence-
// level removal checks work across wrapped lines.
function breakingVersionParagraphs(lines, kinds) {
  const byLine = new Map();
  let i = 0;
  while (i < lines.length) {
    if (kinds[i] !== 'paragraph') {
      i += 1;
      continue;
    }
    const start = i;
    while (i < lines.length && kinds[i] === 'paragraph') i += 1;
    if (!/^\*\*Version\s+\d+\.\d+\b[^*]*\(breaking\)[^*]*\*\*/i.test(lines[start])) continue;
    let joined = '';
    const offsets = new Map();
    for (let j = start; j < i; j += 1) {
      if (j > start) joined += ' ';
      offsets.set(j, joined.length);
      joined += stripMarkdownLinkTargets(lines[j]);
    }
    for (let j = start; j < i; j += 1) byLine.set(j, { text: joined, offset: offsets.get(j) });
  }
  return byLine;
}

function sentenceAt(text, index) {
  let start = 0;
  for (let k = index - 1; k >= 1; k -= 1) {
    if (/[.!?]/.test(text[k - 1]) && /\s/.test(text[k])) {
      start = k + 1;
      break;
    }
  }
  let end = text.length;
  for (let k = index; k < text.length; k += 1) {
    if (/[.!?]/.test(text[k]) && (k + 1 === text.length || /\s/.test(text[k + 1]))) {
      end = k + 1;
      break;
    }
  }
  return text.slice(start, end);
}

// Extract request parameter names and response envelope keys from the
// `agent.list` method table row in docs/protocol/methods/agents.md so bullets
// documenting them under `**\`agent.list\` details.**` are never read as
// `AgentLite` row fields.
function extractAgentListEnvelopeNames(tables) {
  const excluded = new Set();
  const row = tables.flatMap((t) => t.rows).find((r) => r.cells[0]?.replace(/^`|`$/g, '') === 'agent.list');
  if (!row) return excluded;
  const paramsCell = (row.cells[1] ?? '').replace(/\*[^*]*\*/g, ' ').replace(/\([^)]*\)/g, ' ');
  for (const part of paramsCell.split(',')) {
    const m = part.trim().match(/^`?([A-Za-z_][A-Za-z0-9_]*)\??`?/);
    if (m) excluded.add(m[1]);
  }
  const resultCell = row.cells[2] ?? '';
  const obj = resultCell.match(/\{([^}]+)\}/);
  if (obj) {
    for (const part of obj[1].split(',')) {
      const m = part.trim().match(/^`?([A-Za-z_][A-Za-z0-9_]*)\??`?/);
      if (m) excluded.add(m[1]);
    }
  }
  return excluded;
}

const FIELD_LITERAL_VALUES = new Set(['true', 'false', 'null', 'undefined']);
const BACKTICK_FIELD_ITEM_RE = /^`([A-Za-z_][A-Za-z0-9_]*)(\?)?(\s*:[^`]*)?`/;
const BACKTICK_FIELD_SEP_RE = /^(?:\s*\((?:[^()]|\([^()]*\))*\))?(?:\s*\/\s*|\s*,\s*(?:and\s+)?|\s+and\s+)(?=`)/;
const FIELD_DELIM_RE = /^(?:\s*<a\b[^>]*><\/a>)?\s*(?:—|--|\((?:[^()]|\([^()]*\))*\)\s*(?:—|--|:)|:)/;
const ADDITIVE_TITLE_RE = /\((?:[^()]|\([^()]*\))*\b(?:additive|presence-detected|always[- ]present|v\d+\.\d+|within\s+v?\d+\.\d+)\b/i;

function parseLeadingBacktickFields(text) {
  const first = text.match(BACKTICK_FIELD_ITEM_RE);
  if (!first || FIELD_LITERAL_VALUES.has(first[1])) return { items: [], remainder: text };
  const items = [{ name: first[1], optional: Boolean(first[2]), typed: Boolean(first[3]) }];
  let pos = first[0].length;
  for (;;) {
    const sep = text.slice(pos).match(BACKTICK_FIELD_SEP_RE);
    if (!sep) break;
    const next = text.slice(pos + sep[0].length).match(BACKTICK_FIELD_ITEM_RE);
    if (!next || FIELD_LITERAL_VALUES.has(next[1])) break;
    items.push({ name: next[1], optional: Boolean(next[2]), typed: Boolean(next[3]) });
    pos += sep[0].length + next[0].length;
  }
  return { items, remainder: text.slice(pos) };
}

function extractAgentListDocFields(markdown, file) {
  const { lines, kinds, tables } = scanMarkdown(markdown);
  const excluded = extractAgentListEnvelopeNames(tables);
  const out = [];
  let inDetails = false;
  for (let i = 0; i < lines.length; i += 1) {
    if (kinds[i] === 'fence' || kinds[i] === 'code') continue;
    const line = lines[i];
    if (!inDetails) {
      if (/^\*\*`agent\.list` details\.\*\*$/.test(line.trim())) inDetails = true;
      continue;
    }
    if (kinds[i] === 'heading' || /^\*\*`[a-z]+\.[A-Za-z0-9_.]+` details\.\*\*/.test(line.trim())) break;
    if (kinds[i] !== 'list' || !line.startsWith('- ')) continue;
    const names = [];
    const boldFields = line.match(
      /^- \*\*(`[A-Za-z_][A-Za-z0-9_]*\??`(?:\s*(?:\/|,\s*(?:and\s+)?|and)\s*`[A-Za-z_][A-Za-z0-9_]*\??`)*)(?:\s*\((?:[^()]|\([^()]*\))*\))?(?::\*\*|\*\*\s*(?::|—|--))/,
    );
    if (boldFields) {
      for (const m of boldFields[1].matchAll(/`([A-Za-z_][A-Za-z0-9_]*)\??`/g)) names.push(m[1]);
    } else {
      const titled = line.match(/^- \*\*([^*]+?)(?::\*\*|\*\*:)\s+(.*)$/);
      if (titled) {
        const [, heading, rest] = titled;
        const { items, remainder } = parseLeadingBacktickFields(rest);
        if (items.length > 0) {
          const declared = items.length > 1
            || items[0].typed
            || items[0].optional
            || remainder.trim() === ''
            || FIELD_DELIM_RE.test(remainder)
            || ADDITIVE_TITLE_RE.test(heading);
          if (declared) {
            for (const item of items) names.push(item.name);
          }
        }
      } else {
        const { items, remainder } = parseLeadingBacktickFields(line.slice(2));
        if (items.length > 0 && FIELD_DELIM_RE.test(remainder)) {
          for (const item of items) names.push(item.name);
        }
      }
    }
    for (const field of names) {
      if (!excluded.has(field)) out.push({ struct: 'AgentLite', field, file, line: i + 1 });
    }
  }
  return out;
}

function extractWorkspaceDocFields(markdown, file) {
  const { lines, kinds } = scanMarkdown(markdown);
  const out = [];
  let inStatus = false;
  for (let i = 0; i < lines.length; i += 1) {
    if (kinds[i] === 'fence' || kinds[i] === 'code') continue;
    const line = lines[i];
    if (!inStatus) {
      if (/^\*\*Workspace status fields\b/.test(line.trim())) inStatus = true;
      continue;
    }
    if (kinds[i] === 'heading' || /^\*\*/.test(line)) {
      inStatus = false;
      continue;
    }
    if (kinds[i] !== 'list' || !line.startsWith('- ')) continue;
    const m = line.match(/^- `([A-Za-z_][A-Za-z0-9_]*)\??`/);
    if (m) out.push({ struct: 'Workspace', field: m[1], file, line: i + 1 });
  }

  // `Optional \`Workspace\` fields (\`a\`, \`b\`, ...)` inline list (may wrap lines).
  let p = 0;
  while (p < lines.length) {
    if (kinds[p] !== 'paragraph') {
      p += 1;
      continue;
    }
    const start = p;
    while (p < lines.length && kinds[p] === 'paragraph') p += 1;
    let joined = '';
    const lineStarts = [];
    for (let j = start; j < p; j += 1) {
      if (j > start) joined += ' ';
      lineStarts.push({ line: j + 1, offset: joined.length });
      joined += lines[j];
    }
    const header = joined.match(/Optional\s+`Workspace`\s+fields\s*\(/);
    if (!header) continue;
    const lineOf = (pos) => {
      let ln = start + 1;
      for (const entry of lineStarts) {
        if (entry.offset <= pos) ln = entry.line;
        else break;
      }
      return ln;
    };
    let depth = 1;
    let pos = header.index + header[0].length;
    while (pos < joined.length && depth > 0) {
      const ch = joined[pos];
      if (ch === '(') {
        depth += 1;
        pos += 1;
      } else if (ch === ')') {
        depth -= 1;
        pos += 1;
      } else if (ch === '`' && depth === 1) {
        const close = joined.indexOf('`', pos + 1);
        if (close === -1) break;
        const inner = joined.slice(pos + 1, close);
        const id = inner.match(/^([A-Za-z_][A-Za-z0-9_]*)\??$/);
        if (id) out.push({ struct: 'Workspace', field: id[1], file, line: lineOf(pos) });
        pos = close + 1;
      } else {
        pos += 1;
      }
    }
  }
  return out;
}

/**
 * Scan protocol docs (`[{ file, markdown }]`) for documented row fields on any
 * struct in `pairs`:
 *   1. Dotted `<Struct>.<field>` references across `docs/protocol/**\/*.md`
 *      (outside code blocks, link URLs, the staged table itself, and
 *      breaking-version removal sentences in `docs/protocol/versioning.md`).
 *   2. Top-level row-field bullets under `**\`agent.list\` details.**` in
 *      `docs/protocol/methods/agents.md`.
 *   3. Top-level bullets under `**Workspace status fields**` and the
 *      `Optional \`Workspace\` fields (...)` list in
 *      `docs/protocol/methods/workspace.md`.
 * Returns one `{ struct, field, file, line }` per distinct `Struct.field`
 * (first occurrence in sorted file/line order).
 */
export function extractDocumentedRowFields(docs, pairs = PAIRS) {
  const structNames = [...new Set(pairs.map((p) => p.rust.struct))];
  if (structNames.length === 0) return [];
  const structSet = new Set(structNames);
  const dottedRe = new RegExp(`(?<![A-Za-z0-9_.])(${structNames.map(escapeRe).join('|')})\\.([A-Za-z_][A-Za-z0-9_]*)`, 'g');
  const raw = [];
  for (const { file, markdown } of docs) {
    const { lines, kinds } = scanMarkdown(markdown);
    const stagedBounds = file === STAGED_DOC ? findStagedTableBounds(markdown) : null;
    const breaking = file === STAGED_DOC ? breakingVersionParagraphs(lines, kinds) : new Map();
    // A field retired by a breaking-version removal sentence in versioning.md is
    // also excluded from earlier historical changelog entries in versioning.md.
    const retiredInVersioning = new Set();
    if (file === STAGED_DOC) {
      for (const [i, brk] of breaking) {
        const cleaned = stripMarkdownLinkTargets(lines[i]);
        for (const m of cleaned.matchAll(dottedRe)) {
          if (REMOVAL_VERB_RE.test(sentenceAt(brk.text, brk.offset + m.index))) {
            retiredInVersioning.add(`${m[1]}.${m[2]}`);
          }
        }
      }
    }
    for (let i = 0; i < lines.length; i += 1) {
      if (kinds[i] === 'fence' || kinds[i] === 'code') continue;
      const lineNo = i + 1;
      if (stagedBounds && lineNo >= stagedBounds.start && lineNo <= stagedBounds.end) continue;
      const cleaned = stripMarkdownLinkTargets(lines[i]);
      for (const m of cleaned.matchAll(dottedRe)) {
        if (retiredInVersioning.has(`${m[1]}.${m[2]}`)) continue;
        raw.push({ struct: m[1], field: m[2], file, line: lineNo });
      }
    }
    if (file === AGENTS_METHOD_DOC && structSet.has('AgentLite')) raw.push(...extractAgentListDocFields(markdown, file));
    if (file === WORKSPACE_METHOD_DOC && structSet.has('Workspace')) raw.push(...extractWorkspaceDocFields(markdown, file));
  }
  raw.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line);
  const seen = new Set();
  const deduped = [];
  for (const item of raw) {
    const key = `${item.struct}.${item.field}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deduped.push(item);
  }
  return deduped;
}

async function readProtocolDocs(root) {
  const dir = path.resolve(root, PROTOCOL_DIR);
  if (!(await exists(dir))) return [];
  const files = [];
  async function walk(cur) {
    const entries = await fs.readdir(cur, { withFileTypes: true });
    for (const entry of entries) {
      const full = path.join(cur, entry.name);
      if (entry.isDirectory()) await walk(full);
      else if (entry.isFile() && entry.name.endsWith('.md')) files.push(full);
    }
  }
  await walk(dir);
  files.sort();
  return Promise.all(files.map(async (full) => ({
    file: path.relative(root, full).split(path.sep).join('/'),
    markdown: await fs.readFile(full, 'utf8'),
  })));
}

// A diagnostic is `{ file, line, message, severity? }`; `severity` is
// `'warning'` for stale ignore entries and staged fields, absent for errors.
export function formatDiagnostic({ file, line, message, severity }) {
  return `${file}:${line}: ${severity ?? 'error'}: ${message}`;
}

export function pairLabel(pair) {
  return `${pair.rust.struct} → ${pair.ts.type}`;
}

export function toCamelCase(name) {
  return name.replace(/_+([a-z0-9])/g, (_, c) => c.toUpperCase());
}

const SUPPORTED_RENAME_ALL = { camelCase: toCamelCase };

// Split `text` on commas outside string literals and parentheses.
function splitTopLevel(text) {
  const parts = [];
  let cur = '';
  let inStr = false;
  let paren = 0;
  for (const ch of text) {
    if (ch === '"') inStr = !inStr;
    else if (!inStr && ch === '(') paren += 1;
    else if (!inStr && ch === ')') paren -= 1;
    if (ch === ',' && !inStr && paren === 0) {
      parts.push(cur.trim());
      cur = '';
    } else cur += ch;
  }
  if (cur.trim()) parts.push(cur.trim());
  return parts;
}

// Canonical `#[name(` head of an attribute: Rust allows whitespace between `#`,
// `[`, the path and `(`, so `# [serde (..)]` is the same attribute as `#[serde(..)]`.
function attrHead(attr) {
  const m = attr.match(/^#\s*\[\s*([A-Za-z_][A-Za-z0-9_:]*)\s*(\(|\]|=)/);
  return m ? m[1] : null;
}

// Arguments of one `#[serde(...)]` attribute, or `null` for any other attribute.
function serdeArgs(attr) {
  if (attrHead(attr) !== 'serde') return null;
  const m = attr.match(/^#\s*\[\s*serde\s*\((.*)\)\s*\]$/);
  return m ? splitTopLevel(m[1]) : null;
}

// Parse `serialize = "x", deserialize = "y"` (either, both, any order);
// `null` when the body is anything else.
function directionalRename(inner) {
  const out = {};
  for (const part of splitTopLevel(inner)) {
    const m = part.match(/^(serialize|deserialize)\s*=\s*"([^"]*)"$/);
    if (!m || m[1] in out) return null;
    out[m[1]] = m[2];
  }
  return Object.keys(out).length > 0 ? out : null;
}

// serde arguments that never change the emitted field names. Container
// `into` / `try_into` / `remote` serialize a different type, so the struct's
// own fields are not the wire shape and they are deliberately absent here.
// Enum `tag` / `content` / `untagged` change the wire shape and are absent too.
const HARMLESS_SERDE_ARGS = {
  struct: new Set(['default', 'bound', 'deny_unknown_fields', 'crate', 'from', 'try_from', 'expecting', 'rename']),
  field: new Set(['default', 'bound', 'skip_serializing_if', 'skip_deserializing', 'deserialize_with', 'serialize_with', 'with', 'alias', 'borrow', 'getter']),
  enum: new Set(['bound', 'crate', 'from', 'try_from', 'expecting', 'rename', 'deny_unknown_fields']),
  variant: new Set(['alias', 'other', 'skip_deserializing', 'bound']),
};
const SIMPLE_ARG_RE = /^([A-Za-z_]+)(?:\s*=\s*"[^"]*")?$/;

// Interpret the attributes on a struct (`level = "struct"`), field
// (`level = "field"`), enum (`"enum"`) or enum variant (`"variant"`). `attrs` are `{ text, line }`. Anything wire-affecting
// that is not understood lands in `unsupported` instead of being guessed.
function parseSerdeAttrs(attrs, level) {
  const out = { renameAll: null, rename: null, skip: false, flatten: false, unsupported: [] };
  for (const { text, line } of attrs) {
    const head = attrHead(text);
    if (head === 'cfg' || head === 'cfg_attr') {
      out.unsupported.push({ line, text, detail: 'conditional attributes cannot be evaluated' });
      continue;
    }
    const args = serdeArgs(text);
    if (!args) {
      if (head === 'serde') out.unsupported.push({ line, text, detail: 'serde attribute form is not understood' });
      continue;
    }
    const container = level === 'struct' || level === 'enum';
    const member = level === 'field' || level === 'variant';
    for (const arg of args) {
      let m;
      let dir;
      if (container && (m = arg.match(/^rename_all\s*=\s*"([^"]*)"$/))) out.renameAll = m[1];
      else if (container && (m = arg.match(/^rename_all\s*\((.*)\)$/)) && (dir = directionalRename(m[1]))) {
        if (dir.serialize !== undefined) out.renameAll = dir.serialize;
      } else if (member && (m = arg.match(/^rename\s*=\s*"([^"]*)"$/))) out.rename = m[1];
      else if (member && (m = arg.match(/^rename\s*\((.*)\)$/)) && (dir = directionalRename(m[1]))) {
        if (dir.serialize !== undefined) out.rename = dir.serialize;
      } else if (member && (arg === 'skip' || arg === 'skip_serializing')) out.skip = true;
      else if (level === 'field' && arg === 'flatten') out.flatten = true;
      else if ((m = arg.match(SIMPLE_ARG_RE)) && HARMLESS_SERDE_ARGS[level].has(m[1])) continue;
      else out.unsupported.push({ line, text, detail: `serde argument \`${arg}\` is not understood and may change the emitted name` });
    }
  }
  return out;
}

function unsupportedError(file, target, { line, text, detail }) {
  return {
    file,
    line,
    message: `unsupported attribute ${text} on ${target}: ${detail}; use a plain #[serde(rename / rename(serialize = ..) / skip / skip_serializing / flatten)] form or extend scripts/check-protocol-field-parity.mjs`,
  };
}

const ATTR_START_RE = /^\s*#\s*\[/;
const STRUCT_RE = (name) => new RegExp(`^\\s*pub(?:\\([^)]*\\))?\\s+struct\\s+${name}\\s*(?:<[^{]*>)?\\s*\\{\\s*$`);
const FIELD_RE = /^\s*(?:pub(?:\([^)]*\))?\s+)?(?:r#)?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+?),?\s*$/;
const RUST_CHAR_RE = /^'(?:[^'\\\n]|\\(?:[nrt0'"\\]|x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}))'/;

// Blank out `//` line comments and `/* */` block comments (nested) while
// keeping every newline, so line numbers survive. String, raw-string and char
// literals are copied through so comment markers inside them are kept.
export function stripRustComments(source) {
  let out = '';
  let i = 0;
  let depth = 0;
  while (i < source.length) {
    const ch = source[i];
    const two = source.slice(i, i + 2);
    if (depth > 0) {
      if (two === '/*') {
        depth += 1;
        i += 2;
      } else if (two === '*/') {
        depth -= 1;
        i += 2;
      } else {
        if (ch === '\n') out += '\n';
        i += 1;
      }
      continue;
    }
    if (two === '/*') {
      depth = 1;
      i += 2;
      continue;
    }
    if (two === '//') {
      const end = source.indexOf('\n', i);
      if (end === -1) return out;
      i = end;
      continue;
    }
    const raw = source.slice(i).match(/^b?r(#*)"/);
    if (raw) {
      const close = `"${raw[1]}`;
      const end = source.indexOf(close, i + raw[0].length);
      const stop = end === -1 ? source.length : end + close.length;
      out += source.slice(i, stop);
      i = stop;
      continue;
    }
    if (ch === '"') {
      out += ch;
      i += 1;
      while (i < source.length && source[i] !== '"') {
        if (source[i] === '\\' && i + 1 < source.length) {
          out += source[i];
          i += 1;
        }
        out += source[i];
        i += 1;
      }
      out += '"';
      i += 1;
      continue;
    }
    if (ch === "'") {
      const m = source.slice(i).match(RUST_CHAR_RE);
      if (m) {
        out += m[0];
        i += m[0].length;
        continue;
      }
    }
    out += ch;
    i += 1;
  }
  return out;
}

// Update `[` / `]` depth for one line of an attribute, ignoring brackets inside
// string literals (with escapes). Returns the new depth; `state.inStr` carries
// an open string across lines.
function attrBracketDepth(line, depth, state) {
  for (let k = 0; k < line.length; k += 1) {
    const ch = line[k];
    if (state.inStr) {
      if (ch === '\\') k += 1;
      else if (ch === '"') state.inStr = false;
    } else if (ch === '"') state.inStr = true;
    else if (ch === '[') depth += 1;
    else if (ch === ']') depth -= 1;
  }
  return depth;
}

// Split `source` into logical lines: a `#[...]` attribute spanning several
// physical lines is joined into one entry so multi-line serde attributes parse
// like single-line ones. `line` is the 1-based number of the first physical line.
function logicalLines(source) {
  const lines = source.split('\n');
  const out = [];
  for (let i = 0; i < lines.length; i += 1) {
    if (!ATTR_START_RE.test(lines[i])) {
      out.push({ text: lines[i], line: i + 1 });
      continue;
    }
    const start = i;
    const state = { inStr: false };
    let depth = 0;
    const parts = [];
    for (;;) {
      depth = attrBracketDepth(lines[i], depth, state);
      parts.push(lines[i].trim());
      if (depth <= 0 || i + 1 >= lines.length) break;
      i += 1;
    }
    out.push({ text: parts.join(' '), line: start + 1 });
  }
  return out;
}

function flattenTarget(rustType) {
  const inner = rustType.match(/^Option\s*<\s*(.+)\s*>$/);
  const ty = (inner ? inner[1] : rustType).trim();
  return ty.split('::').pop().replace(/<.*$/, '').trim();
}

/**
 * Collect the wire field names emitted by `pub struct <structName>` in `source`.
 * Returns `{ fields: [{ wire, rustName, line }], structLine }`; `fields` is
 * `null` when the struct is not found. `errors` names unsupported constructs.
 */
export function extractRustFields(source, structName, file, seen = new Set()) {
  const lines = logicalLines(stripRustComments(source));
  const idx = lines.findIndex((l) => STRUCT_RE(structName).test(l.text));
  const errors = [];
  if (idx === -1) return { fields: null, structLine: null, errors };
  const structLine = lines[idx].line;
  if (seen.has(structName)) {
    errors.push({ file, line: structLine, message: `struct ${structName} flattens itself (cycle)` });
    return { fields: [], structLine, errors };
  }
  seen.add(structName);

  const structAttrs = [];
  for (let i = idx - 1; i >= 0; i -= 1) {
    const l = lines[i].text.trim();
    if (ATTR_START_RE.test(l)) structAttrs.push({ text: l, line: lines[i].line });
    else if (l === '') continue;
    else break;
  }
  const { renameAll, unsupported } = parseSerdeAttrs(structAttrs, 'struct');
  for (const u of unsupported) errors.push(unsupportedError(file, `struct ${structName}`, u));
  const renamer = SUPPORTED_RENAME_ALL[renameAll];
  if (!renamer) {
    const have = renameAll === null ? 'no #[serde(rename_all)]' : `#[serde(rename_all = "${renameAll}")]`;
    errors.push({ file, line: structLine, message: `struct ${structName} has ${have}; only ${Object.keys(SUPPORTED_RENAME_ALL).join(', ')} is supported` });
  }
  if (errors.length > 0) return { fields: [], structLine, errors };

  const fields = [];
  let attrs = [];
  for (let i = idx + 1; i < lines.length; i += 1) {
    const raw = lines[i].text;
    const l = raw.trim();
    if (l === '}') break;
    if (l === '') continue;
    if (ATTR_START_RE.test(l)) {
      attrs.push({ text: l, line: lines[i].line });
      continue;
    }
    const m = raw.match(FIELD_RE);
    if (!m) continue;
    const [, rustName, rustType] = m;
    const serde = parseSerdeAttrs(attrs, 'field');
    attrs = [];
    const line = lines[i].line;
    if (serde.unsupported.length > 0) {
      for (const u of serde.unsupported) errors.push(unsupportedError(file, `${structName}.${rustName}`, u));
      continue;
    }
    if (serde.skip) continue;
    if (serde.flatten) {
      const target = flattenTarget(rustType);
      const nested = extractRustFields(source, target, file, seen);
      if (nested.fields === null) {
        errors.push({ file, line, message: `field ${structName}.${rustName} is #[serde(flatten)] but struct ${target} is not defined in ${file}; only same-file structs can be flattened` });
        continue;
      }
      errors.push(...nested.errors);
      fields.push(...nested.fields);
      continue;
    }
    fields.push({ wire: serde.rename ?? renamer(rustName), rustName, line });
  }
  return { fields, structLine, errors };
}

const TS_ZOD_RE = (name) => new RegExp(`^\\s*export\\s+const\\s+${name}\\s*(?::[^=]*)?=\\s*z\\.object\\(\\{`);
const TS_INTERFACE_RE = (name) => new RegExp(`^\\s*export\\s+interface\\s+${name}\\b`);
const TS_KEY_RE = /^\s*(?:readonly\s+)?(?:([A-Za-z_$][A-Za-z0-9_$]*)|'([^']*)'|"([^"]*)")\s*\??\s*[:(]/;

// Strip `//` and `/* */` comments and template contents, and drop brackets
// (`{}()[]`) inside string literals (escapes honored), so they do not affect
// depth tracking while quoted keys stay matchable. `state` carries an open
// block comment or template literal across lines.
function stripNoise(line, state) {
  let out = '';
  let i = 0;
  while (i < line.length) {
    if (state.block) {
      const end = line.indexOf('*/', i);
      if (end === -1) return out;
      state.block = false;
      i = end + 2;
      continue;
    }
    if (state.template) {
      const end = line.indexOf('`', i);
      if (end === -1) return out;
      state.template = false;
      i = end + 1;
      continue;
    }
    const two = line.slice(i, i + 2);
    const ch = line[i];
    if (two === '//') return out;
    if (two === '/*') {
      state.block = true;
      i += 2;
      continue;
    }
    if (ch === '`') {
      state.template = true;
      i += 1;
      continue;
    }
    if (ch === "'" || ch === '"') {
      out += ch;
      i += 1;
      while (i < line.length && line[i] !== ch) {
        const escaped = line[i] === '\\';
        const c = escaped ? line[i + 1] : line[i];
        if (c !== undefined && !'{}()[]'.includes(c)) out += escaped ? '\\' + c : c;
        i += escaped ? 2 : 1;
      }
      out += ch;
      i += 1;
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

// Locate the `{` opening the declaration body on cleaned lines starting at
// `idx`: for `z.object({` it is on the declaration line; for an interface it
// is the first `{` outside the generic parameters / `extends` type arguments
// (angle brackets balanced, `=>` skipped), possibly lines later. `null` when
// no body opens.
function findTsBodyOpen(clean, idx, typeName) {
  const zod = clean[idx].match(TS_ZOD_RE(typeName));
  if (zod) return { line: idx, col: zod.index + zod[0].length - 1 };
  const head = clean[idx].match(TS_INTERFACE_RE(typeName));
  let angle = 0;
  for (let i = idx, col = head.index + head[0].length; i < clean.length; i += 1, col = 0) {
    const text = clean[i];
    for (; col < text.length; col += 1) {
      const ch = text[col];
      if (ch === '=' && text[col + 1] === '>') col += 1;
      else if (ch === '<') angle += 1;
      else if (ch === '>') angle -= 1;
      else if (ch === '{' && angle === 0) return { line: i, col };
    }
  }
  return null;
}

/**
 * Collect the top-level property names of `export interface <typeName>` or
 * `export const <typeName> = z.object({` in `source`. Returns
 * `{ keys: [{ name, line }], startLine, endLine }`, or `null` when the block
 * is not found. Declarations inside comments or template literals are not
 * candidates; names inside parameter lists `( )` and tuples `[ ]` are not keys.
 */
export function extractTsKeys(source, typeName) {
  const lines = source.split('\n');
  const zodRe = TS_ZOD_RE(typeName);
  const interfaceRe = TS_INTERFACE_RE(typeName);
  const state = { block: false, template: false };
  const clean = [];
  let idx = -1;
  for (let i = 0; i < lines.length; i += 1) {
    clean.push(stripNoise(lines[i], state));
    if (idx === -1 && (zodRe.test(clean[i]) || interfaceRe.test(clean[i]))) idx = i;
  }
  if (idx === -1) return null;
  const open = findTsBodyOpen(clean, idx, typeName);
  if (open === null) return null;
  const keys = [];
  let brace = 1;
  let paren = 0;
  let bracket = 0;
  let endLine = lines.length;
  for (let i = open.line; i < lines.length; i += 1) {
    const body = i === open.line ? clean[i].slice(open.col + 1) : clean[i];
    if (i > open.line && brace === 1 && paren === 0 && bracket === 0) {
      const m = body.match(TS_KEY_RE);
      if (m) keys.push({ name: m[1] ?? m[2] ?? m[3], line: i + 1 });
    }
    for (const ch of body) {
      if (ch === '{') brace += 1;
      else if (ch === '}') brace -= 1;
      else if (ch === '(') paren += 1;
      else if (ch === ')') paren -= 1;
      else if (ch === '[') bracket += 1;
      else if (ch === ']') bracket -= 1;
    }
    if (brace <= 0) {
      endLine = i + 1;
      break;
    }
  }
  return { keys, startLine: idx + 1, endLine };
}

const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** `source` with comments and template contents stripped, per line (see `stripNoise`). */
function cleanLines(source) {
  const state = { block: false, template: false };
  return source.split('\n').map((line) => stripNoise(line, state));
}

/**
 * The base types named in the live `export interface <type>` declaration's
 * own heritage clause (`extends A, B<X>` → `['A', 'B']`), read from cleaned
 * text so comments and template literals do not count, and with the
 * interface's generic parameters (whose constraints may also say `extends`)
 * removed. `[]` when it extends nothing; `null` when the declaration is not
 * found.
 */
export function interfaceHeritage(source, type) {
  const clean = cleanLines(source);
  const re = TS_INTERFACE_RE(type);
  const idx = clean.findIndex((line) => re.test(line));
  if (idx === -1) return null;
  const open = findTsBodyOpen(clean, idx, type);
  if (open === null) return null;
  const head = clean[idx].match(re);
  let text = '';
  for (let i = idx; i <= open.line; i += 1) {
    const start = i === idx ? head.index + head[0].length : 0;
    const end = i === open.line ? open.col : clean[i].length;
    text += `${clean[i].slice(start, end)} `;
  }
  let top = '';
  let angle = 0;
  for (let c = 0; c < text.length; c += 1) {
    const ch = text[c];
    if (ch === '=' && text[c + 1] === '>') {
      if (angle === 0) top += '=>';
      c += 1;
    } else if (ch === '<') angle += 1;
    else if (ch === '>') angle -= 1;
    else if (angle === 0) top += ch;
  }
  const heritage = top.match(/^\s*extends\s+([\s\S]*)$/);
  if (!heritage) return [];
  return heritage[1]
    .split(',')
    .map((part) => part.trim().match(/^[A-Za-z_$][A-Za-z0-9_$.]*/)?.[0])
    .filter(Boolean);
}

/** Whether the live `interface <type>` in `tsSource` extends `base` (an `inherits` entry applies). */
export function extendsBase(tsSource, type, base) {
  return (interfaceHeritage(tsSource, type) ?? []).includes(base);
}

/**
 * Keys `pair.ts.type` inherits through its manifest `inherits` entries
 * (`interface T extends Base`, `Base` an interface or
 * `type Base = z.infer<typeof Schema>` declared in another file).
 * `inheritedSources[i]` is the text of `pair.ts.inherits[i].file`. An entry
 * the interface does not extend contributes nothing (its fields then count
 * as missing, so dropping the `extends` still fails); a base that cannot be
 * read is an error. Returns `{ keys: [{ name, line, file }], errors }`.
 */
export function inheritedTsKeys(pair, tsSource, inheritedSources = []) {
  const keys = [];
  const errors = [];
  const label = pairLabel(pair);
  for (const [i, base] of (pair.ts.inherits ?? []).entries()) {
    if (!extendsBase(tsSource, pair.ts.type, base.type)) continue;
    const source = inheritedSources[i] ?? '';
    let target = base.type;
    if (base.schema) {
      const inferRe = new RegExp(`^\\s*export\\s+type\\s+${escapeRe(base.type)}\\s*=\\s*z\\.infer<\\s*typeof\\s+${escapeRe(base.schema)}\\s*>`);
      if (!cleanLines(source).some((line) => inferRe.test(line))) {
        errors.push({ file: base.file, line: 1, message: `${label}: type ${base.type} = z.infer<typeof ${base.schema}> not found; update its inherits entry in PAIRS` });
        continue;
      }
      target = base.schema;
    }
    const found = extractTsKeys(source, target);
    if (found === null) {
      errors.push({ file: base.file, line: 1, message: `${label}: ${target} (inherited by ${pair.ts.type}) not found; update its inherits entry in PAIRS` });
      continue;
    }
    for (const k of found.keys) keys.push({ ...k, file: base.file });
  }
  return { keys, errors };
}

/**
 * Compare one pair's emitted fields with its TS keys; returns diagnostics
 * (`{ file, line, message, severity? }`). Missing fields and parse failures are
 * errors; stale ignore entries and staged fields carry `severity: 'warning'`.
 * `staged` is this pair's Map from `parseStagedFields` (wire → `{ file, line, adoption }`).
 */
export function comparePair(pair, rustSource, tsSource, staged = new Map(), inheritedSources = []) {
  const label = pairLabel(pair);
  const rustFile = pair.rust.file;
  const tsFile = pair.ts.file;
  const rust = extractRustFields(rustSource, pair.rust.struct, rustFile);
  const errors = [...rust.errors];
  if (rust.fields === null) {
    errors.push({ file: rustFile, line: 1, message: `${label}: pub struct ${pair.rust.struct} not found` });
  }
  const ts = extractTsKeys(tsSource, pair.ts.type);
  if (ts === null) {
    errors.push({ file: tsFile, line: 1, message: `${label}: export interface ${pair.ts.type} / export const ${pair.ts.type} = z.object({ not found` });
  }
  const inherited = ts === null ? { keys: [], errors: [] } : inheritedTsKeys(pair, tsSource, inheritedSources);
  errors.push(...inherited.errors);
  if (rust.fields === null || ts === null || errors.length > 0) return errors;

  const tsKeys = new Map(ts.keys.map((k) => [k.name, k.line]));
  for (const k of inherited.keys) if (!tsKeys.has(k.name)) tsKeys.set(k.name, k.line);
  const tsRange = `${tsFile}:${ts.startLine}-${ts.endLine}`;
  const emitted = new Map(rust.fields.map((f) => [f.wire, f]));
  for (const f of rust.fields) {
    if (tsKeys.has(f.wire) || Object.hasOwn(pair.ignore, f.wire)) continue;
    const entry = staged.get(f.wire);
    if (entry) {
      errors.push({
        file: rustFile,
        line: f.line,
        severity: 'warning',
        message: `${label}: staged daemon-first field ${pair.rust.struct}.${f.wire} (Rust ${f.rustName}) is not in ${pair.ts.type} yet (${tsRange}); app adoption pending: ${entry.adoption} (${entry.file}:${entry.line})`,
      });
      continue;
    }
    errors.push({
      file: rustFile,
      line: f.line,
      missing: { struct: pair.rust.struct, wire: f.wire, rustName: f.rustName },
      message: `${label}: emitted field ${pair.rust.struct}.${f.wire} (Rust ${f.rustName}) is missing from ${pair.ts.type} (${tsRange}); add it to the TS type (and normalizer if needed), stage a daemon-first field in the "${STAGED_HEADING}" table of ${STAGED_DOC}, or add an ignore entry with a reason in scripts/check-protocol-field-parity.mjs for a field the FE never reads`,
    });
  }
  for (const [wire, entry] of staged) {
    if (tsKeys.has(wire)) {
      errors.push({
        file: entry.file,
        line: entry.line,
        severity: 'warning',
        staleStaged: { struct: pair.rust.struct, wire },
        message: `${label}: stale staged field ${wire} — ${pair.ts.type} now declares it (${tsFile}:${tsKeys.get(wire)}); remove the row from the "${STAGED_HEADING}" table`,
      });
    } else if (!emitted.has(wire)) {
      errors.push({ file: entry.file, line: entry.line, severity: 'warning', message: `${label}: staged field ${wire} is not emitted by ${pair.rust.struct}; expected while its intentd change has not reached this checkout (docs lead the pin), otherwise remove the row (or fix a misspelled Field)` });
    }
  }
  for (const [wire, reason] of Object.entries(pair.ignore)) {
    if (!emitted.has(wire)) {
      errors.push({ file: rustFile, line: rust.structLine, severity: 'warning', message: `${label}: stale ignore entry ${wire} ("${reason}") — ${pair.rust.struct} no longer emits it; remove the entry from PAIRS` });
    } else if (tsKeys.has(wire)) {
      errors.push({ file: tsFile, line: tsKeys.get(wire), severity: 'warning', message: `${label}: stale ignore entry ${wire} ("${reason}") — ${pair.ts.type} now declares it; remove the entry from PAIRS` });
    }
  }
  return errors;
}

// serde `RenameRule::apply_to_variant`; `null` (no rename_all) keeps the variant name.
const snakeVariant = (v) => [...v].map((ch, i) => (i > 0 && /[A-Z]/.test(ch) ? '_' : '') + ch.toLowerCase()).join('');
const VARIANT_RENAME_ALL = {
  lowercase: (v) => v.toLowerCase(),
  UPPERCASE: (v) => v.toUpperCase(),
  PascalCase: (v) => v,
  camelCase: (v) => v.charAt(0).toLowerCase() + v.slice(1),
  snake_case: snakeVariant,
  SCREAMING_SNAKE_CASE: (v) => snakeVariant(v).toUpperCase(),
  'kebab-case': (v) => snakeVariant(v).replace(/_/g, '-'),
  'SCREAMING-KEBAB-CASE': (v) => snakeVariant(v).toUpperCase().replace(/_/g, '-'),
};
const ENUM_RE = (name) => new RegExp(`^\\s*pub(?:\\([^)]*\\))?\\s+enum\\s+${name}\\s*\\{\\s*$`);
const UNIT_VARIANT_RE = /^\s*(?:r#)?([A-Za-z_][A-Za-z0-9_]*)\s*,?\s*$/;
const CONST_ARRAY_RE = (name) => new RegExp(`^\\s*pub(?:\\([^)]*\\))?\\s+const\\s+${name}\\s*:\\s*&?\\s*(?:'static\\s+)?\\[\\s*&\\s*(?:'static\\s+)?str\\s*(?:;\\s*\\d+\\s*)?\\]\\s*=\\s*&?\\s*\\[`);
const CONST_STR_RE = /^\s*pub(?:\([^)]*\))?\s+const\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*&\s*(?:'static\s+)?str\s*=\s*"([^"\\]*)"\s*;/;

/** `pairLabel` for an `ENUM_PAIRS` entry. */
export function enumPairLabel(pair) {
  return `${pair.rust.enum ?? pair.rust.consts} → ${pair.ts.type}`;
}

/**
 * Collect the wire values of `pub enum <rust.enum>` (unit variants, serde
 * `rename_all` / `rename` / `skip`) or of `pub const <rust.consts>: [&str; N]`
 * (string literals or same-file `pub const X: &str = "..."` names) in `source`.
 * Returns `{ values: [{ value, rustName, line }], declLine, errors }`; `values`
 * is `null` when the declaration is not found. Anything that may change the
 * emitted values and is not understood fails closed.
 */
export function extractRustEnumValues(source, rust, file) {
  const lines = logicalLines(stripRustComments(source));
  const errors = [];
  if (rust.consts) {
    const re = CONST_ARRAY_RE(rust.consts);
    const idx = lines.findIndex((l) => re.test(l.text));
    if (idx === -1) return { values: null, declLine: null, errors };
    const declLine = lines[idx].line;
    const strings = new Map();
    for (const l of lines) {
      const m = l.text.match(CONST_STR_RE);
      if (m) strings.set(m[1], m[2]);
    }
    const values = [];
    let text = lines[idx].text.replace(re, '');
    let closed = false;
    for (let i = idx; i < lines.length && !closed; i += 1) {
      if (i > idx) text = lines[i].text;
      const end = text.indexOf(']');
      if (end !== -1) {
        text = text.slice(0, end);
        closed = true;
      }
      for (const raw of text.split(',')) {
        const item = raw.trim();
        if (item === '') continue;
        const literal = item.match(/^"([^"\\]*)"$/);
        const named = item.match(/^(?:Self::|crate::[A-Za-z0-9_:]*::)?([A-Za-z_][A-Za-z0-9_]*)$/);
        if (literal) values.push({ value: literal[1], rustName: item, line: lines[i].line });
        else if (named && strings.has(named[1])) values.push({ value: strings.get(named[1]), rustName: named[1], line: lines[i].line });
        else errors.push({ file, line: lines[i].line, message: `const ${rust.consts}: item ${item} is not a string literal or a same-file pub const &str; extend scripts/check-protocol-field-parity.mjs` });
      }
    }
    if (!closed) errors.push({ file, line: declLine, message: `const ${rust.consts}: closing ] not found` });
    return { values: errors.length > 0 ? [] : values, declLine, errors };
  }

  const idx = lines.findIndex((l) => ENUM_RE(rust.enum).test(l.text));
  if (idx === -1) return { values: null, declLine: null, errors };
  const declLine = lines[idx].line;
  const enumAttrs = [];
  for (let i = idx - 1; i >= 0; i -= 1) {
    const l = lines[i].text.trim();
    if (ATTR_START_RE.test(l)) enumAttrs.push({ text: l, line: lines[i].line });
    else if (l === '') continue;
    else break;
  }
  const { renameAll, unsupported } = parseSerdeAttrs(enumAttrs, 'enum');
  for (const u of unsupported) errors.push(unsupportedError(file, `enum ${rust.enum}`, u));
  const renamer = renameAll === null ? (v) => v : VARIANT_RENAME_ALL[renameAll];
  if (!renamer) errors.push({ file, line: declLine, message: `enum ${rust.enum} has #[serde(rename_all = "${renameAll}")], which is not a serde rename rule` });
  if (errors.length > 0) return { values: [], declLine, errors };

  const values = [];
  let attrs = [];
  for (let i = idx + 1; i < lines.length; i += 1) {
    const l = lines[i].text.trim();
    if (l === '}') break;
    if (l === '') continue;
    if (ATTR_START_RE.test(l)) {
      attrs.push({ text: l, line: lines[i].line });
      continue;
    }
    const line = lines[i].line;
    const m = l.match(UNIT_VARIANT_RE);
    if (!m) {
      errors.push({ file, line, message: `enum ${rust.enum}: ${l} is not a unit variant (tuple, struct and explicit-discriminant variants are not supported); extend scripts/check-protocol-field-parity.mjs` });
      return { values: [], declLine, errors };
    }
    const serde = parseSerdeAttrs(attrs, 'variant');
    attrs = [];
    if (serde.unsupported.length > 0) {
      for (const u of serde.unsupported) errors.push(unsupportedError(file, `${rust.enum}::${m[1]}`, u));
      continue;
    }
    if (!serde.skip) values.push({ value: serde.rename ?? renamer(m[1]), rustName: m[1], line });
  }
  return { values: errors.length > 0 ? [] : values, declLine, errors };
}

const TS_TYPE_ALIAS_RE = (name) => new RegExp(`^\\s*(?:export\\s+)?(?:declare\\s+)?type\\s+${name}\\s*=`);

/**
 * Collect the members of `[export] type <typeName> = 'a' | 'b' ...;` in
 * `source` (one or several lines, a leading `|` allowed). Returns
 * `{ values: [{ value, line }], startLine, endLine, error? }`, or `null` when
 * the alias is not found. A member that is not a string literal is an `error`
 * (the union cannot be read, so nothing is compared).
 */
export function extractTsUnion(source, typeName) {
  const clean = cleanLines(source);
  const re = TS_TYPE_ALIAS_RE(typeName);
  const idx = clean.findIndex((line) => re.test(line));
  if (idx === -1) return null;
  const values = [];
  let error = null;
  let endLine = idx + 1;
  let done = false;
  for (let i = idx; i < clean.length && !done; i += 1) {
    let text = i === idx ? clean[i].replace(re, '') : clean[i];
    if (i > idx && text.trim() === '') break;
    const semi = text.indexOf(';');
    if (semi !== -1) {
      text = text.slice(0, semi);
      done = true;
    }
    endLine = i + 1;
    for (const raw of text.split('|')) {
      const member = raw.trim();
      if (member === '') continue;
      const m = member.match(/^'([^'\\]*)'$|^"([^"\\]*)"$/);
      if (m) values.push({ value: m[1] ?? m[2], line: i + 1 });
      else error ??= { line: i + 1, member };
    }
  }
  return { values, startLine: idx + 1, endLine, error };
}

/**
 * Compare one `ENUM_PAIRS` entry: every daemon wire value must be a member of
 * the TS union, an ignore entry, or a staged row (`staged`: value →
 * `{ file, line, adoption }`, a warning). Missing values and parse failures are
 * errors (`missingValue: { name, value, rustName }` on a missing value); stale
 * staged rows and ignore entries are warnings, as in `comparePair`. A TS member
 * the daemon does not emit is not reported (the app may still handle an older
 * daemon's value).
 */
export function compareEnumPair(pair, rustSource, tsSource, staged = new Map()) {
  const label = enumPairLabel(pair);
  const rustFile = pair.rust.file;
  const tsFile = pair.ts.file;
  const decl = pair.rust.consts ? `pub const ${pair.rust.consts}` : `pub enum ${pair.rust.enum}`;
  const rust = extractRustEnumValues(rustSource, pair.rust, rustFile);
  const errors = [...rust.errors];
  if (rust.values === null) errors.push({ file: rustFile, line: 1, message: `${label}: ${decl} not found` });
  const ts = extractTsUnion(tsSource, pair.ts.type);
  if (ts === null) errors.push({ file: tsFile, line: 1, message: `${label}: type ${pair.ts.type} = '...' | '...' not found` });
  else if (ts.error) errors.push({ file: tsFile, line: ts.error.line, message: `${label}: union member ${ts.error.member} of ${pair.ts.type} is not a string literal; declare the union inline or extend scripts/check-protocol-field-parity.mjs` });
  if (rust.values === null || ts === null || errors.length > 0) return errors;

  const tsValues = new Map(ts.values.map((v) => [v.value, v.line]));
  const emitted = new Set(rust.values.map((v) => v.value));
  const tsRange = `${tsFile}:${ts.startLine}-${ts.endLine}`;
  for (const v of rust.values) {
    if (tsValues.has(v.value) || Object.hasOwn(pair.ignore, v.value)) continue;
    const entry = staged.get(v.value);
    if (entry) {
      errors.push({
        file: rustFile,
        line: v.line,
        severity: 'warning',
        message: `${label}: staged daemon-first value ${pair.name} '${v.value}' (Rust ${v.rustName}) is not in ${pair.ts.type} yet (${tsRange}); app adoption pending: ${entry.adoption} (${entry.file}:${entry.line})`,
      });
      continue;
    }
    errors.push({
      file: rustFile,
      line: v.line,
      missingValue: { name: pair.name, value: v.value, rustName: v.rustName },
      message: `${label}: daemon value ${pair.name} '${v.value}' (Rust ${v.rustName}) is missing from ${pair.ts.type} (${tsRange}); add it to the union (and to every Record, switch and list over it), stage a daemon-first value in the "${STAGED_ENUM_HEADING}" table of ${STAGED_DOC}, or add an ignore entry with a reason to ENUM_PAIRS in scripts/check-protocol-field-parity.mjs for a value the FE never handles`,
    });
  }
  for (const [value, entry] of staged) {
    if (tsValues.has(value)) {
      errors.push({
        file: entry.file,
        line: entry.line,
        severity: 'warning',
        staleStaged: { name: pair.name, value },
        message: `${label}: stale staged value ${pair.name} '${value}' — ${pair.ts.type} now declares it (${tsFile}:${tsValues.get(value)}); remove the row from the "${STAGED_ENUM_HEADING}" table`,
      });
    } else if (!emitted.has(value)) {
      errors.push({ file: entry.file, line: entry.line, severity: 'warning', message: `${label}: staged value ${pair.name} '${value}' is not emitted by ${decl}; expected while its intentd change has not reached this checkout (docs lead the pin), otherwise remove the row (or fix a misspelled Value)` });
    }
  }
  for (const [value, reason] of Object.entries(pair.ignore)) {
    if (!emitted.has(value)) {
      errors.push({ file: rustFile, line: rust.declLine, severity: 'warning', message: `${label}: stale ignore entry '${value}' ("${reason}") — ${decl} no longer emits it; remove the entry from ENUM_PAIRS` });
    } else if (tsValues.has(value)) {
      errors.push({ file: tsFile, line: tsValues.get(value), severity: 'warning', message: `${label}: stale ignore entry '${value}' ("${reason}") — ${pair.ts.type} now declares it; remove the entry from ENUM_PAIRS` });
    }
  }
  return errors;
}

async function exists(p) {
  try {
    await fs.stat(p);
    return true;
  } catch {
    return false;
  }
}

/** The stdout line naming the submodule ref a pair's files were read from, or null when no ref is known. */
export function formatRefBanner(ref) {
  return formatBanner(ref, { check: 'check-protocol-field-parity', what: 'sources' });
}

/** The stderr warning for a submodule checkout that is off the recorded pin, or null. */
export function formatRefOffPinWarning(ref) {
  const remedy = ref?.pinDir
    ? `Run git submodule update --checkout ${ref.pinDir} and rerun without component overrides to compare against the pin.`
    : undefined;
  return formatOffPinWarning(ref, { remedy });
}

// Keep the manifest's canonical component identity separate from the selected
// path: source reads/diagnostics follow the latter, recorded gitlinks the former.
function selectFile(file, dirs) {
  const sub = submoduleOf(file);
  const explicit = sub !== null && dirs[sub] !== undefined;
  const dir = explicit ? dirs[sub] : sub;
  return { sub, dir, explicit, file: explicit ? path.join(dir, path.relative(sub, file)) : file };
}

// `{ source }` when readable, `{ skipped: true }` when the file's submodule is
// not initialized, `{ error }` when the path is stale inside an initialized
// submodule (or outside any submodule).
async function readManifestFile(root, { file, sub, dir, explicit }) {
  if (explicit && !dir) return { error: { file, line: 1, message: `selected ${sub} root must not be empty` } };
  if (sub && !(await exists(path.resolve(root, dir, '.git')))) {
    if (!explicit) return { skipped: true };
    return { error: { file, line: 1, message: `selected ${sub} root ${dir} is missing or not initialized (.git not found)` } };
  }
  if (explicit && !describeCheckout(root, dir, { pinDir: sub }).checkout) {
    return { error: { file, line: 1, message: `selected ${sub} root ${dir} is not a repository root with a readable HEAD` } };
  }
  if (!(await exists(path.resolve(root, file)))) {
    const where = sub ? `submodule ${dir} is initialized` : 'not inside a submodule';
    return { error: { file, line: 1, message: `manifest path ${file} does not exist (${where}); update PAIRS in scripts/check-protocol-field-parity.mjs` } };
  }
  try {
    return { source: await fs.readFile(path.resolve(root, file), 'utf8') };
  } catch (error) {
    return { error: { file, line: 1, message: `cannot read manifest path ${file}: ${error.code}` } };
  }
}

/**
 * Run every manifest pair against `root`; returns `{ errors, warnings, checked, skipped, refs, drift }`.
 * `warnings` are stale ignore entries, staged daemon-first fields and pin-drift fields; only
 * `errors` fail the check. The staged table is read from `root`'s `STAGED_DOC` (monorepo docs,
 * never a component root). `refs` holds one submodule ref per distinct component a compared file
 * was read from, in first-read order. Optional `intentdDir` / `feDir` select roots relative to
 * `root` (or absolute); unlike absent default submodules, explicitly selected missing roots fail.
 * Optional `base` names the ref of the upstream comparison (see the header); `drift` reports
 * what it did (`{ status, base?, baseSha?, notes }`, status `off` when no base was given).
 * Optional `enumPairs` (the CLI passes `ENUM_PAIRS`) are compared too, against the
 * `<STAGED_ENUM_HEADING>` table of the same document.
 */
export async function runChecks(root, pairs = PAIRS, { intentdDir, feDir, base, upstream = false, enumPairs = [] } = {}) {
  const errors = [];
  const warnings = [];
  const checked = [];
  const skipped = [];
  const refs = new Map();
  const compared = [];
  let stagedSource = '';
  try {
    stagedSource = await fs.readFile(path.resolve(root, STAGED_DOC), 'utf8');
  } catch (error) {
    errors.push({ file: STAGED_DOC, line: 1, message: `cannot read the staged daemon-first field table: ${error.code}` });
  }
  const { staged, errors: stagedErrors } = stagedSource ? parseStagedFields(stagedSource, STAGED_DOC, pairs) : { staged: new Map(), errors: [] };
  errors.push(...stagedErrors);
  const protocolDocs = await readProtocolDocs(root);
  const documentedFields = extractDocumentedRowFields(protocolDocs, pairs);
  const documentedKeys = new Set(documentedFields.map((doc) => `${doc.struct}.${doc.field}`));
  const pairsByStruct = new Map(pairs.map((p) => [p.rust.struct, p]));
  for (const [struct, fields] of staged) {
    const pair = pairsByStruct.get(struct);
    const label = pair ? pairLabel(pair) : struct;
    for (const [wire, entry] of fields) {
      if (documentedKeys.has(`${struct}.${wire}`)) continue;
      const docHint = struct === 'AgentLite'
        ? `dotted \`${struct}.${wire}\` or a top-level field bullet under \`**\`agent.list\` details.**\` in ${AGENTS_METHOD_DOC}`
        : struct === 'Workspace'
          ? `dotted \`${struct}.${wire}\` or a Workspace field bullet/list in ${WORKSPACE_METHOD_DOC}`
          : `dotted \`${struct}.${wire}\` in ${PROTOCOL_DIR}/`;
      const diag = {
        file: entry.file,
        line: entry.line,
        unmatchedStaged: { struct, wire },
        message: `${label}: staged field ${struct}.${wire} was not found in the contract fields extracted from ${PROTOCOL_DIR}/; document it with ${docHint} (so a missed or misspelled contract bullet cannot pass silently), or remove the row from the "${STAGED_HEADING}" table`,
      };
      if (upstream) warnings.push({ ...diag, severity: 'warning' });
      else errors.push(diag);
    }
  }
  const dirs = { 'packages/intentd': intentdDir, 'packages/cloudlands-fe': feDir };
  for (const pair of pairs) {
    const sources = [selectFile(pair.rust.file, dirs), selectFile(pair.ts.file, dirs)];
    const [rust, ts] = await Promise.all(sources.map((source) => readManifestFile(root, source)));
    // Only the bases the interface actually extends are read and applied.
    const inherits = ts.source === undefined ? [] : (pair.ts.inherits ?? []).filter((base) => extendsBase(ts.source, pair.ts.type, base.type));
    const baseSources = inherits.map((base) => selectFile(base.file, dirs));
    sources.push(...baseSources);
    const selectedPair = {
      ...pair,
      rust: { ...pair.rust, file: sources[0].file },
      ts: { ...pair.ts, file: sources[1].file, inherits: inherits.map((base, i) => ({ ...base, file: baseSources[i].file })) },
    };
    const bases = await Promise.all(baseSources.map((source) => readManifestFile(root, source)));
    for (const r of [rust, ts, ...bases]) if (r.error) errors.push(r.error);
    const missing = [rust.skipped && pair.rust.file, ts.skipped && pair.ts.file, ...bases.map((b, i) => b.skipped && inherits[i].file)].filter(Boolean);
    if (missing.length > 0) {
      skipped.push(`skipped: ${pairLabel(pair)} (${missing.join(', ')} missing — submodule not initialized)`);
      continue;
    }
    if (rust.error || ts.error || bases.some((b) => b.error)) continue;
    for (const { sub, dir } of sources) {
      if (sub && !refs.has(sub)) refs.set(sub, describeCheckout(root, dir, { pinDir: sub }));
    }
    const baseTexts = bases.map((b) => b.source);
    const pairStaged = staged.get(pair.rust.struct) ?? new Map();
    for (const d of comparePair(selectedPair, rust.source, ts.source, pairStaged, baseTexts)) (d.severity === 'warning' ? warnings : errors).push(d);
    const tsBlock = extractTsKeys(ts.source, pair.ts.type);
    const inherited = tsBlock === null ? { keys: [], errors: [] } : inheritedTsKeys(selectedPair, ts.source, baseTexts);
    if (tsBlock !== null && inherited.errors.length === 0) {
      const tsKeys = new Set([...tsBlock.keys.map((k) => k.name), ...inherited.keys.map((k) => k.name)]);
      const tsRange = `${selectedPair.ts.file}:${tsBlock.startLine}-${tsBlock.endLine}`;
      for (const doc of documentedFields) {
        if (doc.struct !== pair.rust.struct) continue;
        if (tsKeys.has(doc.field) || Object.hasOwn(pair.ignore, doc.field) || pairStaged.has(doc.field)) continue;
        const diag = {
          file: doc.file,
          line: doc.line,
          documented: { struct: doc.struct, wire: doc.field },
          message: `${pairLabel(pair)}: documented row field ${doc.struct}.${doc.field} is not declared by ${pair.ts.type} (${tsRange}); add a row to the "${STAGED_HEADING}" table of ${STAGED_DOC} in this docs PR (or add it to ${pair.ts.type}, or add an ignore entry with a reason in scripts/check-protocol-field-parity.mjs for a field the FE never reads)`,
        };
        if (upstream) warnings.push({ ...diag, severity: 'warning' });
        else errors.push(diag);
      }
    }
    compared.push({ pair, selectedPair, sources, texts: [rust.source, ts.source, ...baseTexts] });
    checked.push(pairLabel(pair));
  }
  const stagedValues = stagedSource && enumPairs.length > 0 ? parseStagedEnumValues(stagedSource, STAGED_DOC, enumPairs) : { staged: new Map(), errors: [] };
  errors.push(...stagedValues.errors);
  for (const pair of enumPairs) {
    const sources = [selectFile(pair.rust.file, dirs), selectFile(pair.ts.file, dirs)];
    const [rust, ts] = await Promise.all(sources.map((source) => readManifestFile(root, source)));
    for (const r of [rust, ts]) if (r.error) errors.push(r.error);
    const missing = [rust.skipped && pair.rust.file, ts.skipped && pair.ts.file].filter(Boolean);
    if (missing.length > 0) {
      skipped.push(`skipped: ${enumPairLabel(pair)} (${missing.join(', ')} missing — submodule not initialized)`);
      continue;
    }
    if (rust.error || ts.error) continue;
    for (const { sub, dir } of sources) {
      if (sub && !refs.has(sub)) refs.set(sub, describeCheckout(root, dir, { pinDir: sub }));
    }
    const selectedPair = { ...pair, rust: { ...pair.rust, file: sources[0].file }, ts: { ...pair.ts, file: sources[1].file } };
    const pairStaged = stagedValues.staged.get(pair.name) ?? new Map();
    for (const d of compareEnumPair(selectedPair, rust.source, ts.source, pairStaged)) (d.severity === 'warning' ? warnings : errors).push(d);
    compared.push({ kind: 'enum', pair, selectedPair, sources, texts: [rust.source, ts.source] });
    checked.push(enumPairLabel(pair));
  }
  const drift = base ? compareAgainstBase(root, base, { errors, warnings, refs, compared, pairs, enumPairs }) : { status: 'off', notes: [] };
  return { errors: drift.errors ?? errors, warnings, checked, skipped, refs: [...refs.values()], drift: { status: drift.status, base: drift.base, baseSha: drift.baseSha, notes: drift.notes } };
}

const missingKey = ({ struct, wire }) => `${struct}.${wire}`;
const isMismatch = (e) => e.missing || e.documented || e.missingValue;

/** `git fetch <remote> <branch>` when `base` is a remote-tracking branch, plain `git fetch` otherwise. */
function fetchCommand(base, cwd) {
  const full = gitOrNull(['rev-parse', '--symbolic-full-name', base], cwd) ?? '';
  let m = full.match(/^refs\/remotes\/([^/]+)\/(.+)$/);
  // An unfetched origin/main does not resolve; trust the spelling when it names a configured remote.
  if (!m && !full) {
    const spelled = base.match(/^(?:refs\/remotes\/)?([^/]+)\/(.+)$/);
    if (spelled && (gitOrNull(['remote'], cwd) ?? '').split('\n').includes(spelled[1])) m = spelled;
  }
  return m ? `git fetch ${m[1]} ${m[2]}` : 'git fetch';
}

/**
 * Re-run each missing field the way monorepo-consumer-checks would against `base` and downgrade
 * the ones that pass there to pin-drift warnings. Mutates `warnings`; returns
 * `{ status, base, baseSha?, notes, errors? }` where `errors` replaces the first-pass errors.
 * Statuses: `no-missing-fields`, `at-pins`, `unresolved`, `base-is-head`, `base-unreadable`, `compared`.
 */
function compareAgainstBase(root, base, { errors, warnings, refs, compared, pairs, enumPairs = [] }) {
  const absRoot = path.resolve(root);
  const result = { base, notes: [] };
  if (!errors.some(isMismatch)) return { ...result, status: 'no-missing-fields' };
  // A component the checkout moved (off its pin, or dirty) plays the PR head upstream.
  const moved = new Set([...refs].filter(([, ref]) => ref.checkout && ref.pin && (ref.checkout !== ref.pin || ref.dirty)).map(([sub]) => sub));
  if (moved.size === 0) return { ...result, status: 'at-pins' };
  const baseSha = gitOrNull(['rev-parse', '--verify', '--quiet', `${base}^{commit}`], absRoot);
  const fetch = fetchCommand(base, absRoot);
  const fetchHint = `If the missing field(s) above came from newer component main, run ${fetch} and rerun.`;
  if (!baseSha) {
    result.notes.push(`the comparison against ${base} that monorepo-consumer-checks makes was skipped: ${base} does not resolve to a commit. ${fetchHint}`);
    return { ...result, status: 'unresolved' };
  }
  result.baseSha = baseSha;
  if (baseSha === gitOrNull(['rev-parse', 'HEAD'], absRoot)) return { ...result, status: 'base-is-head' };
  const baseDoc = gitOrNull(['show', `${baseSha}:${STAGED_DOC}`], absRoot, { trim: false });
  const baseStaged = baseDoc === null ? null : parseStagedFields(baseDoc, `${base}:${STAGED_DOC}`, pairs);
  if (!baseStaged || baseStaged.errors.length > 0) {
    result.notes.push(`the comparison against ${base} (${short(baseSha)}) was skipped: ${base}:${STAGED_DOC} is ${baseStaged ? 'malformed there' : 'not readable'}. ${fetchHint}`);
    return { ...result, status: 'base-unreadable' };
  }
  // A <ref> that predates (or broke) the enum table compares no enum value; field drift still runs.
  const baseValues = enumPairs.length > 0 ? parseStagedEnumValues(baseDoc, `${base}:${STAGED_DOC}`, enumPairs) : null;
  const baseEnumStaged = baseValues && baseValues.errors.length === 0 ? baseValues.staged : null;
  const basePins = new Map();
  // `fellBack` marks a component whose base-pin text was unavailable, so the comparison used its checkout.
  let fellBack = false;
  const readAtBase = (source, text) => {
    if (!source.sub || moved.has(source.sub)) return { text };
    const dir = path.resolve(absRoot, source.dir);
    if (!basePins.has(source.sub)) {
      const pin = gitOrNull(['rev-parse', '--verify', '--quiet', `${baseSha}:${source.sub}`], absRoot);
      const inClone = pin !== null && gitOrNull(['cat-file', '-e', `${pin}^{commit}`], dir) !== null;
      basePins.set(source.sub, { pin, inClone, noted: new Set() });
    }
    const entry = basePins.get(source.sub);
    const note = (key, message) => {
      fellBack = true;
      if (!entry.noted.has(key)) {
        entry.noted.add(key);
        result.notes.push(message);
      }
    };
    if (!entry.pin) {
      note('pin', `${base} records no ${source.sub} gitlink; its checkout was compared instead.`);
      return { text };
    }
    if (!entry.inClone) {
      note('pin', `${base}'s ${source.sub} pin ${short(entry.pin)} is not in the local clone; its checkout was compared instead (git -C ${source.dir} fetch origin to compare against it).`);
      return { text };
    }
    const objectPath = path.relative(source.dir, source.file);
    const shown = gitOrNull(['show', `${entry.pin}:${objectPath}`], dir, { trim: false });
    if (shown === null) {
      note(objectPath, `${objectPath} does not exist at ${base}'s ${source.sub} pin ${short(entry.pin)} (moved there?); its checkout was compared instead.`);
      return { text };
    }
    return { text: shown, pin: entry.pin };
  };
  const passes = new Map();
  let enumNoted = false;
  for (const { kind, pair, selectedPair, sources, texts } of compared) {
    if (kind === 'enum') {
      if (!errors.some((e) => e.missingValue?.name === pair.name)) continue;
      if (!baseEnumStaged) {
        fellBack = true;
        if (!enumNoted) result.notes.push(`the enum value comparison against ${base} (${short(baseSha)}) was skipped: the "${STAGED_ENUM_HEADING}" table of ${base}:${STAGED_DOC} is missing or malformed.`);
        enumNoted = true;
        continue;
      }
      const [rust, ts] = sources.map((source, i) => readAtBase(source, texts[i]));
      const stagedHere = baseEnumStaged.get(pair.name) ?? new Map();
      const baseDiags = compareEnumPair(selectedPair, rust.text, ts.text, stagedHere);
      const baseBroken = baseDiags.filter((d) => d.severity !== 'warning' && !d.missingValue);
      if (baseBroken.length > 0) {
        fellBack = true;
        result.notes.push(`the comparison of ${enumPairLabel(pair)} against ${base} (${short(baseSha)}) could not run: ${baseBroken[0].message}`);
        continue;
      }
      const stillMissing = new Set(baseDiags.filter((d) => d.missingValue).map((d) => d.missingValue.value));
      const baseTsValues = new Set((extractTsUnion(ts.text, pair.ts.type)?.values ?? []).map((v) => v.value));
      for (const e of errors) {
        if (e.missingValue?.name !== pair.name || stillMissing.has(e.missingValue.value)) continue;
        const why = stagedHere.has(e.missingValue.value)
          ? `staged in ${base}:${STAGED_DOC}`
          : baseTsValues.has(e.missingValue.value) && ts.pin
            ? `declared by ${pair.ts.type} at ${base}'s ${path.basename(sources[1].sub)} pin ${short(ts.pin)}`
            : null;
        if (why) {
          passes.set(e, `${enumPairLabel(pair)}: pin drift: daemon value ${pair.name} '${e.missingValue.value}' (Rust ${e.missingValue.rustName}) is missing locally but passes against ${base} (${short(baseSha)}), the comparison monorepo-consumer-checks makes: ${why}. This monorepo worktree is older than ${base}; rebase it onto ${base} to compare locally.`);
        }
      }
      continue;
    }
    const [rust, ts, ...bases] = sources.map((source, i) => readAtBase(source, texts[i]));
    const stagedHere = baseStaged.staged.get(pair.rust.struct) ?? new Map();
    const baseTexts = bases.map((b) => b.text);
    const baseDiags = comparePair(selectedPair, rust.text, ts.text, stagedHere, baseTexts);
    // The base comparison must itself run cleanly: a parse failure there excuses nothing.
    const baseBroken = baseDiags.filter((d) => d.severity !== 'warning' && !d.missing);
    if (baseBroken.length > 0) {
      fellBack = true;
      result.notes.push(`the comparison of ${pairLabel(pair)} against ${base} (${short(baseSha)}) could not run: ${baseBroken[0].message}`);
      continue;
    }
    const stillMissing = new Set(baseDiags.filter((d) => d.missing).map((d) => missingKey(d.missing)));
    const baseTsKeys = new Set([
      ...(extractTsKeys(ts.text, pair.ts.type)?.keys ?? []),
      ...inheritedTsKeys(selectedPair, ts.text, baseTexts).keys,
    ].map((k) => k.name));
    for (const e of errors) {
      if (e.missing && e.missing.struct === pair.rust.struct && !stillMissing.has(missingKey(e.missing))) {
        // Passing only because the daemon at <base>'s pin does not emit the field is not drift.
        const why = stagedHere.has(e.missing.wire)
          ? `staged in ${base}:${STAGED_DOC}`
          : baseTsKeys.has(e.missing.wire) && ts.pin
            ? `declared by ${pair.ts.type} at ${base}'s ${path.basename(sources[1].sub)} pin ${short(ts.pin)}`
            : null;
        if (why) {
          passes.set(e, `${pairLabel(pair)}: pin drift: emitted field ${e.missing.struct}.${e.missing.wire} (Rust ${e.missing.rustName}) is missing locally but passes against ${base} (${short(baseSha)}), the comparison monorepo-consumer-checks makes: ${why}. This monorepo worktree is older than ${base}; rebase it onto ${base} to compare locally.`);
        }
      } else if (e.documented && e.documented.struct === pair.rust.struct) {
        const why = stagedHere.has(e.documented.wire)
          ? `staged in ${base}:${STAGED_DOC}`
          : baseTsKeys.has(e.documented.wire) && ts.pin
            ? `declared by ${pair.ts.type} at ${base}'s ${path.basename(sources[1].sub)} pin ${short(ts.pin)}`
            : null;
        if (why) {
          passes.set(e, `${pairLabel(pair)}: pin drift: documented row field ${e.documented.struct}.${e.documented.wire} is missing locally but passes against ${base} (${short(baseSha)}), the comparison monorepo-consumer-checks makes: ${why}. This monorepo worktree is older than ${base}; rebase it onto ${base} to compare locally.`);
        }
      }
    }
  }
  for (const [e, message] of passes) warnings.push({ file: e.file, line: e.line, severity: 'warning', message });
  const remaining = errors.filter((e) => !passes.has(e));
  if (remaining.some(isMismatch)) {
    result.notes.push(fellBack
      ? `the missing field(s) above were not fully compared against ${base} (${short(baseSha)}) — see the note(s) above — so they may still come from newer main. If ${base} is stale, run ${fetch} and rerun.`
      : `the missing field(s) above also fail against ${base} (${short(baseSha)}), the comparison monorepo-consumer-checks makes, so they come from the component checkout, not from newer main. If ${base} is stale, run ${fetch} and rerun.`);
  }
  return { ...result, status: 'compared', errors: remaining };
}

async function readDirectFile(root, file) {
  try {
    return { source: await fs.readFile(path.resolve(root, file), 'utf8') };
  } catch (error) {
    return { error: { file, line: 1, message: `cannot read ${file}: ${error.code}` } };
  }
}

function selectTsPath(file, feDir) {
  if (feDir === undefined) return file;
  if (!feDir) return '';
  const sub = submoduleOf(file);
  return sub === FE_SUBMODULE ? path.join(feDir, path.relative(sub, file)) : file;
}

/**
 * Remove staged rows from `docs/protocol/versioning.md` whose field is already
 * declared by the corresponding frontend TypeScript type (including `inherits`),
 * and, for `enumPairs`, staged enum value rows the frontend union now declares.
 * Reads TS files directly (no `.git` required, so partial single-blob fetches
 * in `scripts/auto-bump-submodules.sh` work). Fails closed on any parse or read
 * error without modifying the file.
 */
export async function pruneStagedFields(root, pairs = PAIRS, { feDir, write = true, enumPairs = [] } = {}) {
  const errors = [];
  let stagedSource = '';
  try {
    stagedSource = await fs.readFile(path.resolve(root, STAGED_DOC), 'utf8');
  } catch (error) {
    errors.push({ file: STAGED_DOC, line: 1, message: `cannot read the staged daemon-first field table: ${error.code}` });
    return { errors, removed: [], wrote: false };
  }
  const { staged, errors: stagedErrors } = parseStagedFields(stagedSource, STAGED_DOC, pairs);
  if (stagedErrors.length > 0) return { errors: stagedErrors, removed: [], wrote: false };
  const stagedValues = enumPairs.length > 0 ? parseStagedEnumValues(stagedSource, STAGED_DOC, enumPairs) : { staged: new Map(), errors: [] };
  if (stagedValues.errors.length > 0) return { errors: stagedValues.errors, removed: [], wrote: false };
  if (staged.size === 0 && stagedValues.staged.size === 0) return { errors: [], removed: [], wrote: false };

  const removed = [];
  for (const pair of pairs) {
    const structStaged = staged.get(pair.rust.struct);
    if (!structStaged || structStaged.size === 0) continue;
    const label = pairLabel(pair);
    const tsFile = selectTsPath(pair.ts.file, feDir);
    if (!tsFile) {
      errors.push({ file: pair.ts.file, line: 1, message: `selected ${FE_SUBMODULE} root must not be empty` });
      continue;
    }
    const tsRead = await readDirectFile(root, tsFile);
    if (tsRead.error) {
      errors.push(tsRead.error);
      continue;
    }
    const ts = extractTsKeys(tsRead.source, pair.ts.type);
    if (ts === null) {
      errors.push({ file: tsFile, line: 1, message: `${label}: export interface ${pair.ts.type} / export const ${pair.ts.type} = z.object({ not found` });
      continue;
    }
    const inherits = (pair.ts.inherits ?? []).filter((base) => extendsBase(tsRead.source, pair.ts.type, base.type));
    const selectedInherits = inherits.map((base) => ({ ...base, file: selectTsPath(base.file, feDir) }));
    const baseReads = await Promise.all(selectedInherits.map((base) => readDirectFile(root, base.file)));
    let baseFailed = false;
    for (const r of baseReads) {
      if (r.error) {
        errors.push(r.error);
        baseFailed = true;
      }
    }
    if (baseFailed) continue;
    const selectedPair = { ...pair, ts: { ...pair.ts, file: tsFile, inherits: selectedInherits } };
    const inherited = inheritedTsKeys(selectedPair, tsRead.source, baseReads.map((r) => r.source));
    if (inherited.errors.length > 0) {
      errors.push(...inherited.errors);
      continue;
    }
    const tsKeys = new Set([...ts.keys.map((k) => k.name), ...inherited.keys.map((k) => k.name)]);
    for (const [wire, entry] of structStaged) {
      if (tsKeys.has(wire)) removed.push({ struct: pair.rust.struct, wire, line: entry.line });
    }
  }
  for (const pair of enumPairs) {
    const pairStaged = stagedValues.staged.get(pair.name);
    if (!pairStaged || pairStaged.size === 0) continue;
    const tsFile = selectTsPath(pair.ts.file, feDir);
    if (!tsFile) {
      errors.push({ file: pair.ts.file, line: 1, message: `selected ${FE_SUBMODULE} root must not be empty` });
      continue;
    }
    const tsRead = await readDirectFile(root, tsFile);
    if (tsRead.error) {
      errors.push(tsRead.error);
      continue;
    }
    const union = extractTsUnion(tsRead.source, pair.ts.type);
    if (union === null || union.error) {
      errors.push({ file: tsFile, line: union?.error?.line ?? 1, message: `${enumPairLabel(pair)}: string-literal union ${pair.ts.type} not readable` });
      continue;
    }
    const declared = new Set(union.values.map((v) => v.value));
    for (const [value, entry] of pairStaged) {
      if (declared.has(value)) removed.push({ struct: pair.name, wire: value, line: entry.line });
    }
  }
  if (errors.length > 0 || removed.length === 0) return { errors, removed: [], wrote: false };

  const updated = removeStagedRows(stagedSource, new Set(removed.map((r) => r.line)));
  const recheck = parseStagedFields(updated, STAGED_DOC, pairs);
  if (recheck.errors.length > 0) return { errors: recheck.errors, removed: [], wrote: false };
  const recheckValues = enumPairs.length > 0 ? parseStagedEnumValues(updated, STAGED_DOC, enumPairs) : { errors: [] };
  if (recheckValues.errors.length > 0) return { errors: recheckValues.errors, removed: [], wrote: false };
  if (write) await fs.writeFile(path.resolve(root, STAGED_DOC), updated, 'utf8');
  return { errors: [], removed, wrote: write, updated };
}

async function main() {
  const { values, positionals } = parseArgs({
    options: {
      'intentd-dir': { type: 'string' },
      'fe-dir': { type: 'string' },
      base: { type: 'string' },
      upstream: { type: 'boolean' },
      'prune-staged': { type: 'boolean' },
      'list-ts-files': { type: 'boolean' },
    },
    allowPositionals: true,
  });
  if (values['list-ts-files']) {
    if (positionals.length > 0) throw new Error('Usage: check-protocol-field-parity.mjs --list-ts-files');
    for (const rel of listTsFiles()) console.log(rel);
    return;
  }
  if (positionals.length > 1) {
    throw new Error('Usage: check-protocol-field-parity.mjs [root] [--intentd-dir DIR] [--fe-dir DIR] [--base REF] [--upstream] [--prune-staged] [--list-ts-files]');
  }
  const root = positionals[0] ? path.resolve(positionals[0]) : process.cwd();
  if (values['prune-staged']) {
    const { errors, removed } = await pruneStagedFields(root, PAIRS, { feDir: values['fe-dir'], enumPairs: ENUM_PAIRS });
    if (errors.length > 0) {
      for (const e of errors) console.error(formatDiagnostic(e));
      process.exitCode = 1;
      return;
    }
    if (removed.length > 0) {
      console.log(`Pruned ${removed.length} stale staged row(s) from ${STAGED_DOC}: ${removed.map((r) => `${r.struct}.${r.wire}`).join(', ')}.`);
    } else {
      console.log(`No stale staged rows in ${STAGED_DOC}.`);
    }
    return;
  }
  const { errors, warnings, checked, skipped, refs, drift } = await runChecks(root, PAIRS, {
    intentdDir: values['intentd-dir'], feDir: values['fe-dir'], base: values.base || undefined, upstream: Boolean(values.upstream), enumPairs: ENUM_PAIRS,
  });
  for (const ref of refs) {
    const banner = formatRefBanner(ref);
    const offPin = formatRefOffPinWarning(ref);
    if (banner) console.log(banner);
    if (offPin) console.error(offPin);
  }
  for (const s of skipped) console.log(s);
  for (const w of warnings) console.error(formatDiagnostic(w));
  const warningSummary = warnings.length > 0 ? `${warnings.length} warning(s): stale ignore entries, staged daemon-first fields or values, or pin drift` : '';
  if (errors.length === 0) {
    const suffix = warningSummary ? ` ${warningSummary}; see the warnings above.` : '';
    console.log(`Protocol field parity holds for ${checked.length} pair(s): ${checked.join('; ')}.${suffix}`);
    return;
  }
  for (const e of errors) console.error(formatDiagnostic(e));
  for (const note of drift.notes) console.error(`note: ${note}`);
  console.error(`check-protocol-field-parity: ${errors.length} error(s)${warningSummary ? `, ${warningSummary}` : ''}`);
  process.exitCode = 1;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await main();
