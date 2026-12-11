# Host monitoring runbook (Grafana Cloud Free + Alloy)

Linux host metrics for `intent1`, `intent-cache`, and `intent-ci1`–`intent-ci5`
ship to **Grafana Cloud Free** ($0/mo) through **Grafana Alloy**'s embedded
Unix exporter (`prometheus.exporter.unix`, equivalent to `node_exporter`).
Everything needed to install and roll it out lives in
[`infra/monitoring/`](../infra/monitoring/).

```
prometheus.exporter.unix (trimmed collectors + device/mount filters)
  └─▶ prometheus.scrape (60s)
        └─▶ prometheus.relabel (metric allowlist + job/instance labels)
              └─▶ prometheus.remote_write ──HTTPS Basic Auth──▶ Grafana Cloud
```

| File | Installed as | Role |
|---|---|---|
| `config.alloy` | `/etc/alloy/config.alloy` | Embedded Unix exporter, Docker/veth/partition exclusions, metric allowlist, 60 s scrape, Grafana Cloud `remote_write` |
| `alloy-override.conf` | `/etc/systemd/system/alloy.service.d/intent-monitoring.conf` | Loads `/etc/alloy/grafana-cloud.env`, runs `check-env.sh` pre-start, caps memory at 256 MB and CPU/IO weight at 50 |
| `check-env.sh` | `/usr/local/lib/intent-monitoring/check-env.sh` | Verifies credentials file permissions (`0600`/`0640`) and non-empty URL/user/token without printing secrets |
| `install.sh` | — | Idempotent Ubuntu installer (Grafana APT repo, `alloy`, config, `alloy validate`, systemd service, opt-in `--remove-datadog`) |
| `rollout.sh` | — | Host-by-host SSH rollout over the committed runner fleet plus `intent1` (Bash 3.2 / macOS compatible) |
| `test_monitoring.py` | — | Contract, series-budget, `check-env.sh`, installer, and rollout tests (runs in monorepo CI `shell-tests`) |

## Free-tier series budget

Grafana Cloud Free allows **10,000 active series** (14-day retention, 3 users).
Default `node_exporter` on Docker CI hosts can exceed this limit because
ephemeral runner containers create new `veth*` interfaces and overlay mounts on
every job.

`config.alloy` keeps active series bounded and predictable:

- **Collectors (`set_collectors`):** `cpu`, `diskstats`, `filefd`, `filesystem`,
  `loadavg`, `meminfo`, `netdev`, `stat`, `time`, `uname`.
- **Container and pseudo-device exclusions:** drops Docker `overlay`/virtual
  filesystems and `/var/lib/docker`, `/run`, `/sys`, `/proc`, `/dev`, `/snap`
  mounts; drops `lo`, `veth*`, `docker*`, `br-*`, and `gh-runners*` interfaces;
  drops `loop*`, `ram*`, `dm-*`, and disk partitions so only whole block
  devices are scraped.
- **Explicit metric allowlist:** forwards only the core metrics used by
  Grafana Cloud's pre-built **Linux Server** (`integrations/node_exporter`)
  dashboards and host alerts (`node_cpu_seconds_total`, load, 8 memory metrics,
  6 filesystem metrics, 5 disk I/O metrics, 6 network metrics, file handles,
  boot time, and `uname`).
- **60 s scrape interval:** keeps data points per minute (DPM) low while
  providing 1-minute host visibility.

| Host group | Threads | Est. active series |
|---|---:|---:|
| `intent1` + `intent-ci1`–`intent-ci5` (6 hosts) | 32 each | ~331 each (~1,986) |
| `intent-cache` (1 host) | 24 | ~255 |
| **Total (7 hosts)** | **216** | **~2,240 (22% of 10,000 cap)** |

## One-time Grafana Cloud setup

1. Create a **Grafana Cloud Free** stack at <https://grafana.com/products/cloud/>.
2. Open **My Account → your stack → Prometheus → Details** and note:
   - **Remote Write Endpoint** (`GRAFANA_CLOUD_PROM_URL`, e.g.
     `https://prometheus-prod-XX-prod-us-west-0.grafana.net/api/prom/push`)
   - **Username / Instance ID** (`GRAFANA_CLOUD_PROM_USER`, numeric)
3. Under **Access Policies** (or **Generate now** on the Prometheus details
   page), create a token with the **`metrics:write`** scope
   (`GRAFANA_CLOUD_API_KEY`).
4. Save the three values into a temporary local file with mode `0600` (never
   commit it):

   ```bash
   (
     umask 077
     cat > /tmp/grafana-cloud.env <<'EOF'
   GRAFANA_CLOUD_PROM_URL=https://prometheus-prod-XX-prod-us-west-0.grafana.net/api/prom/push
   GRAFANA_CLOUD_PROM_USER=123456
   GRAFANA_CLOUD_API_KEY=glc_...
   EOF
   )
   ```

## Install and roll out

From a checkout of this repository on your machine, with root SSH over
Tailscale:

```bash
make monitoring-rollout CREDENTIALS_FILE=/tmp/grafana-cloud.env
```

`rollout.sh` validates the local credentials file first, copies
`infra/monitoring` to `/root/infra/monitoring` on each host, streams the
credentials over SSH stdin into `/etc/alloy/grafana-cloud.env` (`root:alloy`,
mode `0640`), installs Alloy, runs `alloy validate`, and starts `alloy.service`.
Delete `/tmp/grafana-cloud.env` once the rollout finishes.

Target specific hosts with `HOSTS`:

```bash
make monitoring-rollout HOSTS="intent-ci5 intent1" CREDENTIALS_FILE=/tmp/grafana-cloud.env
```

Without `CREDENTIALS_FILE`, the rollout updates `config.alloy` and restarts
`alloy.service` using each host's existing `/etc/alloy/grafana-cloud.env`.

## Verify in Grafana Cloud

1. In Grafana Cloud **Explore** (selecting your `grafanacloud-*-prom`
   datasource), confirm all 7 hosts are reporting:

   ```promql
   up{job="integrations/node_exporter"}
   ```

2. Confirm active series stay well below the 10,000 free-tier cap:

   ```promql
   count({job="integrations/node_exporter"})
   ```

3. Install the **Linux Server** integration from Grafana Cloud **Connections →
   Add new connection → Linux Server** (or import dashboard ID `1860`,
   *Node Exporter Full*) to get pre-built CPU, memory, disk, I/O, and network
   dashboards.

## Cut over from Datadog

Once all 7 hosts appear green in Grafana Cloud, remove Datadog across the
fleet. `install.sh --remove-datadog` refuses to touch Datadog unless
`alloy.service` is active on that host, then disables all `datadog-agent*`
units, removes `/opt/datadog` lines from `/etc/ld.so.preload`, and purges
`datadog-*` apt packages:

```bash
make monitoring-rollout REMOVE_DATADOG=1
```

Then confirm in Datadog (**Infrastructure → Host List**) that 0 hosts remain
reporting before downgrading or cancelling your Datadog plan.

## Rotate credentials

Write a new token into a temporary `0600` file, re-run the rollout, then delete
the local file and revoke the old token in Grafana Cloud:

```bash
make monitoring-rollout CREDENTIALS_FILE=/tmp/grafana-cloud.env
rm -f /tmp/grafana-cloud.env
```

## Run tests locally

```bash
python3 -S -B infra/monitoring/test_monitoring.py -v
shellcheck -o check-set-e-suppressed infra/monitoring/*.sh
```

Set `ALLOY_BIN=/path/to/alloy` to also run `alloy validate` in the test suite.
