{{/*
  A CONTROL WHOSE WRITE THE CALLER MAY NOT MAKE IS LOCKED AND SAYS WHY. snowplow leaves a write ref the caller may not use out of the answer, and a press
  then does nothing at all. The RESTAction asks the question as the caller (an `access` stage); only a clear no locks, so no answer, or one that was not
  evaluated, leaves the control usable and the cluster still decides. One definition of "a clear no", and one for how a form and a button say it.
*/}}
{{- define "blueprint-onboarding.clearNoDef" -}}
def clearNo($a): ($a | type) == "object" and $a.allowed == false and $a.evaluated != false;
{{- end -}}
{{/* widgetDataTemplate entries of a Form. Arguments: flag (jq, true when denied), text, key, also (jq: another reason Submit is off, optional). */}}
{{- define "blueprint-onboarding.deniedForm" -}}
- forPath: disabled
  expression: '${ {{ .flag }} == true }'
- forPath: submitDisabled
  expression: '${ {{ .flag }} == true{{ with .also }} or ({{ . }}){{ end }} }'
- forPath: notices
  expression: '${ if {{ .flag }} == true then [ { type: "warning", title: "{{ .text }}", titleKey: "{{ .key }}" } ] else [] end }'
{{- end -}}
{{/* widgetDataTemplate entries of a Button. Arguments: flag, text, key, also (jq: another reason it is off, optional). */}}
{{- define "blueprint-onboarding.deniedButton" -}}
- forPath: disabled
  expression: '${ {{ .flag }} == true{{ with .also }} or ({{ . }}){{ end }} }'
- forPath: disabledReasonKey
  expression: '${ if {{ .flag }} == true then "{{ .key }}" else "" end }'
{{- end -}}
