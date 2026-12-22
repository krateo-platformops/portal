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
  {"id": "tenants",  "label": "Tenants", "labelKey": "app.dashboard.tenants.title",                "where": "top",  "widget": "dashboard-tenants",       "kind": "flexes",  "always": false},
  {"id": "health",   "label": "Health of compositions", "labelKey": "app.dashboard.health.title", "where": "side", "widget": "dashboard-health",        "kind": "cards",  "always": true},
  {"id": "capacity", "label": "Capacity in use", "labelKey": "app.dashboard.capacity.title",        "where": "side", "widget": "dashboard-capacity",      "kind": "cards",  "always": false},
  {"id": "recent",   "label": "Recent changes", "labelKey": "app.dashboard.recent.title",         "where": "main", "widget": "dashboard-recent",        "kind": "cards",   "always": true}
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

{{/* dashboard.layoutStage: the step that reads the caller's own layout ConfigMap: portal.userLayoutStage (_user-layout.tpl, copied from the portal chart). */}}
{{- define "dashboard.layoutStage" -}}
{{ include "portal.userLayoutStage" . }}
{{- end -}}

{{/* dashboard.layoutRef: the ONE resourcesRefsTemplate of a widget that writes the layout: portal.userLayoutRef (_user-layout.tpl). */}}
{{- define "dashboard.layoutRef" -}}
{{ include "portal.userLayoutRef" . }}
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

{{/*
  dashboard.mainRows: the JSON list of the names of the main row's variants, one per set of hidden column sections (the sections whose `where` is `main` or
  `side`): "dashboard-main" for none hidden, then "dashboard-main-no-health", "dashboard-main-no-health-no-capacity", ... (row.dashboard-main.yaml makes them; the
  page root names the one for the sections this person shows). A hidden section's id follows "-no-" in the sections' own order.
*/}}
{{- define "dashboard.mainRows" -}}
{{- $cols := list }}
{{- range $s := include "dashboard.sections" . | fromJsonArray }}{{ if or (eq $s.where "main") (eq $s.where "side") }}{{ $cols = append $cols $s }}{{ end }}{{ end }}
{{- $subsets := list (list) }}
{{- range $s := $cols }}{{ $next := list }}{{ range $sub := $subsets }}{{ $next = append $next $sub }}{{ $next = append $next (append $sub $s.id) }}{{ end }}{{ $subsets = $next }}{{ end }}
{{- $names := list }}
{{- range $hidden := $subsets }}{{ $name := "dashboard-main" }}{{ range $s := $cols }}{{ if has $s.id $hidden }}{{ $name = printf "%s-no-%s" $name $s.id }}{{ end }}{{ end }}{{ $names = append $names $name }}{{ end }}
{{- $names | toJson -}}
{{- end -}}

{{/*
  dashboard.mainRowExpr: the jq that names the main row for the sections `$v` (dashboard.visible's map) shows: "dashboard-main" then "-no-<id>" for each hidden column section.
*/}}
{{- define "dashboard.mainRowExpr" -}}
("dashboard-main"{{ range $s := include "dashboard.sections" . | fromJsonArray }}{{ if or (eq $s.where "main") (eq $s.where "side") }} + (if $v[{{ $s.id | quote }}] then "" else "-no-{{ $s.id }}" end){{ end }}{{ end }})
{{- end -}}
