{{/*
  portal.userLocaleStage: the step that reads the caller's own per-person ConfigMap, in a RESTAction's `api`.
  BYTE FOR BYTE the dashboard's `dashboard.layoutStage` (dashboard-page, templates/_layout.tpl): the same name
  and error key, the same gate, the same path, the same verb. scripts/test-user-locale.py compares the two
  rendered steps and fails on any difference, which is what makes "the switcher is disabled" and "Customize
  is disabled" one answer.

  THE GATE. Without a username (snowplow's prewarm resolves with no identity) the path would be the
  half-built `.../configmaps/dashboard-`, so the step must not RUN: a `dependsOn.iterator` that yields no
  element runs no request (scripts/lint-ra-paths.py). `sha256` is a snowplow jq builtin (snowplow#1664).
*/}}
{{- define "portal.userLocaleStage" -}}
- name: layoutCm
  dependsOn:
    name: ""
    iterator: '[ select((.username // "") != "") | { username: .username } ]'
  path: '${ "/api/v1/namespaces/{{ .Values.layout.namespace }}/configmaps/dashboard-\(.username | sha256 | .[0:16])" }'
  verb: GET
  continueOnError: true
  errorKey: layoutError
{{- end -}}
