{{/* The PATCH of the chosen group onto the User CR named by the (hidden) username field. The groups the form does not offer (`otherGroups`) are kept; `none` with no other
     group removes the key (a merge-patch null), exactly as the create form omits it. */}}
{{- define "settings.userGroup.ops" -}}
- resourceRefId: patch-user
  errorMessageCases:
    - status: "4xx"
      key: app.settings.user-group.error
      fallback: "The group could not be changed. Check that the account still exists, then try again."
  payload:
    apiVersion: basic.authn.krateo.io/v1alpha1
    kind: User
  payloadToOverride:
    - { name: metadata.name,      value: '${ .json.username }' }
    - { name: metadata.namespace, value: '{{ $.Release.Namespace }}' }
    - name: spec.groups
      value: '${ ((.json.group // "none") | split(" ")[0]) as $g | ((.json.otherGroups // []) + (if $g == "none" or $g == "" then [] else {{ include "settings.groupsFor" . }} end)) as $all | if ($all | length) == 0 then null else $all end }'
{{- end }}
