{{/*
Internal mTLS certificates and the router's public wildcard certificate.
Secret names, SANs and usages are the Secret contract (../README.md): the
workloads mount these Secrets and intentd checks the role SANs.
*/}}

{{/* Shared spec of an internal leaf: (dict "root" $ "component" "<name>"). */}}
{{- define "intentd.certs.leafSpec" -}}
duration: {{ .root.Values.certs.internal.duration }}
renewBefore: {{ .root.Values.certs.internal.renewBefore }}
privateKey:
  algorithm: ECDSA
  size: 256
  encoding: PKCS8
  rotationPolicy: Always
issuerRef:
  group: cert-manager.io
  kind: Issuer
  name: {{ include "intentd.name" (list .root "internal-ca") }}
secretTemplate:
  labels:
    app.kubernetes.io/part-of: intentd
    app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/* DNS forms of a Service: (dict "root" $ "name" "<service>" "wildcard" bool). */}}
{{- define "intentd.certs.serviceNames" -}}
{{- $ns := .root.Release.Namespace -}}
{{- $p := ternary "*." "" (default false .wildcard) -}}
- "{{ $p }}{{ .name }}"
- "{{ $p }}{{ .name }}.{{ $ns }}"
- "{{ $p }}{{ .name }}.{{ $ns }}.svc"
- "{{ $p }}{{ .name }}.{{ $ns }}.svc.{{ .root.Values.certs.clusterDomain }}"
{{- end }}
