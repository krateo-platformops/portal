{{/* A statement of files/rollup/ (vendored byte-exact from observability's docs/portal-rollups.md, scripts/vendor-portal-rollups.py),
     as the text of a jq string literal inside a RESTAction path: percent-encoded, each {placeholder} closed out of the
     literal and replaced by the jq variable that holds its value, which is already encoded where it carries a space
     ("24%20HOUR"). Arguments: (list $ "name" (dict "iv" "$iv" ...)). The statement itself is never edited here. */}}
{{- define "obs-rollup.sql" -}}
{{- $root := index . 0 -}}
{{- $enc := $root.Files.Get (printf "files/rollup/%s.sql" (index . 1)) | urlquery | replace "+" "%20" -}}
{{- range $p, $var := (index . 2) -}}
{{- $enc = replace (printf "%%7B%s%%7D" $p) (printf "\" + %s + \"" $var) $enc -}}
{{- end -}}
{{- $enc -}}
{{- end -}}
