{{/*
  The parts of /dashboard a person can show or hide, in the order the page draws them. The page is laid out
  as every root page is (flex.dashboard-flex.yaml), so a section has a fixed place, not an order of its own:
  `where` says which column holds it (`top`, above the main row, or `main`, the left column under "Open issues", or `side`, the right third beside "Needs
  you"), `widget` is what is placed. "Open issues" itself is not here: it is the page, and is never hidden.
  `labelKey` is the catalog key of its `label` (the Customize form shows it in the person's language); `id` is what the saved layout names; a saved id this list does not hold is ignored (the retired `needs`,
  and the order and folding the earlier layouts carried), and a section new to this list is shown.
  `always` marks a section that is there whatever the data (the others hide themselves when they have
  nothing to show: no Namespace picked, a composition already owned), so it is one a "hidden" count may name.
*/}}
{{- define "dashboard.sections" -}}
[
  {"id": "guide",    "label": "Get started", "labelKey": "app.dashboard.guide.title",            "where": "top",  "widget": "dashboard-guide",         "kind": "flexes",  "always": false},
  {"id": "stats",    "label": "Stat cards", "labelKey": "app.dashboard.customize-fields.section-stats",             "where": "top",  "widget": "dashboard-strip",         "kind": "listies", "always": true},
  {"id": "health",   "label": "Health of compositions", "labelKey": "app.dashboard.health.title", "where": "side", "widget": "dashboard-side-health",   "kind": "flexes",  "always": true},
  {"id": "capacity", "label": "Capacity in use", "labelKey": "app.dashboard.capacity.title",        "where": "side", "widget": "dashboard-side-capacity", "kind": "flexes",  "always": false},
  {"id": "recent",   "label": "Recent changes", "labelKey": "app.dashboard.recent.title",         "where": "main", "widget": "dashboard-recent",        "kind": "cards",   "always": true},
  {"id": "tenants",  "label": "Tenants", "labelKey": "app.dashboard.tenants.title",                "where": "main", "widget": "dashboard-tenants",       "kind": "flexes",  "always": false}
]
{{- end -}}

{{/*
  dashboard.visible: jq, the map { <section id>: shown } of a dashboard-layout answer (the input), for the
  widgets that place sections. Where personalization is not enabled every section is shown. (`!= false`,
  not `// true`: jq's `//` takes a false for missing, and would show every hidden section.)
*/}}
{{- define "dashboard.visible" -}}
(if (.available // false) then ([ (.sections // [])[] | { key: .id, value: .visible } ] | from_entries) else {} end) as $l | ({{ range $i, $s := include "dashboard.sections" . | fromJsonArray }}{{ if $i }}, {{ else }}{ {{ end }}{{ $s.id | quote }}: ($l[{{ $s.id | quote }}] != false){{ end }} })
{{- end -}}

{{/*
  dashboard.layoutStage: the step that reads the caller's own layout ConfigMap, in a RESTAction's `api`.

  THE PATH IS BUILT FROM THE CALLER'S USERNAME, which snowplow injects (a widget declaring
  `identityContext: [username]` gets the JWT's, and a client-sent one is stripped), so the RESTAction
  sees `.username` and its cache is per person. The username is only a lookup key: the step is dialled
  AS THE CALLER (no endpointRef, no userAccessFilter), so the apiserver's RBAC is the authorization,
  and a person with no Role on their ConfigMap gets 403 whatever name they ask for.

  THE GATE. Without a username (snowplow's prewarm resolves with no identity) the path would be the
  half-built `.../configmaps/dashboard-`, so the step must not RUN: a `dependsOn.iterator` that
  yields no element runs no request (scripts/lint-ra-paths.py). The iterator is where the absent
  username becomes an empty array; the path only reads what the element guarantees.

  `sha256` is a snowplow jq builtin (snowplow#1664), hence the chart's `krateo.io/requires-snowplow`.
*/}}
{{- define "dashboard.layoutStage" -}}
- name: layoutCm
  dependsOn:
    name: ""
    iterator: '[ select((.username // "") != "") | { username: .username } ]'
  path: '${ "/api/v1/namespaces/{{ .Values.layout.namespace }}/configmaps/dashboard-\(.username | sha256 | .[0:16])" }'
  verb: GET
  continueOnError: true
  errorKey: layoutError
{{- end -}}

{{/*
  dashboard.layoutRef: the ONE resourcesRefsTemplate of a widget that writes the layout: a PATCH of the
  caller's own ConfigMap, named by dashboard-layout's `cmName`. PATCH, not PUT: a merge patch of
  `data["layout.json"]` needs no resourceVersion and touches nothing else of the object (last write wins,
  which is all a layout needs), and the Role provisioned for the person grants get, update and patch on
  that name only. Not offered while there is no name (no identity), so a Button never points nowhere.
*/}}
{{- define "dashboard.layoutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.cmName // "") != "") ] }'
  template:
    id: layout-cm
    apiVersion: v1
    resource: configmaps
    namespace: {{ .Values.layout.namespace }}
    name: ${ .cmName }
    verb: PATCH
{{- end -}}

{{/*
  dashboard.compositionStages: the two steps that list the compositions the caller may see, the SAME definitions
  helm/portal's compositions-list uses (portal.crdsStage and portal.allCompositionsStage, _composition-stages.tpl,
  copied into this chart and kept byte-identical by scripts/test-copied-helpers.py), so a field added to the
  projection is in both and snowplow's stage cache serves one read to all of them.
*/}}
{{- define "dashboard.compositionStages" -}}
{{ include "portal.crdsStage" . }}
{{ include "portal.allCompositionsStage" . }}
{{- end -}}
