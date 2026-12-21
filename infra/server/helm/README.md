# intentd Helm chart

Kubernetes workloads for the Intent cloud stack on the EKS cluster from
[`../terraform`](../terraform/README.md). One release per namespace.

| Workload | Kind | Reached through | Probes |
|---|---|---|---|
| `intentd-router` | Deployment, PDB | NLB TCP:443 passthrough → TargetGroupBinding → pod `:5191` | `/ready`, `/health` (HTTPS) |
| `intentd-server` | Deployment, PDB, NetworkPolicy | router and peer servers over internal mTLS, pod IP `:5192` | `/ready`, `/health` (HTTPS `:5191`) |
| `intentd-accounts` | Deployment, PDB, NetworkPolicy | ALB → TargetGroupBinding → pod `:8080`; internal mTLS `:8443` via the `intentd-accounts-internal` ClusterIP Service | `/readyz`, `/healthz` |
| `intentd-nats` | StatefulSet (official NATS chart) | `tls://intentd-nats:4222` | chart defaults |
| `intentd-migrate-tenant`, `intentd-migrate-accounts` | Jobs, pre-install and pre-upgrade hooks | direct Postgres port 5432 | — |

- **Router.** `INTENTD_ROUTER_MODE` is unset (holder-sticky) until a soak;
  then set `router.mode=spread` together with `server.forwarding=true`.
  It serves `*.<cloud.domain>` with the wildcard certificate and reloads it
  when cert-manager renews it. A preStop sleep keeps it serving while the
  NLB deregisters it; SIGTERM then drains (grace 90 s).
- **Servers.** `INTENTD_SERVER_PLACEMENT=dynamic` with
  `INTENTD_SERVER_MAX_TENANTS`: each pod claims tenants from
  `tenant_placement`, rebalances on scale-out and hands every tenant off on
  SIGTERM (grace 90 s; the chart refuses less). Instance id is the pod
  name, internal address the pod IP. Rollouts surge one pod first and the
  PDB allows one disruption at a time.
- **Accounts.** The public API sits behind the ALB. The internal listener
  (JWKS, revocation catch-up, tenant members) is ClusterIP only, and a
  NetworkPolicy admits router and server pods alone. Revocations publish on
  NATS; routers and servers also catch up through the internal listener.
- **NATS.** Core NATS, 3 nodes, JetStream off, TLS on client and cluster
  ports, operator-mode auth from the `intentd-nats-auth` Secret.
- **Migrations.** Helm runs both Jobs before it applies new workloads and
  waits for them, so new pods never start on an old schema. Old pods keep
  serving meanwhile: a migration must stay compatible with the release
  before it. App traffic uses the pooler port (6432).

The account issuer and the cloud domain live in one ConfigMap
(`intentd-cloud`) that all three workloads load, so they cannot drift.

## Secret contract

Workloads reference these Secrets by name; `templates/certs`
(cert-manager) and `templates/secrets` (ExternalSecrets) create them.
`check.sh` fails when the chart references a Secret or key that is not in
this table, or when a Secret here is unused. Names are
`<fullnameOverride>-<suffix>` (`intentd-` by default), from
`include "intentd.secretName" (list . "<suffix>")`.

<!-- secret-contract:begin -->
| Secret | Type | Keys | Used by | Mounted at / env |
|---|---|---|---|---|
| `intentd-router-internal-tls` | kubernetes.io/tls, SAN URI `urn:intent:peer:router` | `tls.crt`, `tls.key`, `ca.crt` | router | `/etc/intent/internal`; `ca.crt` also `/etc/intent/internal-ca` (NATS trust) |
| `intentd-server-internal-tls` | kubernetes.io/tls, SAN URI `urn:intent:peer:server` and DNS `intentd-server.internal` | `tls.crt`, `tls.key`, `ca.crt` | servers (listener, peer and accounts client) | `/etc/intent/internal`; `ca.crt` also `/etc/intent/internal-ca` |
| `intentd-accounts-internal-tls` | kubernetes.io/tls, DNS `intentd-accounts-internal`, `intentd-accounts-internal.<ns>.svc` | `tls.crt`, `tls.key`, `ca.crt` | accounts internal listener | `/etc/intent/internal`; `ca.crt` also `/etc/intent/internal-ca` |
| `intentd-router-cloud-tls` | kubernetes.io/tls, Let's Encrypt `*.<cloud.domain>` | `tls.crt`, `tls.key` | router | `/etc/intent/cloud` (reloaded on change) |
| `intentd-nats-tls` | kubernetes.io/tls, DNS `intentd-nats`, `intentd-nats.<ns>.svc`, `*.intentd-nats-headless`, `*.intentd-nats-headless.<ns>.svc` | `tls.crt`, `tls.key`, `ca.crt` | NATS client and cluster ports | NATS chart |
| `intentd-nats-auth` | Opaque | `auth.conf` | NATS | `/etc/nats-auth/auth.conf`: `operator`, `system_account`, `resolver: MEMORY`, `resolver_preload` |
| `intentd-nats-creds` | Opaque | `server.creds`, `router.creds`, `accounts.creds` | servers, router, accounts | `/etc/intent/nats/<role>.creds` |
| `intentd-tenant-keyring` | Opaque | `keys`, `active` | servers, router | `keys` copied to `/run/intent/keyring/keys` (0400); `active` → `INTENTD_SECRETS_ACTIVE_KEY` |
| `intentd-accounts-keyring` | Opaque | `keys`, `active` | accounts | `keys` copied to `/run/intent/keyring/keys` (0400); `active` → `INTENTD_ACCOUNTS_ACTIVE_KEY` |
| `intentd-tenant-db` | Opaque | `pooler-url`, `direct-url` | servers and router (`pooler-url`), tenant migrate Job (`direct-url`) | `INTENTD_POSTGRES_URL` |
| `intentd-accounts-db` | Opaque | `pooler-url`, `direct-url`, `provisioner-url` | accounts (`pooler-url`, `provisioner-url`), accounts migrate Job (`direct-url`) | `INTENTD_ACCOUNTS_DATABASE_URL`, `INTENTD_ACCOUNTS_TENANT_DATABASE_URL` |
| `intentd-accounts-oauth` | Opaque | `INTENTD_ACCOUNTS_GITHUB_CLIENT_ID`, `INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_ID`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_SECRET` | accounts | `envFrom` |
<!-- secret-contract:end -->

Notes:

- **Key files.** intentd refuses a key file that group or others can
  read, and Kubernetes mounts Secret files group-readable (with `fsGroup`)
  or root-owned (without). An init container (`keyFileCopyImage`) copies
  `keys` into a memory volume at mode 0400. Both keyrings are read once at
  start: a new key reaches a pod on its next restart.
- **Internal certificates** (`*-internal-tls`) are read once at start; only
  the router's cloud wildcard reloads. Rotation of the internal ones needs
  a rollout (`kubectl rollout restart`); see the certificates runbook.
- **NATS trust.** intentd requires `tls://` off loopback. async-nats loads
  the system roots through rustls-native-certs, so the pods set
  `SSL_CERT_FILE` (system bundle) and `SSL_CERT_DIR` (the internal CA).

## Choosing imageSha

The chart takes one intentd commit, `imageSha` (40 hex characters), for
all three images: `ghcr.io/intent-hq/{intentd-server,intentd-router,intentd-accounts}:<sha>`.
A commit's set is complete only when the marker tag exists; check it before
every install or upgrade:

```bash
sha=<intentd commit>
docker manifest inspect ghcr.io/intent-hq/intentd-server:complete-$sha >/dev/null \
  && echo "complete" || echo "not published: do not deploy $sha"
```

## Install order

1. Terraform applied ([`../terraform/README.md`](../terraform/README.md)):
   the cluster, the AWS Load Balancer Controller, External Secrets, the
   Secrets Manager values and the NS delegation.
2. cert-manager installed, and the Secrets in the table above present (the
   chart's `templates/certs` and `templates/secrets`, or created by hand).
   The migrate Jobs run before the release's other resources: on a first
   install `intentd-tenant-db` and `intentd-accounts-db` must already
   exist, or be created by hooks with a lower `helm.sh/hook-weight`.
3. Install or upgrade:

   ```bash
   cd infra/server/terraform
   helm upgrade --install intentd ../helm/intentd -n intentd --create-namespace \
     -f ../helm/staging.values.yaml --set imageSha=$sha \
     --set router.targetGroupBinding.targetGroupARN=$(terraform output -raw router_target_group_arn) \
     --set accounts.targetGroupBinding.targetGroupARN=$(terraform output -raw accounts_target_group_arn) \
     --wait --timeout 15m
   ```

   Run `../helm/tools.sh` once first: it puts the pinned NATS chart into
   `intentd/charts` (or run `helm dependency build ../helm/intentd`).
4. Place a tenant: the account API provisions cloud tenants. A self-hosted
   test tenant is one row: `INSERT INTO tenant_placement (tenant, kind)
   VALUES ('<id>', 'static');` on the tenant database.

A failed migrate Job stays (for `kubectl logs job/intentd-migrate-…`) and
the upgrade stops before any workload changes; the next attempt replaces it.

## Checks

```bash
infra/server/helm/check.sh        # lint, template, kubeconform, contract, refusals
infra/server/helm/smoke-kind.sh   # kind cluster: Postgres, NATS, all workloads, one tenant
```

`check.sh` needs no cluster. `smoke-kind.sh` needs Docker (or
`KIND_EXPERIMENTAL_PROVIDER=podman`; rootless podman also needs a
delegated cgroup: `systemd-run --user --scope -p Delegate=yes
--setenv=KIND_EXPERIMENTAL_PROVIDER=podman infra/server/helm/smoke-kind.sh`)
and openssl, pulls the published
images for `IMAGE_SHA` (default: the newest commit with a `complete-`
marker on intentd `main`), and deletes its cluster on exit
(`KEEP_CLUSTER=1` keeps it).
