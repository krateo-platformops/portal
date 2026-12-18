{{/*
  The Settings pages' reading and writing of the platform's role groups. `groups.admins` and `groups.devs` are LISTS of names (an install can
  carry the bare name and the full path at once while it moves from one to the other). A one-name list renders exactly the jq these pages had
  when the name was a literal, so a default install renders the same bytes; a longer list renders the same test over every name.

  settings.groupIs     jq: the string `expr` IS one of the role's names.     args: ctx, role, expr
  settings.groupsHave  jq: the array  `expr` HOLDS one of the role's names.  args: ctx, role, expr
  settings.groupsNone  jq: the string `.` is NONE of the names of admins and devs. args: ctx
  settings.groupsFor   jq: the groups to WRITE for a chosen role token `$g` ("admins" or "devs"): the role's whole list. args: ctx
*/}}
{{- define "settings.groupIs" -}}
{{- $l := index .ctx.Values.groups .role -}}
{{- if eq (len $l) 1 -}}{{ .expr }} == {{ index $l 0 | toJson }}{{- else -}}({{ .expr }} | IN({{ $l | toJson }}[])){{- end -}}
{{- end -}}

{{- define "settings.groupsHave" -}}
{{- $l := index .ctx.Values.groups .role -}}
{{- if eq (len $l) 1 -}}({{ .expr }} | index({{ index $l 0 | toJson }})) != null{{- else -}}({{ .expr }} | any(.[]; IN({{ $l | toJson }}[]))){{- end -}}
{{- end -}}

{{- define "settings.groupsNone" -}}
{{- $a := .ctx.Values.groups.admins -}}
{{- $d := .ctx.Values.groups.devs -}}
{{- if and (eq (len $a) 1) (eq (len $d) 1) -}}. != {{ index $a 0 | toJson }} and . != {{ index $d 0 | toJson }}{{- else -}}(IN({{ concat $a $d | toJson }}[]) | not){{- end -}}
{{- end -}}

{{- define "settings.groupsFor" -}}
{{- $a := .Values.groups.admins -}}
{{- $d := .Values.groups.devs -}}
{{- if and (eq (toJson $a) "[\"admins\"]") (eq (toJson $d) "[\"devs\"]") -}}[$g]{{- else -}}({ "admins": {{ $a | toJson }}, "devs": {{ $d | toJson }} }[$g] // [$g]){{- end -}}
{{- end -}}
