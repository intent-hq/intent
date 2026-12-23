# Server stack on AWS EKS (Terraform)

One environment of the Intent server side: `intentd-router`, `intentd-server`,
`intentd-accounts`, `intentd-repos` and a 3-node core NATS cluster on EKS, with PlanetScale
(Neki for tenant data, unsharded Postgres for accounts) over AWS PrivateLink.
`staging.tfvars` describes the staging stack in `us-east-2`.

This directory creates the AWS side only. Workloads (router, servers, NATS,
migrations, accounts, and the `TargetGroupBinding`s that put pods behind the
load balancers) come from the server Helm chart.

```mermaid
flowchart LR
  C[Desktops] -->|TLS 443, passthrough| NLB[NLB TCP 443]
  NLB -->|target type ip, port 5191| R[intentd-router pods]
  R -->|mTLS| S[intentd-server pods]
  S --> N[(NATS x3)]
  S -->|5432 Neki router| PL[PrivateLink endpoint]
  PL --> PS[(PlanetScale)]
  B[Browsers and desktops] -->|HTTPS| ALB[ALB + WAF, ACM cert]
  ALB -->|HTTP 8080| A[intentd-accounts pods]
  A -->|5432 Neki / 6432 accounts PgBouncer| PL
```

## What it creates

| Piece | File | Notes |
|---|---|---|
| VPC, 3 zones, NAT, flow logs | `network.tf` | Private /19s for nodes and pod IPs, public /24s for load balancers |
| PlanetScale PrivateLink endpoints | `network.tf` | Ports 5432 and 6432 from the nodes. Empty until `planetscale_endpoint_services` is set |
| EKS cluster and managed node group | `eks.tf` | AL2023, IMDSv2 with hop limit 1 (pods use IRSA only), `vpc-cni` network policy agent enabled |
| Router NLB | `ingress.tf` | TCP:443 → router pods on 5191, target type ip. No TLS ends before the router |
| Accounts ALB | `ingress.tf` | HTTPS with an ACM cert, idle timeout 60 s (see [Timeouts](#timeouts)) |
| WAF on the ALB | `waf.tf` | Per-IP rate limits (tighter on `/v1/auth/<provider>/start` and `/callback`), AWS IP reputation and known-bad-inputs rules, blocked requests logged |
| Route53 zones and records | `dns.tf` | `*.<cloud_domain>` → NLB, `<accounts_domain>` → ALB, ACM validation. Delegated from Cloudflare |
| Secrets Manager containers | `secrets.tf` | `intent/<environment>/<name>`, KMS-encrypted. No values in Terraform |
| AWS Load Balancer Controller | `addons.tf` | Helm. Own IAM policy: describe calls plus register/deregister on the two target groups only; no security group changes |
| External Secrets | `addons.tf` | Helm. May read only this stack's secrets |
| cert-manager | `addons.tf` | Helm, with CRDs. Its IRSA role may write only the `_acme-challenge.<cloud_domain>` TXT record (Route53 DNS-01 for the router's wildcard certificate). The chart's CA Issuer signs the internal mTLS certificates |
| Reloader | `addons.tf` | Helm. Rolls a Deployment when a Secret named in its `secret.reloader.stakater.com/reload` annotation changes (intentd reads internal certificates and keyrings only at start) |
| Shared tenant objects S3, KMS, S3 gateway endpoint, repos & server IRSA | `repos.tf` | Bucket `intent-<env>-objects` (`tenants/<tenant>/<kind>/...`, private, `BucketOwnerEnforced`, versioned, 7-day noncurrent retention, TLS-only + VPC-endpoint-only policy), KMS key with rotation + Bucket Keys, S3 gateway VPC endpoint, two-role IRSA → `repos-tenant` scoped to `repos/*`, and two-role IRSA → `server-tenant` scoped to `{attachments,note-assets,apps,script-output}/*` |

GHCR: the nodes pull over NAT. If the images are private, put a
`dockerconfigjson` in the `ghcr-pull` secret and reference it from the chart.

## Timeouts

| Where | Value | Why |
|---|---|---|
| Accounts ALB idle timeout (`accounts_alb_idle_timeout`) | 60 s (AWS default) | Counts silence including the wait for a response. An OAuth callback makes provider calls of up to 10 s each, capped at 25 s in total (intentd `ff3e454f` on), so a short value returns 504s. The ALB buffers request headers, and WAF rate-limits, so slow-header clients do not reach the pods. |
| `intentd-accounts` keep-alive idle (`accounts_server_keepalive_idle_seconds`) | 75 s (server default) | AWS guidance: the target keeps idle connections open longer than the ALB, or the ALB can reuse a connection the server just closed (502). `plan` refuses an ALB idle timeout that is not lower. The value must match the deployed server: `INTENTD_ACCOUNTS_KEEP_ALIVE_IDLE_SECS`, default 75 s. **Minimum server: intentd `ff3e454f` (#4602), the first commit whose `ghcr.io/intent-hq/intentd-accounts:<sha>` image has this; deploy that commit's images or later** (check `intentd-server:complete-<sha>` exists). Older images close idle connections after 10 s: set this variable to 10 for them, and either set `accounts_alb_idle_timeout = 9` (sign-in callbacks slower than 9 s then get a 504) or upgrade. |
| Router NLB TCP idle timeout | 350 s (NLB default) | Clients and the router heartbeat every 30 s, so tenant connections never go idle that long. |
| Router target deregistration delay | 90 s | Router pods drain on SIGTERM; after this the NLB resets what is left. |
| Accounts target deregistration delay | 25 s | `intentd-accounts` lets in-flight requests finish for up to 20 s on shutdown. |

## Checks

`./check.sh` runs `terraform fmt -check`, `terraform validate`, `terraform test`
(plans staging and a two-zone production shape against mocked providers, in
`tests/`), tflint (AWS ruleset) and `trivy config` with pinned, checksum-verified tools. It needs no
AWS credentials. CI runs it in the `terraform-check` job on every PR that
touches this directory, and always in the merge queue. Accepted trivy findings
are in `.trivyignore.yaml`, each with a reason.

CI never runs `plan` or `apply`: there are no AWS credentials in CI. A person
with AWS access runs the steps below.

## Runbook

Prerequisites: Terraform 1.10 or newer (`check.sh` pins the CI version), the
AWS CLI v2, `kubectl`, and an AWS profile with admin rights in the target
account. Run every command from this directory. Set the profile once:

```bash
export AWS_PROFILE=<profile> AWS_REGION=us-east-2
```

### 1. State bucket (once per account)

The S3 backend keeps state and its lock file (`use_lockfile`) in one bucket.

```bash
aws s3api create-bucket --bucket intent-terraform-state-staging \
  --create-bucket-configuration LocationConstraint=us-east-2
aws s3api put-bucket-versioning --bucket intent-terraform-state-staging \
  --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket intent-terraform-state-staging \
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
terraform init -backend-config=staging.s3.tfbackend
```

### 2. DNS zones and Cloudflare delegation (once per zone)

`intentapp.dev` is hosted on Cloudflare. The stack creates Route53 zones for
the names it serves (`cloud_zone_name`, `accounts_zone_name`), and each is
delegated once with `NS` records in Cloudflare:

| Stack | Route53 zones | Records in them |
|---|---|---|
| Staging | `staging.intentapp.dev` (both names share it) | `*.cloud.staging.intentapp.dev`, `accounts.staging.intentapp.dev` |
| Production (later) | `cloud.intentapp.dev`, `accounts.intentapp.dev` | `*.cloud.intentapp.dev`, `accounts.intentapp.dev` |

The ACM certificate for the accounts ALB is validated through DNS, so the zones
must answer before the full apply. Create them alone first:

```bash
terraform apply -var-file=staging.tfvars -target='aws_route53_zone.this'
terraform output name_servers
```

Then, in the Cloudflare dashboard for `intentapp.dev` (DNS → Records), for each
zone in that output:

1. Add four records of type `NS`, name = the zone name without
   `.intentapp.dev` (for staging: `staging`), content = one Route53 name
   server each (`ns-123.awsdns-45.com` and so on). `NS` records are DNS only;
   there is no proxy setting.
2. Make sure no other record exists at or under that name in Cloudflare (for
   example an old `A` or `CNAME` for `staging`). Cloudflare answers those itself
   instead of following the delegation.

Check the delegation from a public resolver before continuing:

```bash
dig +short NS staging.intentapp.dev @1.1.1.1   # the four awsdns name servers
```

If a zone already exists in Route53 in this account, set
`create_dns_zones = false` and skip this step.

### 3. PlanetScale PrivateLink

In the PlanetScale dashboard, open the private connection settings for the
Neki database and for the account database in `us-east-2` (confirm Neki is
offered there). Allow this AWS account ID, then copy the endpoint service name
into `staging.tfvars`:

```hcl
planetscale_endpoint_services = {
  planetscale = { service_name = "com.amazonaws.vpce.us-east-2.vpce-svc-..." }
}
```

Add a second entry only if the two databases show different service names. If
AWS refuses the endpoint because the service is not offered in one of the
zones, compare `aws ec2 describe-vpc-endpoint-services --service-names <name>`
with the stack's zones.

### 4. Plan and apply

Replace the placeholder in `cluster_admin_principal_arns` (`staging.tfvars`)
with the admin role ARNs, including the one you apply with. Plan refuses to run
while the placeholder is there.

```bash
terraform plan -var-file=staging.tfvars -out=tfplan
terraform apply tfplan
```

The first apply takes about 20 minutes (EKS cluster, node group, then the Helm
releases). Then point `kubectl` at the cluster:

```bash
aws eks update-kubeconfig --name "$(terraform output -raw cluster_name)"
kubectl -n kube-system get deploy aws-load-balancer-controller
kubectl -n external-secrets get deploy
```

Cluster access is only through `cluster_admin_principal_arns` (EKS access
entries plus the cluster KMS key admins); there is no implicit creator entry,
so the result does not depend on who ran apply last. The list must include the
role that runs plan and apply, because the Helm releases reach the cluster with
that identity. To add an operator, add their role ARN and apply again. Narrow
`cluster_endpoint_public_access_cidrs` to operator networks once they are known.

### 5. Put secret values

Terraform creates empty secrets. Put each value from a secure shell, never
through Terraform or a tfvars file, and delete the local files afterwards:

```bash
aws secretsmanager put-secret-value --secret-id intent/staging/<name> \
  --secret-string file://<path>
terraform output secret_arns
```

External Secrets copies them into the cluster (the chart's
`templates/secrets/`). JSON secrets are read by property; property names
have no dots.

| Secret | Holds | Format |
|---|---|---|
| `internal-ca` | CA that signs the internal mTLS certificates (cert-manager CA Issuer) | JSON `{"cert": "<PEM>", "key": "<PEM>"}` |
| `server-keyring` | Keyring for tenant secrets (server and router) | JSON `{"keys": "<id>=<base64 32 bytes>\n...", "active": "<id>"}` |
| `accounts-signing-keys` | Keyring sealing the account token signing keys | Same as `server-keyring` |
| `nats-creds` | NATS user credentials per role, and the server's auth config | JSON `{"server": "<.creds>", "router": "<.creds>", "accounts": "<.creds>", "auth": "<nats-server config>"}` |
| `neki-pooler-url`, `neki-direct-url` | Neki connection URLs: both use port 5432 (Neki routers pool connections natively; there is no port 6432 on Neki). Use the least-privilege app role in `neki-pooler-url` and the owner/migrate role in `neki-direct-url` | Plain URL |
| `neki-provisioner-url` | Neki URL (port 5432) as the provisioner role (`PROVISIONER_GRANTS`) for `intentd-accounts` | Plain URL |
| `accounts-db-pooler-url`, `accounts-db-direct-url` | Unsharded PlanetScale Postgres URLs for the account database: port 6432 (PgBouncer transaction pooler, app traffic) and 5432 (direct, migrations) | Plain URL |
| `accounts-oauth` | OAuth apps of the sign-in providers listed in the chart's `secrets.oauthProviders` | JSON `{"github_client_id": ..., "github_client_secret": ..., "google_client_id": ..., "google_client_secret": ...}` |
| `ghcr-pull` | Optional, for private GHCR images (`secrets.ghcrPull.enabled`) | `dockerconfigjson` |

Every listed secret needs a value before the chart is installed: an
ExternalSecret whose source is empty stays not ready, and so do the pods that
mount it. `ghcr-pull` is read only when enabled.

Create the values on a machine you trust, in a temporary folder (`umask 077`).
The commands use `openssl`, `jq` and [`nsc`](https://github.com/nats-io/nsc).

**Internal CA** (ECDSA P-256, ten years). Leaves are short-lived and renewed by
cert-manager; the CA is replaced only by the procedure in the chart README.

```bash
openssl ecparam -name prime256v1 -genkey -noout | openssl pkcs8 -topk8 -nocrypt -out ca.key
openssl req -x509 -new -key ca.key -sha256 -days 3650 \
  -subj "/CN=Intent internal CA (staging)" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out ca.crt
jq -n --rawfile cert ca.crt --rawfile key ca.key '{cert: $cert, key: $key}' > internal-ca.json
```

**Keyrings** (`server-keyring`, `accounts-signing-keys`). Key ids use
`A-Z a-z 0-9 . _ -`. Rotation adds a line first, then moves `active` (chart
README).

```bash
printf 'k1=%s\n' "$(openssl rand -base64 32)" > keys
jq -n --rawfile keys keys --arg active k1 '{keys: $keys, active: $active}' > server-keyring.json
```

**NATS** (decentralized auth: an operator, one account, a user per role; the
permissions live in the user JWTs). The server loads the operator and account
JWTs from `auth` (memory resolver).

```bash
# Keep nsc's stores and keys in this folder, not in your home directory.
nsc() { command nsc -H "$PWD/nsc" --keystore-dir "$PWD/nkeys" "$@"; }
# ed25519: nsc 2.16 defaults to ML-DSA keys, which nats-server 2.15 rejects.
nsc add operator --alg ed25519 --generate-signing-key --sys --name intent-staging
nsc add account --alg ed25519 --name INTENT
nsc add user --alg ed25519 --account INTENT --name server \
  --allow-pub 'intentd.ev.v1.>' \
  --allow-sub 'intentd.ev.v1.>,intent.auth.revocations,intent.tenant.provisioned'
nsc add user --alg ed25519 --account INTENT --name router \
  --deny-pub '>' --allow-sub intent.auth.revocations
nsc add user --alg ed25519 --account INTENT --name accounts \
  --allow-pub 'intent.auth.revocations,intent.tenant.provisioned' --deny-sub '>'
for u in server router accounts; do nsc generate creds --account INTENT --name $u > $u.creds; done
nsc generate config --mem-resolver --config-file auth.conf
nats-server -c auth.conf -t   # optional: the config parses
jq -n --rawfile server server.creds --rawfile router router.creds \
  --rawfile accounts accounts.creds --rawfile auth auth.conf \
  '{server: $server, router: $router, accounts: $accounts, auth: $auth}' > nats-creds.json
```

Keep `nsc` and `nkeys` (the operator and account signing keys) offline: they
are needed to add or revoke a user later, and are not stored in the cluster.
Checked with nsc 2.16.0 and nats-server 2.15.3: TLS from the internal CA, and
each user's publish and subscribe rights as listed.

### 6. Hand-off to the Helm chart

The chart needs these outputs:

```bash
terraform output router_target_group_arn     # TargetGroupBinding, port 5191
terraform output accounts_target_group_arn   # TargetGroupBinding, port 8080
terraform output cloud_zone_id               # certs.public.route53.hostedZoneID
terraform output region                      # global.region (SecretStore, Route53 solver)
terraform output secrets_manager_prefix      # intent/<environment>, from global.environment
terraform output objects_bucket_name         # repos.bucket, server.objects.bucket
terraform output objects_kms_key_arn         # repos.kmsKeyArn, server.objects.kmsKeyArn
terraform output repos_role_arn              # repos.serviceAccount.roleArn
terraform output repos_tenant_role_arn       # repos.tenantRoleArn
terraform output server_role_arn             # server.serviceAccount.roleArn
terraform output server_tenant_role_arn      # server.objects.tenantRoleArn
```

The cert-manager and External Secrets roles are attached to those
controllers' service accounts here; the chart needs no role ARN.

`TargetGroupBinding`s must not set `spec.networking`: the security group rules
are in Terraform, and the controller's role cannot change security groups.

### 7. Destroy

Remove the workloads first so no pods or bindings hold targets, then turn off
deletion protection and destroy:

```bash
helm uninstall <server release> -n <namespace>   # the server Helm chart
terraform apply -var-file=staging.tfvars -var=load_balancer_deletion_protection=false
terraform destroy -var-file=staging.tfvars
```

Notes:

- The Route53 zones are not force-destroyed. If records outside this stack
  remain (for example cert-manager's challenge record), delete them first.
  Remove the `NS` records from Cloudflare afterwards; recreating a zone gets
  new name servers, so the delegation must be redone anyway.
- With `secret_recovery_window_days = 0` (staging), secrets are deleted at once.
  The KMS key waits 30 days before deletion.
- The state bucket is kept. Delete it by hand only when the stack is gone for good.

## Upgrading providers and modules

Change the version in `versions.tf` or the module block, then refresh the lock
file for every platform the operators and CI use:

```bash
terraform init -backend=false -upgrade
terraform providers lock -platform=linux_amd64 -platform=linux_arm64 \
  -platform=darwin_arm64 -platform=darwin_amd64
./check.sh
```

`check.sh` runs `init -lockfile=readonly`, so a version change without an
updated `.terraform.lock.hcl` fails CI.
