{{/*
  The composition page's "Raise a support request" entry needs two facts about the service desk, and names the same two things the service-desk page chart does.

  compositions.serviceDeskNamespace: the namespace the service-desk page chart installs into, where the Raise a request page's root lives. It goes into an apiserver
  path, so anything but a namespace name fails the render.
  compositions.zendeskRequestAPIVersion: the apiVersion the ZendeskRequest kind is served under (service-desk-page's servicedesk.zendeskRequestAPIVersion; test-composition-gone.py
  asserts the two agree).
*/}}
{{- define "compositions.serviceDeskNamespace" -}}
{{- $n := .Values.serviceDeskNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "serviceDeskNamespace %q: must be a namespace name (the service-desk page chart's `namespace` value)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end -}}
{{- define "compositions.zendeskRequestAPIVersion" -}}zendesk.ogen.krateo.io/v2{{- end -}}
