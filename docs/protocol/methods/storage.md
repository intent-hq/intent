> Part of the [Intent JSON-RPC protocol docs](../README.md) — §5.61 `storage.*` (disk space monitoring and prioritized cleanup).

### 5.61 Storage monitoring and cleanup — `storage.*`

Daemon-owned disk-space monitoring, consumption-rate prediction, and prioritized cleanup of Intent-managed temporary work (orphaned trash, caches, logs, untracked build artifacts, and clean archived workspaces). All methods are **daemon-global** (no `workspaceId`) and **owner-only** (administrator-only).

| Method | Params | Result |
| --- | --- | --- |
| storage.status | `{ rangeHours?: number, category?: string, limit?: number }` (`rangeHours` 1..=720, default 24; `limit` 1..=200, default 200) | `{ volume, rate, history, inventory, recentCleanups }` |
| storage.scan | `{ force?: boolean }` | `{ scanning: boolean, started: boolean }` |
| storage.delete | `{ itemIds: string[] }` (req, 1..=100) | `{ deleted: StorageCleanupItemResult[], failed: StorageCleanupFailure[], totalBytesFreed: number }` |
| storage.runCleanup | `{ dryRun?: boolean, includeArchivedWorkspaces?: boolean }` | `{ dryRun: boolean, deleted: StorageCleanupItemResult[], totalBytesFreed: number, remainingAvailableBytes: number \| null }` |

#### `storage.status`

Read-only snapshot served from persisted disk-space samples, cleanup logs, and the in-memory cached inventory (never performs a filesystem walk inline on the RPC read). When no inventory has been computed yet, or the cache is stale, `storage.status` triggers a single-flight background scan and reports `inventory.scanning: true`.

```ts
interface StorageVolumeSnapshot {
  mountPoint?: string;
  availableBytes: number;
  totalBytes: number;
  usedBytes: number;
  sampledAt: string; // RFC-3339 UTC
}

interface StorageRateSummary {
  consumptionBytesPerSec: number;        // positive = consuming disk, negative = freeing
  windowHours: number;
  sampleCount: number;
  predictedTimeToFullSecs: number | null; // null when rate <= noise floor or volume unavailable
}

interface StorageDiskSample {
  sampledAt: string;                      // RFC-3339 UTC
  availableBytes: number;
  totalBytes: number;
  consumptionBytesPerSec: number | null;  // local smoothed rate at this sample
}

interface StorageCategoryTotal {
  category: string;
  bytes: number;
  count: number;
}

interface StorageReclaimableItem {
  id: string;                             // deterministic opaque ID (never a raw user-supplied path)
  tier: number;                           // 1..=5 (1 = highest deletion priority)
  category:
    | "orphaned_trash"
    | "agent_tmp"
    | "os_temp"
    | "repo_cache"
    | "tool_outputs"
    | "daemon_script_output"
    | "daemon_agent_logs"
    | "daemon_old_logs"
    | "build_artifact"
    | "archived_workspace"
    | "orphaned_workspace";
  label: string;
  path: string;
  bytes: number;                          // physical allocated bytes (st_blocks * 512 on Unix)
  fileCount: number;
  idleDays: number;
  workspaceId: string | null;
  workspaceTitle: string | null;
  repository: string | null;              // targeted git repository (e.g. "owner/repo" or local repo name), when applicable
  artifactType: string | null;
  autoEligible: boolean;
  reason: string;
}

interface StorageInventorySnapshot {
  scannedAt: string | null;
  scanDurationMs: number | null;
  scanning: boolean;
  totalReclaimableBytes: number;
  activeWorkspacesBytes: number;
  protectedDirtyCount: number;
  protectedTrackedCount: number;
  byCategory: StorageCategoryTotal[];
  items: StorageReclaimableItem[];        // sorted by tier ASC, bytes DESC (capped at limit, default 200; fair per-category selection when category is omitted)
}

interface StorageCleanupLogEntry {
  id: string;
  deletedAt: string;
  path: string;
  category: string;
  tier: number;
  bytesFreed: number;
  trigger: "manual" | "auto_low_space" | "auto_predicted";
}
```

History is downsampled to at most 288 points across `rangeHours`, keeping the wire payload bounded well under `READ_PAYLOAD_BUDGET_BYTES`.

When `category` is omitted (or `"all"`), `inventory.items` returns up to `limit` items (default 200) allocated fairly across all non-empty categories (water-filling, prioritizing the largest categories on remainder slots) so large numbers of small Tier 1 temp directories cannot crowd out higher-tier categories such as `build_artifact` or `archived_workspace`. When `category` is specified, `inventory.items` returns up to `limit` items from that category. `inventory.byCategory` and `inventory.totalReclaimableBytes` always reflect the full cached inventory regardless of `category` or `limit`.

#### `storage.scan`

Starts a single-flight background scan using the parallel `gdu`-strategy walker (allocated physical blocks, `nlink > 1` hard-link deduplication, same-device check, no symlink traversal). If a scan is already running, returns `{ scanning: true, started: false }`. Completion emits `storage:updated` (§6.5).

#### `storage.delete`

Deletes one or more items from the latest cached inventory by opaque `id` (raw paths are never accepted over the wire). Before deleting each entry, the daemon re-verifies that:
- the path stays inside an Intent-managed root (`<workspaces_root>`, `<data_dir>`, `std::env::temp_dir()`, or `/tmp` with an Intent-owned prefix),
- the owning workspace (if any) has no active agents or running scripts,
- build artifact directories contain zero git-tracked files, and
- whole archived or orphaned workspace directories have no uncommitted changes or unpushed commits.

For clean archived workspaces that exist in the database, deletion retires the checkout folder while preserving database notes and conversation history. Emits `storage:cleanup-completed` and `storage:updated`.

#### `storage.runCleanup`

Runs one immediate evaluation pass of the proactive cleanup algorithm, deleting eligible items in priority order (`tier ASC, bytes DESC`, at most 100 items per call) until `availableBytes` reaches the effective free-space target `max(storage.targetFreeSpaceGb, storage.lowSpaceThresholdGb)` (re-checking available volume space between deletions) or all eligible items are exhausted. If `availableBytes` already meets or exceeds that effective target, deletes nothing and returns an empty `deleted` array. With `dryRun: true`, computes and returns the exact same target-bounded deletion plan (capped at 100 items) without removing files.

#### Priority tiers and exclusions

1. **Tier 1** — Orphaned trash and OS temp directories (`*.deleting-*`, `.export-staging`, `.import-staging`, `.repo-cache/.trash`, `<data_dir>/pulls`, stale per-agent folders inside `<temp_dir>/intentd-tmp-*`, and stale Intent-owned directories in both `std::env::temp_dir()` and `/tmp` such as `intentd-codex-home-*`, `intentd-npx-*`, `intentd-test-*`, `intentd-askpass-*`, `intentd-sandbox-*`, `intentd-git-*`, `intent-acp-*`, `intent-live-rig-*`, `cloudlands-*`).
2. **Tier 2** — Caches, old logs, and spilled outputs (per-repo `<workspaces_root>/.repo-cache/<owner>/<repo>` slots evicted through the repo-cache eviction lifecycle so origin recovery metadata in `.repo-cache/.evicted` is preserved, spilled `tool-outputs/` in inactive workspaces, old per-workspace `script-output/` and `agent-logs/`, rotated `intentd.*.log`).
3. **Tier 3** — Verified-untracked build artifacts inside archived, retired-residual, or orphaned workspaces.
4. **Tier 4** — Verified-untracked build artifacts inside idle active workspaces (no active agents/scripts, idle ≥ `storage.idleArtifactAgeHours`).
5. **Tier 5** — Clean archived or orphaned workspaces (zero uncommitted changes, zero unpushed/local-only commits).

Workspaces with active agents, running scripts, or recent activity within the idle grace window, actual source repositories outside `<workspaces_root>`, directories containing git-tracked files, and workspaces with uncommitted or unpushed work are never deleted.
