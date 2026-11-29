{{/* The form-defaults notice Alert (portal#576), in its two shapes. snowplow's widgetDataTemplate always */}}
{{/* assigns the value an expression yields (a jq `empty` becomes ""; null stays null), and the Alert's */}}
{{/* `rowsFold` is an optional object that must be OMITTED to draw the rows open, so the fold cannot be */}}
{{/* a conditional template path. The page's items pick the shape: alert-blueprint-detail-defaults (3 or */}}
{{/* fewer fields, rows open, no rowsFold at all) or alert-blueprint-detail-defaults-folded (above 3, */}}
{{/* rowsFold from blueprint-detail's schemaDefaults.rowsFold; the `// { label: "" }` is only the */}}
{{/* never-drawn value the page does not mount this Alert for, like the "" and [] fallbacks above it). */}}
{{- define "blueprints.defaultsAlert" -}}
kind: Alert
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ .name }}
  namespace: {{ .root.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  {{/* F6 (snowplow#130): extras keys that partition this widget's cache cell. */}}
  keyExtras: [name, namespace]
  widgetData:
    title: ""
    type: info
    showIcon: true
    rowsMonospace: true
  apiRef:
    name: blueprint-detail
    namespace: {{ .root.Values.namespace }}
  widgetDataTemplate:
    - forPath: title
      expression: '${ .schemaDefaults.title // "" }'
    - forPath: description
      expression: '${ .schemaDefaults.action // "" }'
    - forPath: rows
      expression: '${ .schemaDefaults.rows // [] }'
    {{- if .folded }}
    - forPath: rowsFold
      expression: '${ .schemaDefaults.rowsFold // { label: "" } }'
    {{- end }}
  resourcesRefs:
    items: []
{{- end -}}
