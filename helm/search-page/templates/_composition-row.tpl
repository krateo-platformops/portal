{{/* The row search reads for a composition: written once, for the stage that lists them and the stage that reads the ones shared by name
     (portal.sharedCompositionsStage, _composition-stages.tpl). */}}
{{- define "search.compositionRow" -}}
{name: .metadata.name, ns: .metadata.namespace, kind: (.kind // ""), av: (.apiVersion // ""), conditions: (.status.conditions // []), wh: (.status.workloadHealthy // null), labels: [ ((.metadata.labels // {}) | to_entries[] | select(.key | contains("krateo.io/") | not) | (.key + "=" + (.value | tostring))) ]}
{{- end -}}
