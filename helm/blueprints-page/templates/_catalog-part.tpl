{{/*
  blueprints.catalogPartOfChart: `parts` (portal.catalogPartStep) of the blueprint page: the part of the built-in catalog the installed chart is in.
  The chart's name is the one the page looks up: the repo name of a helm install, else the last segment of the chart's address, read the two ways the
  filter reads it (for an OCI address the digest and the tag dropped, installedChartName; for any address the tag alone). They are almost always one name.
  A definition that could not be read reads the part of "", so the list still counts as read.
*/}}
{{- define "blueprints.catalogPartOfChart" -}}
((([ .compdef | objects ][0] // {}).spec.chart? // {}) | if type == "object" then . else {} end) as $c | (($c.repo // "") | tostring) as $r | (($c.url // "") | tostring) as $u | (if $r != "" then $r else (($u | sub("@[^/]*$"; "") | sub("/+$"; "") | split("/") | last // "" | sub(":[^:/]*$"; "")), ($u | sub("/+$"; "") | split("/") | last // "" | sub(":[^:/]*$"; ""))) end) | catalogPartOf(.; {{ include "portal.catalogPartCount" . }})
{{- end -}}
