> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.41 Voice transcription — `voice.transcribe` / `voice.getWorkspaceVocabulary` / `voice.whisperModels.*`.

### 5.41 Voice transcription — `voice.transcribe` / `voice.getWorkspaceVocabulary` / `voice.whisperModels.*` *(v4.3; workspace vocabulary v5.1; local Whisper gated by `localWhisper: 1`)*

Daemon-owned speech-to-text behind a pluggable provider seam: the client records audio
(e.g. the desktop push-to-talk flow), ships it base64-encoded, and the daemon calls the
configured transcription provider — **ElevenLabs Scribe** (`scribe_v2`), **fal.ai** (model selected by `voice.fal.model`), **OpenAI**
(the configured `voice.openai.model`, default `gpt-4o-transcribe`; `whisper-1`
fallback), or **local Whisper** (whisper.cpp running inside the daemon, no API key;
see "Local Whisper" below) — and returns the transcript. Daemon-owned so the provider API keys live in
the daemon's file-backed secret store and **never reach clients** (the same 🔒 secret
guardrail as `linear.token`, §5.28: keys are never logged, echoed, or returned over the
wire). **Daemon-global**: no required `workspaceId` (like `stats.getRateHistory`,
§5.39) — since v5.1 `voice.transcribe` accepts an **optional** `workspaceId?` that
opts the call into workspace-vocabulary injection (see "Workspace vocabulary" below),
and the companion read RPC `voice.getWorkspaceVocabulary` is workspace-scoped
(`workspaceId` req).

| Method | Params | Result |
| --- | --- | --- |
| voice.transcribe | audio (req), mimeType?, language?, provider?, context?, workspaceId? *(v5.1)* | `{ text, provider, durationMs }` — `durationMs` always present, `null` when unknown |
| voice.getWorkspaceVocabulary *(v5.1)* | workspaceId (req) | `{ terms: string[] }` — the auto-derived workspace vocabulary, derived terms only (the user's `voice.vocabulary` is not merged in) |
| voice.whisperModels.list *(`localWhisper`)* | — | `{ models: WhisperModel[], selected }` — the local Whisper catalog with download state |
| voice.whisperModels.download *(`localWhisper`)* | model (req) | `{ state: "downloading" \| "ready" }` — starts a background download |
| voice.whisperModels.delete *(`localWhisper`)* | model (req) | `{ deleted: boolean }` — cancels a running download and removes the file |

**Params:**

- `audio` (req) — the recorded audio bytes, **base64-encoded** (standard alphabet,
  padded). Typically webm/opus (the FE `MediaRecorder` default) or wav; the daemon
  forwards the bytes to a cloud provider unchanged. **Local Whisper accepts WAV
  only** (see "Local Whisper" below). Missing, blank, invalid base64, or a
  payload that decodes to zero bytes → `-32602`. Capped at **25 MB decoded**
  (`26,214,400` bytes), enforced twice — pre-decode on the base64 text length and
  post-decode on the byte length — so an over-cap payload is rejected before any
  provider call (see errors below).
- `mimeType?` — the audio container MIME type (e.g. `"audio/webm"`, `"audio/wav"`);
  defaults to `"audio/webm"` when omitted or blank.
- `language?` — optional language hint, forwarded to the provider. When absent or
  blank, the `voice.language` setting (§5.12) fills the gap — see "Language
  resolution" below.
- `provider?` — per-call provider override: `"elevenlabs" | "openai" | "whisper" | "fal"` (the
  same enum as the `voice.provider` setting); any other value → `-32602`. Send
  `"whisper"` only to a daemon that advertises `localWhisper: 1`. Absent → the
  `voice.provider` setting (§5.12) selects the provider.
- `context?` — `{ prompt?: string, keyterms?: string[] }` — optional domain-vocabulary
  hints for transcription accuracy (e.g. workspace title, branch name, agent names).
  `keyterms` must be an array of strings (a non-array or non-string element →
  `-32602`; an explicit `null` is treated as absent). Mapped per provider — see
  "Context mapping" below.
- `workspaceId?` *(v5.1)* — opt-in workspace-vocabulary injection: when present and
  naming a known workspace, the daemon merges that workspace's auto-derived
  vocabulary into the transcription bias (see "Workspace vocabulary" below).
  **Tolerant by design**: an absent, unknown, or stale `workspaceId` (e.g. a
  workspace deleted since the client cached it) is never an error — the call behaves
  exactly like a no-`workspaceId` call; only a wrong **type** (a non-string value)
  → `-32602`.

**Result:**

- `text` — the transcript.
- `provider` — the provider that actually served the request (`"elevenlabs"`,
  `"openai"`, `"whisper"`, or `"fal"`), so clients can attribute the result when the setting
  (not a per-call override) chose it.
- `durationMs` — the transcribed **audio duration** in milliseconds as reported by the
  provider (ElevenLabs: the last word's `end` timestamp; OpenAI: the response
  `duration` field; local Whisper: the decoded audio length — not request latency). **Always present, `null` when the provider
  does not report it** (unlike the §5.39-style omitted-when-unset convention).

**Context mapping (per provider).** The daemon biases every transcription with the
user-editable **`voice.vocabulary`** setting (§5.12 — a string array defaulting to
`["Intent"]`; users add their own terms, the shipped default is minimal),
**read per call** — an absent or non-array stored value degrades to an empty list and
non-string elements are skipped, never an error — plus a fixed style hint ("Technical dictation in a
software-engineering app; preserve code identifiers and file paths verbatim.") — and,
when the call carries a `workspaceId` naming a known workspace, the auto-derived
**workspace vocabulary** (v5.1; see "Workspace vocabulary" below) — and merges the
request's `context` into it, in the fixed order user `voice.vocabulary` → workspace
auto-terms → `context.keyterms`:

- **OpenAI** — composed into the API's single free-form `prompt` parameter: the style
  hint, then `" Vocabulary: <terms comma-joined>."` (configured vocabulary +
  workspace auto-terms + `context.keyterms`, in that order), then `context.prompt`
  appended.
- **ElevenLabs** — the configured vocabulary and `context.keyterms` feed Scribe v2
  **keyterm prompting** (repeated `keyterms` form fields; requires `model_id:
  scribe_v2`): vocabulary first, then workspace auto-terms, then request keyterms;
  case-insensitive dedup (first
  spelling wins); blank and > 50-char terms skipped; hard cap of 100 total.
  `context.prompt` has no ElevenLabs equivalent and is **ignored** for this provider.
- **Local Whisper** — the same composed prompt as OpenAI, passed to whisper.cpp as
  its initial prompt (Whisper keeps roughly the last 224 tokens of it).

**Workspace vocabulary (v5.1).** When `voice.transcribe` carries a `workspaceId`, the
daemon injects that workspace's **auto-derived vocabulary** — unique/non-dictionary
and rare terms mined from the workspace's own docs, so project-specific identifiers
(e.g. "intentd", "clippy") transcribe correctly with no manual `voice.vocabulary`
entry — into the merge, between the user vocabulary and the request keyterms: user
`voice.vocabulary` → workspace auto-terms → `context.keyterms`, under the existing
rules above (case-insensitive dedup, first spelling wins; blank and > 50-char terms
skipped; hard cap of 100 total). Derivation sources are the workspace's root
`README` / `AGENTS` docs, the same docs one directory level down (e.g.
`packages/*/README.md`-style direct children), and the workspace's spec note; the
derived list is capped by the `voice.workspaceVocabulary.maxTerms` setting (§5.12 —
default 50, `0` disables derivation and injection entirely) and **content-hash
cached**: unchanged sources mean no re-extraction on subsequent calls (a source edit
or a `maxTerms` change takes effect on the next derivation). Per the `workspaceId?`
param above, a stale or unknown id degrades to no injection — never an error.

**Providers.** Both are typed REST engines over `reqwest` (the `intent-linear` /
`intent-sentry` pattern):

- **ElevenLabs** — multipart `POST https://api.elevenlabs.io/v1/speech-to-text` with
  `model_id: scribe_v2` (required for keyterm prompting).
- **OpenAI** — multipart `POST https://api.openai.com/v1/audio/transcriptions` with
  `model:` the configured `voice.openai.model` setting (§5.12; `gpt-4o-transcribe` |
  `gpt-4o-mini-transcribe` | `whisper-1`, default `gpt-4o-transcribe`), with a one-shot
  `whisper-1` fallback when the selected model is unavailable on the account (404 /
  model-not-found) — skipped when `whisper-1` itself is the selected model.

**Local Whisper (`localWhisper: 1`).** The daemon runs
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) in-process: no API key, and
the audio never leaves the daemon host. Hello advertises
`server.capabilities.localWhisper: 1` on a regular daemon built with the engine
(macOS, Linux and x86_64 Windows MSVC desktop builds; earlier Windows builds and
intentd-server lack it), and
on an orchestrator built with it while `voice.whisper.allowOnOrchestrator` is on
(default `true`; below). A node daemon, and an orchestrator with that setting off
(including hosted multi-tenant orchestrators, which pin it off), never advertise it
and refuse `voice.whisperModels.*` and `provider: "whisper"` with `-32003`
(`data.code: "node-mode"` / `"orchestrator-mode"`). Clients show the provider only
when the capability is present; older daemons answer `voice.whisperModels.*` with
`-32601` and reject `provider: "whisper"` with `-32602`.

- **Orchestrators.** `voice.whisper.allowOnOrchestrator` (§5.12; boolean, default
  `true`) controls whether an orchestrator advertises `localWhisper: 1`, serves
  `voice.whisperModels.*` and `provider: "whisper"`, and stores the models on its
  own host. Hosted multi-tenant orchestrators pin it to `false` so tenants do not
  run voice inference or share a model directory on the host. On a single-owner
  orchestrator it is on by default and changes only over the local UDS seat
  (`intentd settings voice.whisper.allowOnOrchestrator false` on the host, or
  `config.toml`); a `settings.update` or `settings.reset` over WSS fails `-32003`
  (`data.code: "forbidden"`). It is read live: requests follow it at once, and a
  connected client sees the capability change at its next `client.hello`. Regular
  and node daemons ignore it.

- **Audio.** WAV only (RIFF/WAVE: integer PCM 8/16/24/32-bit, IEEE float 32/64-bit,
  or `WAVE_FORMAT_EXTENSIBLE` wrapping either; any channel count and a sample rate
  from 4 kHz to 384 kHz — the daemon downmixes to mono and resamples to 16 kHz; at
  most 30 minutes). Other containers, other sample rates and longer clips →
  `-32602` (e.g. `"local Whisper needs WAV audio (audio/wav)"`). The desktop client
  converts its webm/opus recording to 16 kHz mono WAV before sending.
- **Models.** `voice.whisper.model` (§5.12) picks one of a fixed catalog of ggml
  models, downloaded from the public `ggerganov/whisper.cpp` model repository and
  stored under `~/.intent/models/whisper/` on the daemon host. A download is kept
  only when both its size and its SHA-256 match the catalog.

  | `id` | `sizeBytes` | `englishOnly` |
  | --- | --- | --- |
  | `tiny` | 77,691,713 | false |
  | `base` *(default)* | 147,951,465 | false |
  | `base.en` | 147,964,211 | true |
  | `small` | 487,601,967 | false |
  | `small.en` | 487,614,201 | true |
  | `large-v3-turbo-q5_0` | 574,041,195 | false |

  English-only models ignore the language hint. The daemon keeps the last-used
  model loaded and runs one local transcription at a time.

**`voice.whisperModels.list`** → `{ models, selected }`: `selected` is the
`voice.whisper.model` value; `models` lists the catalog in the order above, each
`{ id, sizeBytes, englishOnly, state, downloadedBytes, error }`:

- `state` — `"absent"` (not on disk), `"downloading"`, or `"ready"`.
- `downloadedBytes` — bytes received while downloading, `sizeBytes` when ready,
  `0` when absent.
- `error` — why the last download of this model failed (network, HTTP status,
  size or SHA-256 mismatch), else `null`; cleared by the next download or a delete.

There is no progress notification: clients poll `list` while a model downloads.

**`voice.whisperModels.download { model }`** starts a background download and
returns at once with `{ state }`: `"ready"` when the model is already on disk (no
request is made), else `"downloading"` (a second call while one runs joins it).
It does not change `voice.whisper.model`.

**`voice.whisperModels.delete { model }`** cancels a running download of `model`,
removes the file and clears its `error` → `{ deleted }`, `true` when there was a file
or a download. Deleting the selected model is allowed; transcription then fails with
`voice-whisper-model-missing` until it is downloaded again.

For all three: a missing `model` or one outside the catalog → `-32602`. They are
administrator-only: any per-principal caller (a host member, a guest, an agent) is
refused with `-32003` `forbidden`, because they write and delete files on the daemon
host.

```json
// → request
{ "jsonrpc":"2.0","id":99,"method":"voice.whisperModels.list","params":{} }
// ← response
{ "jsonrpc":"2.0","id":99,"result":{ "selected":"base", "models":[
  { "id":"tiny","sizeBytes":77691713,"englishOnly":false,"state":"absent","downloadedBytes":0,"error":null },
  { "id":"base","sizeBytes":147951465,"englishOnly":false,"state":"downloading","downloadedBytes":52428800,"error":null },
  { "id":"base.en","sizeBytes":147964211,"englishOnly":true,"state":"ready","downloadedBytes":147964211,"error":null } ] } }
```

(The example shows three of the six rows.)

**Language resolution.** The language hint the daemon forwards to the provider is
resolved as: per-call `language` → the `voice.language` setting (§5.12) → none
(provider auto-detection). Both rungs are trimmed and a blank value behaves like
omitted — a whitespace-only per-call `language` falls through to the setting, and a
blank stored setting is treated as unset. The setting is an optional ISO-639-1 string
with no default, TOML-backed under `[voice]` like `voice.provider`.

**Settings & secrets (§5.12).** `voice.provider` (enum: `elevenlabs` | `openai` |
`whisper` | `fal`, default `elevenlabs`; an invalid stored value silently falls back to the default) selects the
provider when the call carries no override — selection order: per-call `provider` →
`voice.provider` setting → `elevenlabs`. `voice.language` supplies the default
transcription language hint (see "Language resolution" above). `voice.openai.model`
selects the OpenAI
transcription model (see "Providers" above). `voice.workspaceVocabulary.maxTerms`
caps the auto-derived workspace vocabulary (v5.1; see "Workspace vocabulary" above).
`voice.whisper.model` selects the local Whisper model (see "Local Whisper" above);
local Whisper has no key.
The API keys are the **sensitive** catalog
entries `voice.elevenlabs.apiKey`, `voice.openai.apiKey`, or `voice.fal.apiKey`, persisted to the daemon's
file-backed secret store (`~/intent/.secrets.json`, `0600`) and settable via
`settings.update` — the FE "connect" flow, exactly like `linear.token`. Key resolution
is **secret store first, then env fallback** (`ELEVENLABS_API_KEY` / `OPENAI_API_KEY`);
empty/whitespace-only values are treated as absent at both levels.

**Errors** (§9):

- Caller-input problems — missing/blank/invalid-base64/zero-byte `audio`, an unknown
  `provider` value, a malformed `context.keyterms`, a non-string `workspaceId`
  *(v5.1)* — → `-32602` with the generic `error.data.code: "invalid-params"`
  discriminator (no voice-specific `-32602` data codes). A **stale or unknown**
  `workspaceId` is deliberately NOT among these — it is tolerated (see "Workspace
  vocabulary" above); only the wrong type errors.
- **Audio too large** (over the 25 MB cap, either enforcement point) → `-32602`
  (`"audio exceeds the 25 MB limit"`) — rejected before any provider call.
- **No API key configured** for the selected provider → `-32603` with the generic
  `"Internal error"` message and **structured** `error.data` *(v4.4;
  monorepo#1448)*: `{ "code": "voice-no-api-key", "detail": "<descriptive message>" }`.
  Clients match `data.code` to surface an actionable "configure in Settings" hint
  (the `detail` names the provider and both key sources), keeping a message sniff on
  the detail text only as a fallback for pre-4.4 daemons — whose `error.data` was the
  same descriptive text as a plain string, byte-identical to today's `data.detail`:

  ```json
  { "code": -32603, "message": "Internal error",
    "data": { "code": "voice-no-api-key",
      "detail": "voice not configured: voice: no API key found for elevenlabs (set voice.elevenlabs.apiKey or ELEVENLABS_API_KEY)" } }
  ```

- **Local Whisper model not downloaded** (the selected `voice.whisper.model` is
  absent or still downloading) → the same `-32603` / `"Internal error"` envelope with
  `error.data = { "code": "voice-whisper-model-missing", "detail": "<descriptive
  message>" }`, so clients offer the model download instead of a key prompt.

  These two are the only voice-specific data codes; no other `voice.transcribe`
  failure carries one.
- **Local Whisper audio** that is not WAV → `-32602`; a model load or inference
  failure → `-32603` with a plain-string `error.data`.
- **Provider HTTP failure** (auth rejection, rate limit, 5xx, decode errors) →
  `-32603` with the provider's error detail in `error.data` (a plain string,
  unchanged in 4.4 — e.g.
  `"voice auth error: elevenlabs returned 401 Unauthorized: …"`); the API key
  never appears in the error.

```json
// → request
{ "jsonrpc":"2.0","id":97,"method":"voice.transcribe","params":{
  "audio":"GkXfo59ChoEBQveBAULygQRC…","mimeType":"audio/webm","language":"en",
  "workspaceId":"ws-abc",
  "context":{ "keyterms":["cloudlands-fe","submodule","clippy"] } } }
// ← response
{ "jsonrpc":"2.0","id":97,"result":{
  "text":"Bump the cloudlands-fe submodule and rerun clippy.",
  "provider":"elevenlabs","durationMs":3200 } }
```

**`voice.getWorkspaceVocabulary` *(v5.1)*.** The read RPC serving a workspace's
auto-derived vocabulary — the **derived terms only** (the user's `voice.vocabulary`
is a separate §5.12 setting and is not merged in) — for clients that transcribe
**outside** the daemon (e.g. the desktop OS-engine dictation path) and for Settings
previews, so both engines bias with the same terms. The response is served from the
same content-hash cache the `voice.transcribe` injection uses (unchanged sources ⇒
no re-extraction), already capped by `voice.workspaceVocabulary.maxTerms`
(`{ "terms": [] }` when the setting is `0` or nothing derives). Unlike the tolerant
`workspaceId?` on `voice.transcribe`, the param here is **required** and validated:
an unknown `workspaceId` is the standard not-found error (`-32602` with
`error.data.code: "not-found"`, §9).

```json
// → request
{ "jsonrpc":"2.0","id":98,"method":"voice.getWorkspaceVocabulary","params":{
  "workspaceId":"ws-abc" } }
// ← response
{ "jsonrpc":"2.0","id":98,"result":{
  "terms":["intentd","clippy","cloudlands-fe","TOON"] } }
```

