{{/* The namespace the service-desk chart installs its pages into, where the Raise a request page's root (`page-request-new`) lives. It goes into an access check, so anything but a namespace name fails the render. Same name, default and wording as audit-page's value. */}}
{{- define "incidents.serviceDeskNamespace" -}}
{{- $n := .Values.serviceDeskNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "serviceDeskNamespace %q: must be a namespace name (the service-desk page chart's `namespace`)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}
