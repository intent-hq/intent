{{/*
The External Secrets the chart creates (the Secret contract, ../README.md).
Each entry: the Secret's suffix (intentd.secretName), the Secrets Manager
short name (<secrets.prefix>/<remote>), an optional Secret type, and either
one key holding the whole secret string (`whole`) or keys taken from JSON
properties of it (`props`: secretKey -> property). Properties have no dots:
External Secrets reads a dot as a JSON path separator. `migrate: true` marks
what the migrate Jobs need: those are pre-install hooks (external-secrets.yaml).
*/}}
{{- define "intentd.secrets.list" -}}
- name: internal-ca
  remote: internal-ca
  type: kubernetes.io/tls
  props:
    tls.crt: cert
    tls.key: key
- name: server-keyring
  remote: server-keyring
  props:
    keys: keys
    active: active
- name: nats-creds-server
  remote: nats-creds
  props:
    nats.creds: server
- name: nats-creds-router
  remote: nats-creds
  props:
    nats.creds: router
- name: nats-auth
  remote: nats-creds
  props:
    auth.conf: auth
- name: neki-pooler
  remote: neki-pooler-url
  whole: url
- name: neki-direct
  remote: neki-direct-url
  whole: url
  migrate: true
{{- if .Values.accounts.enabled }}
- name: accounts-keyring
  remote: accounts-signing-keys
  props:
    keys: keys
    active: active
- name: nats-creds-accounts
  remote: nats-creds
  props:
    nats.creds: accounts
- name: neki-provisioner
  remote: neki-provisioner-url
  whole: url
- name: accounts-db-pooler
  remote: accounts-db-pooler-url
  whole: url
- name: accounts-db-direct
  remote: accounts-db-direct-url
  whole: url
  migrate: true
- name: accounts-oauth
  remote: accounts-oauth
  props:
    {{- if not .Values.secrets.oauthProviders }}
    {{- fail "secrets.oauthProviders must list at least one sign-in provider (github, google)" }}
    {{- end }}
    {{- range .Values.secrets.oauthProviders }}
    {{- if not (has . (list "github" "google")) }}
    {{- fail (printf "secrets.oauthProviders: unknown provider %q (github, google)" .) }}
    {{- end }}
    INTENTD_ACCOUNTS_{{ upper . }}_CLIENT_ID: {{ . }}_client_id
    INTENTD_ACCOUNTS_{{ upper . }}_CLIENT_SECRET: {{ . }}_client_secret
    {{- end }}
{{- end }}
{{- if .Values.secrets.ghcrPull.enabled }}
- name: ghcr-pull
  remote: ghcr-pull
  type: kubernetes.io/dockerconfigjson
  whole: .dockerconfigjson
  migrate: true
{{- end }}
{{- end }}

{{/*
Hook annotations for what must exist before the migrate Jobs (weight 0) run
on a first install. Recreated on every upgrade (before-hook-creation); their
Secrets are created with creationPolicy Orphan, so recreating the
ExternalSecret never deletes the Secret a running pod reads.
*/}}
{{- /* Secrets Manager prefix: secrets.prefix, else intent/<global.environment>. */}}
{{- define "intentd.secrets.prefix" -}}
{{- $p := .Values.secrets.prefix | default (ternary (printf "intent/%s" .Values.global.environment) "" (ne (.Values.global.environment | default "") "")) -}}
{{- required "secrets.prefix is required: set global.environment (prefix intent/<environment>) or secrets.prefix (terraform output secrets_manager_prefix)" $p | trimSuffix "/" -}}
{{- end }}

{{- /* AWS region: dict value/name; the explicit value, else global.region. */}}
{{- define "intentd.awsRegion" -}}
{{- $r := .value | default .root.Values.global.region -}}
{{- required (printf "%s is required: set global.region (terraform output region) or %s" .name .name) $r -}}
{{- end }}

{{- define "intentd.secrets.hook" -}}
helm.sh/hook: pre-install,pre-upgrade
helm.sh/hook-weight: {{ . | quote }}
helm.sh/hook-delete-policy: before-hook-creation
{{- end }}
