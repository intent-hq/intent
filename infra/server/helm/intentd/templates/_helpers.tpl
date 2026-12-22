{{/*
Shared names and fragments. templates/certs and templates/secrets use
intentd.secretName too, so a Secret's name is defined once.
*/}}

{{- define "intentd.fullname" -}}
{{- .Values.fullnameOverride | default "intentd" | trunc 40 | trimSuffix "-" -}}
{{- end -}}

{{/* "<fullname>-<part>" */}}
{{- define "intentd.name" -}}
{{- $root := index . 0 -}}
{{- printf "%s-%s" (include "intentd.fullname" $root) (index . 1) -}}
{{- end -}}

{{/*
A Secret's name: (list . "<suffix>"). The suffixes are the Secret contract
in README.md; workloads only reference them.
*/}}
{{- define "intentd.secretName" -}}
{{- include "intentd.name" . -}}
{{- end -}}

{{- define "intentd.labels" -}}
{{- $root := index . 0 -}}
app.kubernetes.io/name: {{ index . 1 }}
app.kubernetes.io/instance: {{ $root.Release.Name }}
app.kubernetes.io/part-of: intentd
app.kubernetes.io/managed-by: {{ $root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" $root.Chart.Name $root.Chart.Version }}
intent.dev/image-sha: {{ $root.Values.imageSha | quote }}
{{- end -}}

{{- define "intentd.selectorLabels" -}}
{{- $root := index . 0 -}}
app.kubernetes.io/name: {{ index . 1 }}
app.kubernetes.io/instance: {{ $root.Release.Name }}
{{- end -}}

{{/* The image of one binary: (list . "server"|"router"|"accounts"|"repos"). */}}
{{- define "intentd.image" -}}
{{- $root := index . 0 -}}
{{- $sha := $root.Values.imageSha | default "" -}}
{{- if not (regexMatch "^[0-9a-f]{40}$" $sha) -}}
{{- fail (printf "imageSha must be a full 40-character intentd commit, got %q" $sha) -}}
{{- end -}}
{{- printf "%s/%s:%s" $root.Values.images.registry (index $root.Values.images (index . 1)) $sha -}}
{{- end -}}

{{/* Service DNS names match the certificate SANs (README.md, Secret contract). */}}
{{- define "intentd.natsUrl" -}}
{{- .Values.natsClient.url | default (printf "tls://%s.%s.svc:4222" (include "intentd.name" (list . "nats")) .Release.Namespace) -}}
{{- end -}}

{{/* Non-empty when the pods use NATS: the bundled cluster or natsClient.url. */}}
{{- define "intentd.natsOn" -}}
{{- if or .Values.nats.enabled .Values.natsClient.url }}true{{ end -}}
{{- end -}}

{{- define "intentd.accountsInternalUrl" -}}
{{- printf "https://%s.%s.svc:%v" (include "intentd.name" (list . "accounts-internal")) .Release.Namespace .Values.accounts.internalPort -}}
{{- end -}}

{{- define "intentd.serverServiceAccountName" -}}
{{- .Values.server.serviceAccount.name | default (include "intentd.name" (list . "server")) -}}
{{- end -}}

{{- define "intentd.serverObjectsRegion" -}}
{{- if or .Values.server.objects.bucket .Values.server.objects.region -}}
{{- .Values.server.objects.region | default .Values.global.region | default "" -}}
{{- end -}}
{{- end -}}

{{- define "intentd.reposUrl" -}}
{{- printf "https://%s.%s.svc:%v" (include "intentd.name" (list . "repos")) .Release.Namespace .Values.repos.port -}}
{{- end -}}

{{- define "intentd.reposServiceAccountName" -}}
{{- .Values.repos.serviceAccount.name | default (include "intentd.name" (list . "repos")) -}}
{{- end -}}

{{- define "intentd.reposRegion" -}}
{{- .Values.repos.region | default .Values.global.region | default "" -}}
{{- end -}}

{{/*
Stakater Reloader (installed by templates/certs): restart the pods when a
Secret they read only at start changes. (list . "<suffix>" ...)
*/}}
{{- define "intentd.reloadOn" -}}
{{- $root := index . 0 -}}
{{- $names := list -}}
{{- range rest . }}
{{- $names = append $names (include "intentd.secretName" (list $root .)) -}}
{{- end -}}
secret.reloader.stakater.com/reload: {{ join "," $names | quote }}
{{- end -}}

{{/*
The shared cloud ConfigMap's checksum on each pod template: its env vars are
read at pod creation, so a change must roll every workload (Reloader only
watches the Secrets).
*/}}
{{- define "intentd.cloudConfigChecksum" -}}
checksum/cloud-config: {{ include (print .Template.BasePath "/configmap.yaml") . | sha256sum }}
{{- end -}}

{{- define "intentd.imagePullSecrets" -}}
{{- $names := .Values.images.pullSecrets | default list -}}
{{- if dig "ghcrPull" "enabled" false (.Values.secrets | default dict) -}}
{{- $names = append $names (include "intentd.secretName" (list . "ghcr-pull")) -}}
{{- end -}}
{{- with $names }}
imagePullSecrets:
{{- range . }}
  - name: {{ . }}
{{- end }}
{{- end }}
{{- end -}}

{{/*
An init container that copies a keyring Secret's "keys" file into the
"keyring" memory volume at mode 0400 (see keyFileCopyImage in values.yaml).
*/}}
{{- define "intentd.keyringInit" -}}
- name: copy-keyring
  image: {{ .Values.keyFileCopyImage }}
  imagePullPolicy: IfNotPresent
  command: ["/bin/sh", "-c", "cp /secret/keys /keyring/keys && chmod 0400 /keyring/keys"]
  securityContext:
    {{- toYaml .Values.containerSecurityContext | nindent 4 }}
  resources:
    requests: {cpu: 10m, memory: 8Mi}
    limits: {memory: 32Mi}
  volumeMounts:
    - name: keyring-secret
      mountPath: /secret
      readOnly: true
    - name: keyring
      mountPath: /keyring
{{- end -}}

{{/* Volumes for intentd.keyringInit: (list . "server-keyring"|"accounts-keyring"). */}}
{{- define "intentd.keyringVolumes" -}}
{{- $root := index . 0 -}}
- name: keyring-secret
  secret:
    secretName: {{ include "intentd.secretName" (list $root (index . 1)) }}
    items:
      - key: keys
        path: keys
- name: keyring
  emptyDir:
    medium: Memory
    sizeLimit: 1Mi
{{- end -}}

{{/*
Trust the internal CA (NATS server certificate) next to the system roots:
async-nats loads rustls-native-certs, which reads SSL_CERT_FILE and
SSL_CERT_DIR. reqwest in intentd uses webpki roots and is unaffected.
*/}}
{{- define "intentd.caTrustEnv" -}}
- name: SSL_CERT_FILE
  value: /etc/ssl/certs/ca-certificates.crt
- name: SSL_CERT_DIR
  value: /etc/intentd/internal-ca
{{- end -}}

{{/* The internal CA alone, from a kubernetes.io/tls Secret's ca.crt. */}}
{{- define "intentd.caTrustVolume" -}}
{{- $root := index . 0 -}}
- name: internal-ca
  secret:
    secretName: {{ include "intentd.secretName" (list $root (index . 1)) }}
    items:
      - key: ca.crt
        path: ca.crt
{{- end -}}

{{- define "intentd.checks" -}}
{{- if .Values.nats.enabled -}}
{{- $want := include "intentd.name" (list . "nats") -}}
{{- if ne .Values.nats.fullnameOverride $want -}}
{{- fail (printf "nats.fullnameOverride must be %q (\"<fullname>-nats\")" $want) -}}
{{- end -}}
{{- $tls := include "intentd.secretName" (list . "nats-tls") -}}
{{- if or (ne .Values.nats.config.nats.tls.secretName $tls) (ne .Values.nats.config.cluster.tls.secretName $tls) (ne .Values.nats.tlsCA.secretName $tls) -}}
{{- fail (printf "the nats TLS secretNames must be %q" $tls) -}}
{{- end -}}
{{- end -}}
{{- if and .Values.cloud.domain (not .Values.accounts.enabled) -}}
{{- fail "cloud.domain needs accounts.enabled: the router reads keys and revocations from intentd-accounts" -}}
{{- end -}}
{{- if and .Values.cloud.issuer .Values.cloud.accountsPublicUrl -}}
{{- $u := urlParse .Values.cloud.accountsPublicUrl -}}
{{- $origin := printf "%s://%s" $u.scheme $u.host -}}
{{- if ne (trimSuffix "/" .Values.cloud.issuer) $origin -}}
{{- fail (printf "cloud.issuer (%s) must be the origin of cloud.accountsPublicUrl (%s); intentd-accounts refuses to start otherwise" .Values.cloud.issuer $origin) -}}
{{- end -}}
{{- end -}}
{{- if lt (int .Values.server.terminationGracePeriodSeconds) 90 -}}
{{- fail "server.terminationGracePeriodSeconds must be at least 90 (the hand-off on SIGTERM)" -}}
{{- end -}}
{{- if and .Values.server.serviceAccount.roleArn (not (regexMatch "^arn:aws[a-z-]*:iam::[0-9]{12}:role/" .Values.server.serviceAccount.roleArn)) -}}
{{- fail (printf "server.serviceAccount.roleArn must be an IAM role ARN, got %q" .Values.server.serviceAccount.roleArn) -}}
{{- end -}}
{{- if and .Values.server.objects.tenantRoleArn (not (regexMatch "^arn:aws[a-z-]*:iam::[0-9]{12}:role/" .Values.server.objects.tenantRoleArn)) -}}
{{- fail (printf "server.objects.tenantRoleArn must be an IAM role ARN, got %q" .Values.server.objects.tenantRoleArn) -}}
{{- end -}}
{{- if and .Values.server.objects.kmsKeyArn (not (regexMatch "^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:(key|alias)/" .Values.server.objects.kmsKeyArn)) -}}
{{- fail (printf "server.objects.kmsKeyArn must be a KMS key or alias ARN, got %q" .Values.server.objects.kmsKeyArn) -}}
{{- end -}}
{{- if le (int .Values.accounts.terminationGracePeriodSeconds) (add (int .Values.accounts.preStopSleepSeconds) 20) -}}
{{- fail "accounts.terminationGracePeriodSeconds must exceed accounts.preStopSleepSeconds plus the 20 s in-flight grace" -}}
{{- end -}}
{{- if lt (int .Values.router.terminationGracePeriodSeconds) 60 -}}
{{- fail "router.terminationGracePeriodSeconds must be at least 60" -}}
{{- end -}}
{{- if le (int .Values.router.terminationGracePeriodSeconds) (add (int .Values.router.preStopSleepSeconds) 60) -}}
{{- fail "router.terminationGracePeriodSeconds must exceed router.preStopSleepSeconds plus 60 s of drain" -}}
{{- end -}}
{{- if and (eq .Values.router.mode "spread") (not .Values.server.forwarding) -}}
{{- fail "router.mode spread needs server.forwarding: replicas must forward to the holder" -}}
{{- end -}}
{{- if .Values.repos.enabled -}}
{{- if lt (int .Values.repos.terminationGracePeriodSeconds) 30 -}}
{{- fail "repos.terminationGracePeriodSeconds must be at least 30" -}}
{{- end -}}
{{- if and .Values.repos.serviceAccount.roleArn (not (regexMatch "^arn:aws[a-z-]*:iam::[0-9]{12}:role/" .Values.repos.serviceAccount.roleArn)) -}}
{{- fail (printf "repos.serviceAccount.roleArn must be an IAM role ARN, got %q" .Values.repos.serviceAccount.roleArn) -}}
{{- end -}}
{{- if and .Values.repos.tenantRoleArn (not (regexMatch "^arn:aws[a-z-]*:iam::[0-9]{12}:role/" .Values.repos.tenantRoleArn)) -}}
{{- fail (printf "repos.tenantRoleArn must be an IAM role ARN, got %q" .Values.repos.tenantRoleArn) -}}
{{- end -}}
{{- if and .Values.repos.kmsKeyArn (not (regexMatch "^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]{12}:(key|alias)/" .Values.repos.kmsKeyArn)) -}}
{{- fail (printf "repos.kmsKeyArn must be a KMS key or alias ARN, got %q" .Values.repos.kmsKeyArn) -}}
{{- end -}}
{{- end -}}
{{- end -}}
