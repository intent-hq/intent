# intentd Helm chart

Kubernetes workloads for the Intent cloud stack on the EKS cluster from
[`../terraform`](../terraform/README.md). One release per namespace.

| Workload | Kind | Reached through | Probes |
|---|---|---|---|
| `intentd-router` | Deployment, PDB | NLB TCP:443 passthrough → TargetGroupBinding → pod `:5191` | `/ready`, `/health` (HTTPS) |
| `intentd-server` | Deployment, PDB, NetworkPolicy, ServiceAccount | router and peer servers over internal mTLS, pod IP `:5192` | `/ready`, `/health` (HTTPS `:5191`) |
| `intentd-accounts` | Deployment, PDB, NetworkPolicy | ALB → TargetGroupBinding → pod `:8080`; internal mTLS `:8443` via the `intentd-accounts-internal` ClusterIP Service | `/readyz`, `/healthz` |
| `intentd-repos` (optional, `repos.enabled`) | Deployment, PDB, NetworkPolicy, ServiceAccount | `intentd-server` pods only over internal mTLS `:8444` via the `intentd-repos` ClusterIP Service | `/ready`, `/health` (`:8081`) |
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
  before it. All Neki connections use port `5432` (Neki routers pool
  natively, with separate app/owner/provisioner roles); account-database app
  traffic uses PgBouncer on port `6432` and migrations use direct port `5432`.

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
| `intentd-repos-mtls` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:repos` and DNS `intentd-repos`, `.<ns>.svc`, `.<ns>.svc.cluster.local`, server auth (`repos.enabled`) | `tls.crt`, `tls.key`, `ca.crt` | repos internal listener | `/etc/intentd/mtls` (`INTENTD_REPOS_TLS_CERT`/`_KEY`/`_CA`) |
| `intentd-router-cloud-tls` | kubernetes.io/tls, Let's Encrypt DNS-01, `*.<cloud.domain>` | `tls.crt`, `tls.key` | router | `/etc/intentd/cloud-tls` (`INTENTD_ROUTER_CLOUD_CERT`/`_KEY`; reloaded in place) |
| `intentd-nats-tls` | kubernetes.io/tls, internal CA, DNS `intentd-nats`, `intentd-nats.<ns>.svc`, `*.intentd-nats-headless.<ns>.svc` (and `.cluster.local`) | `tls.crt`, `tls.key`, `ca.crt` | NATS client and cluster ports | NATS chart |
| `intentd-nats-auth` | Opaque | `auth.conf` | NATS | `/etc/nats-auth/auth.conf`: operator JWT, `resolver: MEMORY`, preloaded account JWT |
| `intentd-nats-creds-server` | Opaque | `nats.creds` | servers | `/etc/intentd/nats/nats.creds` (`INTENTD_NATS_CREDS`) |
| `intentd-nats-creds-router` | Opaque | `nats.creds` | router | `/etc/intentd/nats/nats.creds` (`INTENTD_ROUTER_NATS_CREDS`) |
| `intentd-nats-creds-accounts` | Opaque | `nats.creds` | accounts | `/etc/intentd/nats/nats.creds` (`INTENTD_ACCOUNTS_NATS_CREDS`) |
| `intentd-server-keyring` | Opaque | `keys`, `active` | servers, router | `keys` staged to `/run/intentd/keyring/keys` at 0400 (`INTENTD_SECRETS_KEYS_FILE`); `active` → `INTENTD_SECRETS_ACTIVE_KEY` |
| `intentd-accounts-keyring` | Opaque | `keys`, `active` | accounts | `keys` staged to `/run/intentd/accounts-keyring/keys` at 0400 (`INTENTD_ACCOUNTS_KEYS_FILE`); `active` → `INTENTD_ACCOUNTS_ACTIVE_KEY` |
| `intentd-neki-pooler` | Opaque | `url` | servers, router, repos | `INTENTD_POSTGRES_URL` (Neki router port 5432, app role) |
| `intentd-neki-direct` | Opaque | `url` | tenant migrate Job | `INTENTD_POSTGRES_URL` (Neki router port 5432, owner/migrate role) |
| `intentd-neki-provisioner` | Opaque | `url` | accounts (`accounts.provisioner`) | `INTENTD_ACCOUNTS_TENANT_DATABASE_URL` (Neki router port 5432, provisioner role) |
| `intentd-accounts-db-pooler` | Opaque | `url` | accounts | `INTENTD_ACCOUNTS_DATABASE_URL` (PgBouncer port 6432) |
| `intentd-accounts-db-direct` | Opaque | `url` | accounts migrate Job | `INTENTD_ACCOUNTS_DATABASE_URL` (direct port 5432) |
| `intentd-accounts-oauth` | Opaque | `INTENTD_ACCOUNTS_GITHUB_CLIENT_ID`, `INTENTD_ACCOUNTS_GITHUB_CLIENT_SECRET`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_ID`, `INTENTD_ACCOUNTS_GOOGLE_CLIENT_SECRET` | accounts | `envFrom` |
| `intentd-internal-ca` | kubernetes.io/tls, the private CA key pair (Secrets Manager `internal-ca`) | `tls.crt`, `tls.key` | cert-manager Issuer `intentd-internal-ca` | not mounted by workloads; signs every internal leaf |
| `intentd-role-test-norole` | kubernetes.io/tls, internal CA, no SAN URI (`certs.roleTest`) | `tls.crt`, `tls.key`, `ca.crt` | `helm test` pod `intentd-role-test` | `/certs/norole`; must be refused at the handshake |
| `intentd-role-test-unknown` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:admin` (`certs.roleTest`) | `tls.crt`, `tls.key`, `ca.crt` | `helm test` pod `intentd-role-test` | `/certs/unknown`; must be refused at the handshake |
| `intentd-role-test-as-router` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:router` (`certs.roleTest`) | `tls.crt`, `tls.key`, `ca.crt` | `helm test` pod `intentd-role-test` | `/certs/router`; test-only router role |
| `intentd-role-test-as-server` | kubernetes.io/tls, internal CA, SAN URI `urn:intent:peer:server` (`certs.roleTest`) | `tls.crt`, `tls.key`, `ca.crt` | `helm test` pod `intentd-role-test` | `/certs/server`; test-only server role |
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

## Certificates and secrets

`intentd/templates/certs` (cert-manager) and `intentd/templates/secrets`
(External Secrets) create every Secret in the [contract](#secret-contract).
cert-manager, External Secrets and Reloader come from Terraform
(`../terraform/addons.tf`); each Secrets Manager secret needs a value first
(`../terraform/README.md`, step 5, with the commands that create them).

| Source | Secrets |
|---|---|
| CA Issuer `intentd-internal-ca` (key pair from Secrets Manager `internal-ca`) | router, server, accounts internal and NATS certificates; each Secret's `ca.crt` is the internal CA |
| Let's Encrypt, DNS-01 in Route53 (cert-manager's IRSA role) | `intentd-router-cloud-tls`, `*.<cloud.domain>` |
| Secrets Manager `<secrets.prefix>/<name>`, SecretStore `intentd-aws` (the External Secrets controller's IRSA role) | keyrings, NATS credentials and auth config, database URLs, OAuth apps, `ghcr-pull` |

Values to set (`staging.values.yaml` sets `global.environment` and `global.region`):

| Value | From |
|---|---|
| `certs.public.route53.hostedZoneID` | `terraform output -raw cloud_zone_id` |
| `certs.public.acme.email` | contact for Let's Encrypt expiry notices |
| `global.environment` | the stack's environment; `secrets.prefix` defaults to `intent/<environment>` (`terraform output -raw secrets_manager_prefix`) |
| `global.region` | `terraform output -raw region`; default for `secrets.region` and `certs.public.route53.region` |
| `secrets.oauthProviders` | the providers in `accounts-oauth` (default both) |

For a first bring-up, set `certs.public.acme.server` to Let's Encrypt staging
(`https://acme-staging-v02.api.letsencrypt.org/directory`) until the DNS-01
challenge works, so failures do not count against the production rate limit.

On a first install the migrate Jobs run before the release's resources. The
SecretStore and the ExternalSecrets the Jobs read (`neki-direct`,
`accounts-db-direct`, `ghcr-pull`) are `pre-install,pre-upgrade` hooks with a
lower weight. A Job whose Secret External Secrets has not synced yet waits in
`CreateContainerConfigError` until it appears. Those Secrets are created with
`creationPolicy: Orphan`, so recreating the hook on an upgrade never deletes
them, and `helm uninstall` leaves them (delete them by hand with the
namespace).

### Rotation

intentd reads internal certificates, keyrings, NATS credentials and database
URLs once at start. Each Deployment lists the Secrets it reads in
`secret.reloader.stakater.com/reload`, so Reloader rolls it when one changes.
The router's wildcard is not listed: the router reloads it in place.

| What | When | What happens | Client impact |
|---|---|---|---|
| Router wildcard | cert-manager renews 30 days before expiry | The kubelet updates the mounted files (within about a minute); the router checks them on a timer and swaps the certificate in place | None: open connections keep their session |
| Internal leaves (router, server, account API, NATS) | 90-day certificates, renewed 30 days early | Reloader rolls the Deployments that list the Secret. NATS reloads its TLS files itself (config reloader sidecar) | Router pods drain one at a time; desktops on a draining router reconnect through the NLB, as on any router deploy. Servers hand their tenants off gracefully. The account API is behind the ALB (25 s deregistration delay): none |
| Keyrings | By hand | Two puts, each rolled by Reloader: add the new key line and wait for the rollout, then set `active` to it. Rows sealed with an old key stay readable while its line is in the file | As internal leaves |
| NATS user | By hand | Generate new creds for the user, put them in `nats-creds` and wait for the rollout, then revoke the old user (`nsc revoke add-user`, regenerate `auth`, put it again) | As internal leaves |
| Internal CA | By hand; the CA lasts ten years | Put the new CA in `internal-ca`, then reissue every leaf (`cmctl renew --namespace <ns> --all`); Reloader rolls everything | Disruptive: until every pod has restarted, pods on the old and the new CA refuse each other. Use a maintenance window |

Renewing 30 days early leaves time to notice a failed issuance (`kubectl get
certificate`, `READY` False) before a certificate expires. A renewal does not
cut an open TLS session; only the restart that loads it does. Reloading the
internal certificates in process, as the router does for its wildcard, would
remove the router drain.

### Checking the roles

`helm test` runs `intentd-role-test` (`intentd/templates/certs/role-test.yaml`,
`intentd/files/role-test.sh`) against the live servers and account API:

```bash
helm test intentd -n intentd --filter name=intentd-role-test --logs
```

The release issues two test certificates from the internal CA: one with no
role SAN, one with an unknown role (`urn:intent:peer:admin`). The test
expects:

| Certificate | Server internal listener | Account API internal listener |
|---|---|---|
| no role, unknown role | handshake refused | handshake refused |
| router | `/ws` admitted, `/internal/forward` 403 | JWKS 200, tenant members 403 |
| server | `/internal/forward` admitted, `/ws` 403 | |

For the test only, a headless Service names the servers' internal port, and
two NetworkPolicies admit the test pod to the server and account API
internal ports (policies add up; the workload policies are unchanged).

## Choosing imageSha

The chart takes one intentd commit, `imageSha` (40 hex characters), for
all four images: `ghcr.io/intent-hq/{intentd-server,intentd-router,intentd-accounts,intentd-repos}:<sha>`.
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
2. A value in every Secrets Manager secret (`../terraform/README.md`,
   step 5). The chart creates the Secrets in the table above from them and
   from cert-manager ([Certificates and secrets](#certificates-and-secrets));
   with `certs.enabled` and `secrets.enabled` off, create them by hand.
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
     --set certs.public.route53.hostedZoneID=$(terraform output -raw cloud_zone_id) \
     --set certs.public.acme.email=<ops contact> \
     --set server.serviceAccount.roleArn=$(terraform output -raw server_role_arn) \
     --set server.objects.bucket=$(terraform output -raw objects_bucket_name) \
     --set server.objects.tenantRoleArn=$(terraform output -raw server_tenant_role_arn) \
     --set server.objects.kmsKeyArn=$(terraform output -raw objects_kms_key_arn) \
     --set repos.serviceAccount.roleArn=$(terraform output -raw repos_role_arn) \
     --set repos.bucket=$(terraform output -raw objects_bucket_name) \
     --set repos.tenantRoleArn=$(terraform output -raw repos_tenant_role_arn) \
     --set repos.kmsKeyArn=$(terraform output -raw objects_kms_key_arn) \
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
infra/server/helm/check.sh        # lint, template, kubeconform, contract, refusals, cert/secret tests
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
