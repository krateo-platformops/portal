{{/* COPIED FROM helm/settings-page/templates/_access-delete-pair.tpl so groups-page can include access.deletePairOps (a define lives in the chart that declares it). Keep byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  access.deletePairOps: the `ops` of an action that takes a granted access away: the RoleBinding is deleted FIRST, then its Role.

  The order is the safe one: an interrupted set leaves a Role nobody is bound to, never a binding without its Role. ONE definition for
  every place that takes a portal-made grant away, so the order cannot drift between them: the Revoke button of settings-page (the source;
  its two DELETE targets come from resourcesRefsTemplate, so its ops name only the refs) and the "Take access away" row action of the group
  page (a copy, byte-identical under its header: scripts/test-copied-helpers.py), whose targets are the row's own live names.

  Arguments (a dict):
    bindingId  the resourcesRefs id of the DELETE of the RoleBinding
    roleId     the resourcesRefs id of the DELETE of the Role
    words      the catalog key stem of the two refusal sentences (`<words>.refused-binding`, `<words>.refused-role`), in the page's own namespace
    row        true: the names come from the clicked row (`.json.bindingName`, `.json.roleName`, `.json.namespace`), and the Role is kept when
               the row says another binding still uses it (`.json.roleShared` is "true"); false: no override, the refs already carry the names

  Used as: ops:{{ include "access.deletePairOps" (dict "bindingId" "x" "roleId" "y" "row" false "words" "app.x.y") | nindent 12 }}
  Free of single quotes outside its own single-quoted scalars.
*/}}
{{- define "access.deletePairOps" -}}
- resourceRefId: {{ .bindingId }}
  errorMessageCases:
    - status: "4xx"
      key: {{ .words }}.refused-binding
      fallback: "Nothing was removed: the access is still in place. Refresh the page and try again, or ask someone allowed to manage access."
{{- if .row }}
  payloadToOverride:
    - name: metadata.name
      value: '${ .json.bindingName }'
    - name: metadata.namespace
      value: '${ .json.namespace }'
{{- end }}
- resourceRefId: {{ .roleId }}
  errorMessageCases:
    - status: "4xx"
      key: {{ .words }}.refused-role
      fallback: "The access is removed. Its role was left behind and gives nothing unless someone assigns it. Ask an administrator to delete the role before this access is given again."
{{- if .row }}
  when: '${ (.json.roleShared // "false") != "true" }'
  payloadToOverride:
    - name: metadata.name
      value: '${ .json.roleName }'
    - name: metadata.namespace
      value: '${ .json.namespace }'
{{- end }}
{{- end }}
