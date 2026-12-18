{{/* COPIED FROM helm/portal/templates/_user-layout.tpl so this chart can include portal.userLayoutStage and portal.userLayoutRef (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  THE PERSON'S OWN LAYOUT ConfigMap, in ONE place: where it is read and how it is written. Two page charts use it: the dashboard (it
  shows the layout) and the compositions page (its Pin action adds a composition to the layout's `pinned`). The ConfigMap is one per person
  in `layout.namespace` (that value, the same in both charts), named `dashboard-` and the first 16 hex characters of the SHA-256 of
  the username.
*/}}
{{/*
  portal.userLayoutStage: the step that reads the caller's own layout ConfigMap, in a RESTAction's `api`.

  THE PATH IS BUILT FROM THE CALLER'S USERNAME, which snowplow injects (a widget declaring
  `identityContext: [username]` gets the JWT's, and a client-sent one is stripped), so the RESTAction
  sees `.username` and its cache is per person. The username is only a lookup key: the step is dialled
  AS THE CALLER (no endpointRef, no userAccessFilter), so the apiserver's RBAC is the authorization,
  and a person with no Role on their ConfigMap gets 403 whatever name they ask for.

  THE GATE. Without a username (snowplow's prewarm resolves with no identity) the path would be the
  half-built `.../configmaps/dashboard-`, so the step must not RUN: a `dependsOn.iterator` that
  yields no element runs no request (scripts/lint-ra-paths.py). The iterator is where the absent
  username becomes an empty array; the path only reads what the element guarantees.

  `sha256` is a snowplow jq builtin (snowplow#1664), hence the chart's `krateo.io/requires-snowplow`.
*/}}
{{- define "portal.userLayoutStage" -}}
- name: layoutCm
  dependsOn:
    name: ""
    iterator: '[ select((.username // "") != "") | { username: .username } ]'
  path: '${ "/api/v1/namespaces/{{ .Values.layout.namespace }}/configmaps/dashboard-\(.username | sha256 | .[0:16])" }'
  verb: GET
  continueOnError: true
  errorKey: layoutError
{{- end -}}

{{/*
  portal.userLayoutRef: the ONE resourcesRefsTemplate of a widget that writes the layout: a PATCH of the
  caller's own ConfigMap, named by dashboard-layout's `cmName`. PATCH, not PUT: a merge patch of
  `data["layout.json"]` needs no resourceVersion and touches nothing else of the object (last write wins,
  which is all a layout needs), and the Role provisioned for the person grants get, update and patch on
  that name only. Not offered while there is no name (no identity), so a Button never points nowhere.
*/}}
{{- define "portal.userLayoutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.cmName // "") != "") ] }'
  template:
    id: layout-cm
    apiVersion: v1
    resource: configmaps
    namespace: {{ .Values.layout.namespace }}
    name: ${ .cmName }
    verb: PATCH
{{- end -}}
