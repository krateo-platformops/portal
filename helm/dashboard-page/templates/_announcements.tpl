{{/*
  announcements.widgets: the announcements slot's widgets, shared by every page chart that has one (this file is byte-identical in each; scripts/test-announcements.py
  checks it). Called with a dict: `root` (the chart's root context), `prefix` (the widgets' name prefix, so two charts never collide), `keyExtras` (the page's
  extras that partition the cache cell: whatever the announcements RESTAction reads from the request, here the page's own identity and `blueprint`).

  Bound to the RESTAction values `announcements.apiRef` names, never to one by name: its answer is {count, items[], announcementsError}, already ordered by
  severity then start, and each item has severity (info|warning|error), title, text, optionally titleKey/titleParams and textKey/textParams. The first three are Alerts
  (severity is the type; the key replaces the literal when the item names one); the rest fold under "Show N more" in one more Alert. A failed read has no items
  and draws nothing: an announcement that could not be read is not one to invent, and it never blocks the page. `identityContext: [username]` because the
  RESTAction filters by what the caller may see.
*/}}
{{- define "announcements.widgets" -}}
{{- $r := .root -}}
{{- $p := .prefix -}}
{{- $ke := .keyExtras -}}
{{- $ns := $r.Values.namespace -}}
{{- $ra := $r.Values.announcements.apiRef -}}
kind: Flex
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-announcements
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $ke }}
  identityContext: [username]
  apiRef:
    name: {{ $ra.name }}
    namespace: {{ $ra.namespace }}
  widgetData:
    allowedResources:
    - alerts
    vertical: true
    gap: small
    items: []
  widgetDataTemplate:
  - forPath: items
    expression: '${ ((.items // []) | length) as $n | [ range(1; ([$n, 3] | min) + 1) | { resourceRefId: ("{{ $p }}-announcement-" + tostring) } ] + (if $n > 3 then [ { resourceRefId: "{{ $p }}-announcement-more" } ] else [] end) }'
  resourcesRefs:
    items:
{{- range $i := until 3 }}
    - id: {{ $p }}-announcement-{{ add $i 1 }}
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: {{ $p }}-announcement-{{ add $i 1 }}
      namespace: {{ $ns }}
      resource: alerts
      verb: GET
{{- end }}
    - id: {{ $p }}-announcement-more
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: {{ $p }}-announcement-more
      namespace: {{ $ns }}
      resource: alerts
      verb: GET
{{- range $i := until 3 }}
---
kind: Alert
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-announcement-{{ add $i 1 }}
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $ke }}
  identityContext: [username]
  apiRef:
    name: {{ $ra.name }}
    namespace: {{ $ra.namespace }}
  widgetData:
    type: info
    showIcon: true
    closable: true
    compact: true
    title: ""
  widgetDataTemplate:
  - forPath: type
    expression: '${ ((.items // [])[{{ $i }}].severity // "info") as $s | if $s == "error" then "error" elif $s == "warning" then "warning" else "info" end }'
  - forPath: title
    expression: '${ (.items // [])[{{ $i }}].title // "" }'
  - forPath: titleKey
    expression: '${ (.items // [])[{{ $i }}].titleKey // "" }'
  - forPath: titleParams
    expression: '${ (.items // [])[{{ $i }}].titleParams // {} }'
  - forPath: description
    expression: '${ (.items // [])[{{ $i }}].text // "" }'
  - forPath: descriptionKey
    expression: '${ (.items // [])[{{ $i }}].textKey // "" }'
  - forPath: descriptionParams
    expression: '${ (.items // [])[{{ $i }}].textParams // {} }'
  resourcesRefs:
    items: []
{{- end }}
---
kind: Alert
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-announcement-more
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $ke }}
  identityContext: [username]
  apiRef:
    name: {{ $ra.name }}
    namespace: {{ $ra.namespace }}
  widgetData:
    type: info
    showIcon: true
    closable: false
    compact: true
    title: More announcements
    titleKey: app.dashboard.announcements.more-title
    rowsFold:
      label: Show more
      labelKey: app.dashboard.announcements.show-more
  widgetDataTemplate:
  - forPath: type
    expression: '${ ((.items // [])[3:] | map(.severity)) as $s | if ($s | index("error")) != null then "error" elif ($s | index("warning")) != null then "warning" else "info" end }'
  - forPath: titleParams
    expression: '${ { count: (((.items // []) | length) - 3) } }'
  - forPath: rowItems
    expression: '${ [ (.items // [])[3:][] | { text: .title, textKey: (.titleKey // ""), textParams: (.titleParams // {}) } ] }'
  - forPath: rowsFold.labelParams
    expression: '${ { count: (((.items // []) | length) - 3) } }'
  resourcesRefs:
    items: []
{{- end -}}

{{/* announcements.on: "true" when this install names the RESTAction that serves announcements (values `announcements.apiRef`, no default), else "". */}}
{{- define "announcements.on" -}}
{{- if and .Values.announcements .Values.announcements.apiRef .Values.announcements.apiRef.name .Values.announcements.apiRef.namespace }}true{{ end -}}
{{- end -}}
