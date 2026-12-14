{{/* The three group choices of the user forms, once. The label's leading token (before the first space)
     is the group that is written; the rest is the explanation the person reads. form.settings-user-create
     carries the same three strings; keep them identical. */}}
{{- define "settings.userGroup.noneLabel" -}}none — portal access only, no cluster permissions{{- end }}
{{- define "settings.userGroup.devsLabel" -}}devs — can CREATE compositions in demo-system; reads namespaces, CRDs and widgets{{- end }}
{{- define "settings.userGroup.adminsLabel" -}}admins — FULL cluster administrator (ClusterRole/cluster-admin){{- end }}
{{- define "settings.userGroup.options" -}}
- {{ include "settings.userGroup.noneLabel" . | quote }}
- {{ include "settings.userGroup.devsLabel" . | quote }}
- {{ include "settings.userGroup.adminsLabel" . | quote }}
{{- end }}
{{/* The PATCH of the chosen group onto the User CR named by the (hidden) username field. The groups the form does not offer (`otherGroups`) are kept; `none` with no other
     group removes the key (a merge-patch null), exactly as the create form omits it. */}}
{{- define "settings.userGroup.ops" -}}
- resourceRefId: patch-user
  payload:
    apiVersion: basic.authn.krateo.io/v1alpha1
    kind: User
  payloadToOverride:
    - { name: metadata.name,      value: '${ .json.username }' }
    - { name: metadata.namespace, value: '{{ $.Release.Namespace }}' }
    - name: spec.groups
      value: '${ ((.json.group // "none") | split(" ")[0]) as $g | ((.json.otherGroups // []) + (if $g == "none" or $g == "" then [] else [$g] end)) as $all | if ($all | length) == 0 then null else $all end }'
{{- end }}
