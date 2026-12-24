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
  {"id": "guide",    "label": "Get started", "labelKey": "app.dashboard.guide.title",            "where": "top",  "widget": "dashboard-guide-card",    "kind": "cards",    "always": false},
  {"id": "stats",    "label": "Stat cards", "labelKey": "app.dashboard.customize-fields.section-stats",             "where": "top",  "widget": "dashboard-strip",         "kind": "listies", "always": true},
  {"id": "tenants",  "label": "{{ include "portal.tenancyText" (list $ "Tenants" "Organizations") }}", "labelKey": "{{ include "portal.tenancyKey" (list $ "app.dashboard.tenants.title") }}",                "where": "top",  "widget": "dashboard-tenants-card",  "kind": "cards",    "always": false},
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
  dashboard.compositionStages: the steps that list the compositions the caller may see (and the ones shared with them by name), the SAME definitions
  helm/portal's compositions-list uses (portal.crdsStage and portal.allCompositionsStage, _composition-stages.tpl,
  copied into this chart and kept byte-identical by scripts/test-copied-helpers.py), so a field added to the
  projection is in both and snowplow's stage cache serves one read to all of them.
  Takes the root context, or a dict {ctx, crdsAfter}: `crdsAfter` names a stage the `crds` read waits for (the tenants card, which reads `admin` and `crds`).
*/}}
{{- define "dashboard.compositionStages" -}}
{{- $ctx := . -}}{{- $crdsAfter := "" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $crdsAfter = (.crdsAfter | default "") -}}{{- end -}}
{{ include "portal.crdsStage" (dict "ctx" $ctx "after" $crdsAfter) }}
{{ include "portal.allCompositionsStage" $ctx }}
{{ include "portal.sharedKindsStages" (dict "ctx" $ctx "after" "allCompositions") }}
{{ include "portal.sharedCompositionsStage" $ctx }}
{{- end -}}
