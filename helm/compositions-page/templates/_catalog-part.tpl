{{/*
  compositions.catalogPartOfChart: `parts` (portal.catalogPartStep) of the composition page: the part of the built-in catalog the composition's chart
  is in. The chart is the one its definition names (the composition's own labels name the definition, as in the filter). A composition with no such
  labels, or whose definition the caller cannot read, has no chart to look up: the part of "" is read, so the list still counts as read.
*/}}
{{- define "compositions.catalogPartOfChart" -}}
(.name // "") as $n | (.namespace // "") as $ns | (.cds | if type == "array" then . else [] end) as $cds | ([ (.found, .foundShared) | arrays | .[] | objects | select(.metadata.name == $n and .metadata.namespace == $ns) | (.metadata.labels // {}) as $l | (([ $cds[] | objects | select(.name == ($l["krateo.io/composition-definition-name"] // "") and .ns == ($l["krateo.io/composition-definition-namespace"] // "")) ][0] // {}).chart // "" | tostring) ] | if length == 0 then [ "" ] else . end | .[]) | catalogPartOf(.; {{ include "portal.catalogPartCount" . }})
{{- end -}}
