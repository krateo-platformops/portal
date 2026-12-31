{{- define "clusters.serviceDeskNamespace" -}}
{{- $n := .Values.serviceDeskNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "serviceDeskNamespace %q: must be a namespace name (the service-desk page chart's `namespace`)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}
