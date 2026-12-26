{{/* The form-defaults notice Alert (portal#576): ONE Alert for every number of fields. The Alert's `rowsFold` is an */}}
{{/* optional object that must be OMITTED to draw the rows open. From snowplow 1.12.84 (the floor this chart */}}
{{/* declares is above it) a widgetDataTemplate expression with no output makes no assignment, so the key stays */}}
{{/* absent: blueprint-detail's schemaDefaults.rowsFold is null up to 3 fields and `// empty` then yields nothing. */}}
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
    - forPath: titleKey
      expression: '${ .schemaDefaults.titleKey // "" }'
    - forPath: description
      expression: '${ .schemaDefaults.action // "" }'
    - forPath: descriptionKey
      expression: '${ .schemaDefaults.actionKey // "" }'
    - forPath: rowItems
      expression: '${ .schemaDefaults.rowItems // [] }'
    - forPath: rowsFold
      expression: '${ .schemaDefaults.rowsFold // empty }'
  resourcesRefs:
    items: []
{{- end -}}
