# Server stack on AWS EKS (Terraform)

One environment of the Intent server side: `intentd-router`, `intentd-server`,
`intentd-accounts` and a 3-node core NATS cluster on EKS, with PlanetScale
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
  S -->|5432 direct, 6432 pooler| PL[PrivateLink endpoint]
  PL --> PS[(PlanetScale)]
  B[Browsers and desktops] -->|HTTPS| ALB[ALB + WAF, ACM cert]
  ALB -->|HTTP 8080| A[intentd-accounts pods]
  A --> PL
```

## What it creates

| Piece | File | Notes |
|---|---|---|
| VPC, 3 zones, NAT, flow logs | `network.tf` | Private /19s for nodes and pod IPs, public /24s for load balancers |
| PlanetScale PrivateLink endpoints | `network.tf` | Ports 5432 and 6432 from the nodes. Empty until `planetscale_endpoint_services` is set |
| EKS cluster and managed node group | `eks.tf` | AL2023, IMDSv2 with hop limit 1: pods use IRSA only |
| Router NLB | `ingress.tf` | TCP:443 → router pods on 5191, target type ip. No TLS ends before the router |
| Accounts ALB | `ingress.tf` | HTTPS with an ACM cert, idle timeout 9 s (below the server's 10 s read timeouts) |
| WAF on the ALB | `waf.tf` | Per-IP rate limits (tighter on `/v1/auth/<provider>/start` and `/callback`), AWS IP reputation and known-bad-inputs rules, blocked requests logged |
| Route53 zone and records | `dns.tf` | `*.<cloud_domain>` → NLB, `<accounts_domain>` → ALB, ACM validation |
| Secrets Manager containers | `secrets.tf` | `intent/<environment>/<name>`, KMS-encrypted. No values in Terraform |
| AWS Load Balancer Controller | `addons.tf` | Helm. TargetGroupBinding-only IAM, limited to the two target groups |
| External Secrets | `addons.tf` | Helm. May read only this stack's secrets |
| cert-manager IRSA role | `addons.tf` | Route53 DNS-01, only the `_acme-challenge.<cloud_domain>` TXT record |

GHCR: the nodes pull over NAT. If the images are private, put a
`dockerconfigjson` in the `ghcr-pull` secret and reference it from the chart.

## Checks

`./check.sh` runs `terraform fmt -check`, `terraform validate`, tflint (AWS
ruleset) and `trivy config` with pinned, checksum-verified tools. It needs no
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

### 2. DNS zone and delegation

The ACM certificate for the accounts ALB is validated through DNS, so the zone
must answer before the full apply. Create the zone alone first:

```bash
terraform apply -var-file=staging.tfvars -target='aws_route53_zone.this'
terraform output name_servers
```

In the DNS of the parent domain (`intentapp.dev`), add an `NS` record for
`staging.intentapp.dev` with those four name servers. Check that it resolves:

```bash
dig +short NS staging.intentapp.dev
```

If the zone already exists in Route53 in this account, set
`create_dns_zone = false` and skip this step.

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

To give other operators cluster-admin, add their IAM role ARNs to
`cluster_admin_principal_arns` and apply again. Narrow
`cluster_endpoint_public_access_cidrs` to operator networks once they are known.

### 5. Put secret values

Terraform creates empty secrets. Put each value from a secure shell, never
through Terraform or a tfvars file:

```bash
aws secretsmanager put-secret-value --secret-id intent/staging/neki-pooler-url \
  --secret-string file://<path>
terraform output secret_arns
```

| Secret | Holds |
|---|---|
| `neki-pooler-url`, `neki-direct-url` | Neki connection URLs: port 6432 (app traffic) and 5432 (migrations) |
| `accounts-db-pooler-url`, `accounts-db-direct-url` | Same for the account database |
| `internal-ca`, `router-mtls`, `server-mtls` | Internal CA and role leaf certificates for router ↔ server mTLS |
| `server-keyring` | Keyring for tenant secrets |
| `nats-creds` | NATS credentials |
| `accounts-oauth` | GitHub and Google OAuth client secrets |
| `accounts-signing-keys` | Account token signing keys |
| `ghcr-pull` | Optional `dockerconfigjson` for private GHCR images |

### 6. Hand-off to the Helm chart

The chart needs these outputs:

```bash
terraform output router_target_group_arn     # TargetGroupBinding, port 5191
terraform output accounts_target_group_arn   # TargetGroupBinding, port 8080
terraform output external_secrets_role_arn   # ClusterSecretStore (aws, region us-east-2)
terraform output cert_manager_role_arn       # cert-manager service account (DNS-01)
terraform output dns_zone_id                 # cert-manager Route53 solver
```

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

- The Route53 zone is not force-destroyed. If records outside this stack
  remain (for example cert-manager's challenge record), delete them first.
  Remove the `NS` delegation from the parent domain afterwards.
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
