# intentd Helm chart

Kubernetes workloads for the Intent cloud stack on the EKS cluster from
[`../terraform`](../terraform/README.md). One release per namespace.

| Workload | Kind | Reached through | Probes |
|---|---|---|---|
| `intentd-router` | Deployment, PDB | NLB TCP:443 passthrough → TargetGroupBinding → pod `:5191` | `/ready`, `/health` (HTTPS) |
| `intentd-server` | Deployment, PDB, NetworkPolicy | router and peer servers over internal mTLS, pod IP `:5192` | `/ready`, `/health` (HTTPS `:5191`) |
| `intentd-accounts` | Deployment, PDB, NetworkPolicy | ALB → TargetGroupBinding → pod `:8080`; internal mTLS `:8443` via the `intentd-accounts-internal` ClusterIP Service | `/readyz`, `/healthz` |
| `intentd-nats` | StatefulSet (official NATS chart) | `tls://intentd-nats.<ns>.svc:4222` | chart defaults |
| `intentd-migrate-tenant`, `intentd-migrate-accounts` | Jobs, pre-install and pre-upgrade hooks | direct Postgres port 5432 | — |

- **Rollouts** surge one pod first (`maxUnavailable: 0`). With the
  namespace label in "Install order", the router and accounts also wait
  for their load balancer target to turn healthy.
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
- **Accounts.** The public API sits behind the ALB. A preStop sleep keeps
  a stopping pod serving until the ALB deregisters it (intentd-accounts
  refuses new connections at SIGTERM), then 20 s of in-flight grace. The internal listener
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
(`intentd-cloud`) that all three workloads load, so they cannot drift. Each
pod template carries its checksum, so a values-only change to it rolls all
three.

## Secret contract

Workloads reference these Secrets by name; `templates/certs`
(cert-manager) and `templates/secrets` (ExternalSecrets) create them
(contract v1 from the certificates and secrets work). Never mount them
with `subPath`: such mounts miss renewals.
`check.sh` fails when the chart references a Secret or key that is not in
this table, or when a Secret here is unused. Names are
`<fullnameOverride>-<suffix>` (`intentd-` by default), from
`include "intentd.secretName" (list . "<suffix>")`.

<!-- secret-contract:begin -->
| Secret | Type | Keys | Used by | Mounted at / env |
|---|---|---|---|---|
| `intentd-router-mtls` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:router`, client auth | `tls.crt`, `tls.key`, `ca.crt` | router | `/etc/intentd/mtls` (`INTENTD_ROUTER_INTERNAL_CERT`/`_KEY`/`_CA`); `ca.crt` also `/etc/intentd/internal-ca` |
| `intentd-server-mtls` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:server` and DNS `intentd-server.internal`, server and client auth | `tls.crt`, `tls.key`, `ca.crt` | servers (listener, peer forwarding, account API client) | `/etc/intentd/mtls` (`INTENTD_SERVER_INTERNAL_CERT`/`_KEY`/`_CA`); `ca.crt` also `/etc/intentd/internal-ca` |
| `intentd-accounts-internal-tls` | kubernetes.io/tls, internal CA, DNS `intentd-accounts-internal`, `.<ns>.svc`, `.<ns>.svc.cluster.local`, server auth | `tls.crt`, `tls.key`, `ca.crt` | accounts internal listener | `/etc/intentd/mtls` (`INTENTD_ACCOUNTS_INTERNAL_CERT`/`_KEY`/`_CA`); `ca.crt` also `/etc/intentd/internal-ca` |
| `intentd-router-cloud-tls` | kubernetes.io/tls, Let's Encrypt DNS-01, `*.<cloud.domain>` | `tls.crt`, `tls.key` | router | `/etc/intentd/cloud-tls` (`INTENTD_ROUTER_CLOUD_CERT`/`_KEY`; reloaded in place) |
| `intentd-nats-tls` | kubernetes.io/tls, internal CA, DNS `intentd-nats`, `intentd-nats.<ns>.svc`, `*.intentd-nats-headless.<ns>.svc` (and `.cluster.local`) | `tls.crt`, `tls.key`, `ca.crt` | NATS client and cluster ports | NATS chart |
| `intentd-nats-auth` | Opaque | `auth.conf` | NATS | `/etc/nats-auth/auth.conf`: operator JWT, `resolver: MEMORY`, preloaded account JWT |
| `intentd-nats-creds-server` | Opaque | `nats.creds` | servers | `/etc/intentd/nats/nats.creds` (`INTENTD_NATS_CREDS`) |
| `intentd-nats-creds-router` | Opaque | `nats.creds` | router | `/etc/intentd/nats/nats.creds` (`INTENTD_ROUTER_NATS_CREDS`) |
| `intentd-nats-creds-accounts` | Opaque | `nats.creds` | accounts | `/etc/intentd/nats/nats.creds` (`INTENTD_ACCOUNTS_NATS_CREDS`) |
| `intentd-server-keyring` | Opaque | `keys`, `active` | servers, router | `keys` staged to `/run/intentd/keyring/keys` at 0400 (`INTENTD_SECRETS_KEYS_FILE`); `active` → `INTENTD_SECRETS_ACTIVE_KEY` |
| `intentd-accounts-keyring` | Opaque | `keys`, `active` | accounts | `keys` staged to `/run/intentd/accounts-keyring/keys` at 0400 (`INTENTD_ACCOUNTS_KEYS_FILE`); `active` → `INTENTD_ACCOUNTS_ACTIVE_KEY` |
| `intentd-neki-pooler` | Opaque | `url` | servers, router | `INTENTD_POSTGRES_URL` (port 6432) |
| `intentd-neki-direct` | Opaque | `url` | tenant migrate Job | `INTENTD_POSTGRES_URL` (port 5432) |
| `intentd-neki-provisioner` | Opaque | `url` | accounts (`accounts.provisioner`) | `INTENTD_ACCOUNTS_TENANT_DATABASE_URL` |
| `intentd-accounts-db-pooler` | Opaque | `url` | accounts | `INTENTD_ACCOUNTS_DATABASE_URL` (port 6432) |
| `intentd-accounts-db-direct` | Opaque | `url` | accounts migrate Job | `INTENTD_ACCOUNTS_DATABASE_URL` (port 5432) |
| `intentd-accounts-oauth` | Opaque | `INTENTD_ACCOUNTS_GITHUB_CLIENT_ID`, `INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_ID`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_SECRET` | accounts | `envFrom` |
| `intentd-ghcr-pull` | kubernetes.io/dockerconfigjson | `.dockerconfigjson` | every pod (only with `secrets.ghcrPull.enabled`) | `imagePullSecrets` |
<!-- secret-contract:end -->

Notes:

- **Key files.** intentd refuses a key file that group or others can
  read, and Kubernetes mounts Secret files group-readable (with `fsGroup`)
  or root-owned (without). An init container (`keyFileCopyImage`) copies
  `keys` into a memory volume at mode 0400, owned by uid 65532. Both keyrings are read once at
  start: a new key reaches a pod on its next restart.
- **Read once at start.** intentd reads the internal certificates,
  keyrings, NATS credentials and database URLs only at start; only the
  router's cloud wildcard reloads in place. Each Deployment carries a
  `secret.reloader.stakater.com/reload` annotation listing those Secrets,
  so Stakater Reloader rolls the pods when one changes (servers hand their
  tenants off as they go).
- **NATS trust.** intentd requires `tls://` off loopback. async-nats loads
  the system roots through rustls-native-certs, so the pods set
  `SSL_CERT_FILE` (system bundle) and `SSL_CERT_DIR` (`/etc/intentd/internal-ca`,
  holding only `ca.crt` of the pod's mTLS Secret, so no leaf becomes a
  trust anchor).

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
   The migrate Jobs run before the release's other resources, so
   `templates/secrets` makes their SecretStore and the
   `intentd-neki-direct` and `intentd-accounts-db-direct` ExternalSecrets
   (and `intentd-ghcr-pull` with `secrets.ghcrPull.enabled`: the Jobs pull
   with it) hooks with a lower weight; a Job waits until External Secrets
   has synced its Secret.
3. Create the namespace with the AWS Load Balancer Controller's pod
   readiness gate, so a rollout waits until each new router and accounts
   pod is healthy in its NLB or ALB target group before it removes an old
   one (Kubernetes readiness alone does not cover the target group's
   initial health checks):

   ```bash
   kubectl create namespace intentd
   kubectl label namespace intentd elbv2.k8s.aws/pod-readiness-gate-inject=enabled
   ```

4. Install or upgrade:

   ```bash
   cd infra/server/terraform
   helm upgrade --install intentd ../helm/intentd -n intentd \
     -f ../helm/staging.values.yaml --set imageSha=$sha \
     --set router.targetGroupBinding.targetGroupARN=$(terraform output -raw router_target_group_arn) \
     --set accounts.targetGroupBinding.targetGroupARN=$(terraform output -raw accounts_target_group_arn) \
     --wait --timeout 15m
   ```

   Run `../helm/tools.sh` once first: it puts the pinned NATS chart into
   `intentd/charts` (or run `helm dependency build ../helm/intentd`).
5. Place a tenant: the account API provisions cloud tenants. A self-hosted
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
marker at or before the `packages/intentd` pin), and deletes its cluster on exit
(`KEEP_CLUSTER=1` keeps it).
