{{/* The namespace the service-desk page chart installs into, where the Raise a request page's root (`page-request-new`) lives. It goes into an apiserver path, so anything but a namespace name fails the render. */}}
{{- define "dashboard.serviceDeskNamespace" -}}
{{- $n := .Values.serviceDeskNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "serviceDeskNamespace %q: must be a namespace name (the service-desk page chart's `namespace` value)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end -}}
