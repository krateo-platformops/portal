{{/* COPIED FROM helm/settings-page/templates/_access-presets.tpl so groups-page can include access.presetRules (a define lives in the chart that declares it). Keep byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  access.presetRules: the jq expression (without its ${ } wrapper) that turns a submitted grant form into the Role's `rules`, over `.json`.

  ONE definition for every form that grants access, so "viewer", "operator" and "editor" mean the same thing wherever a person picks them: the
  access-grant form of settings-page (the source) and the group page's "Give access" form of groups-page (a copy, byte-identical under its
  header: scripts/test-copied-helpers.py). The `custom` preset reads .json.apiGroups, .json.resources and .json.verbs.

  Used as the value of a payloadToOverride entry: value: '${ {{ include "access.presetRules" . }} }'. Free of single quotes, so it sits in a
  single-quoted YAML scalar.
*/}}
{{- define "access.presetRules" -}}
if .json.preset == "viewer" then [{"apiGroups":["composition.krateo.io","core.krateo.io"],"resources":["*"],"verbs":["get","list","watch"]}] elif .json.preset == "operator" then [{"apiGroups":["composition.krateo.io"],"resources":["*"],"verbs":["get","list","watch","create","update","patch"]},{"apiGroups":["core.krateo.io"],"resources":["*"],"verbs":["get","list","watch"]},{"apiGroups":["audit.krateo.io"],"resources":["auditrecords"],"verbs":["get","list"]}] elif .json.preset == "editor" then [{"apiGroups":["composition.krateo.io","core.krateo.io"],"resources":["*"],"verbs":["*"]},{"apiGroups":["audit.krateo.io"],"resources":["auditrecords"],"verbs":["get","list"]}] else [{"apiGroups":(.json.apiGroups // []),"resources":(.json.resources // []),"verbs":(.json.verbs // [])}] end
{{- end }}
