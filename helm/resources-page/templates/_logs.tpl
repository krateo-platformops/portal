{{/* The namespace the observability chart installs its pages into, where the Observability page's root (`page-observability`) lives.
     It goes into a rights question, so anything but a namespace name fails the render. */}}
{{- define "resources.logsNamespace" -}}
{{- $n := .Values.logsNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "logsNamespace %q: must be a namespace name (the observability page chart's `namespace`)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}
