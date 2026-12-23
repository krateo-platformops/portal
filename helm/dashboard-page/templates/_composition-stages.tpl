{{/* COPIED FROM helm/portal/templates/_composition-stages.tpl so this chart can include portal.crdsStage and portal.allCompositionsStage (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.crdsStage and portal.allCompositionsStage: the two steps that list the compositions the caller may see.
  Discovery lists the CompositionDefinitions the caller may list (RBAC-native, under a userAccessFilter), then one
  cluster-scope LIST per generated kind, each item kept only where the caller may list it. They are defined ONCE,
  here, and used by restaction.compositions-list (chart portal) and by the dashboard's pinned compositions
  (restaction.dashboard-pinned and dashboard-pin-options, chart dashboard-page, through the copy of this file under
  a COPIED FROM header, which scripts/test-copied-helpers.py keeps byte-identical): a field added to the projection is
  then in both, and snowplow's stage cache serves the same read to all of them. They used to be a hand-kept copy that
  scripts/test-dashboard-layout.py compared; the field #630 added to one was not added to the other, and nothing ran
  that test.

  Each emits ONE list item at column 0; the includer indents it (nindent) to its own `api:` list.
*/}}
{{- define "portal.crdsStage" -}}
- name: crds
  path: /apis/core.krateo.io/v1alpha1/compositiondefinitions
  verb: GET
  userAccessFilter:
    verb: list
    group: core.krateo.io
    resource: compositiondefinitions
    namespaceFrom: .metadata.namespace
  filter: "[.crds.items[]? | select(.status.resource != null and .status.apiVersion != null) | {plural: .status.resource, version: (.status.apiVersion | split(\"/\")[1]), kind: (.status.kind // \"\")}] | unique"
  continueOnError: true
  errorKey: crdsError
{{- end -}}

{{- define "portal.allCompositionsStage" -}}
- name: allCompositions
  {{/* Phase 3' / portal-chart 0.30.177 — namespace-dim REMOVED from iterator. */}}
  {{/* */}}
  {{/* PRIOR SHAPE (portal-chart 0.30.176): iterator was the K×N (CRDs × */}}
  {{/* namespaces) cross-product emitted by compositions-get-ns-and-crd. The */}}
  {{/* per-(CRD,ns) LIST then ran through snowplow's cluster_list collapse to */}}
  {{/* a single cluster-scope LIST per CRD (Ship D.5 / 0.30.152). */}}
  {{/* */}}
  {{/* NEW SHAPE: iterator is just the K CRD entries. Each iteration hits the */}}
  {{/* cluster-scope LIST endpoint /apis/composition.krateo.io/<version>/<plural> */}}
  {{/* directly (no /namespaces/<ns>/ segment). The per-item UAF gates by */}}
  {{/* .metadata.namespace, so narrow-RBAC users receive only items in */}}
  {{/* namespaces where they hold the grant — byte-equivalent to today's */}}
  {{/* runtime collapse + per-item refilter. */}}
  dependsOn:
    name: crds
    iterator: ".crds"
  path: ${ "/apis/composition.krateo.io/" + (.version) + "/" + (.plural) }
  verb: GET
  continueOnError: true
  errorKey: allCompositionsError
  userAccessFilter:
    verb: list
    group: composition.krateo.io
    resourcesFrom: "[ (.crds // [])[] | .plural ]"
    namespaceFrom: .metadata.namespace
  filter: >
    [.allCompositions.items[]?
     | {uid: .metadata.uid, name: .metadata.name, ns: .metadata.namespace, ts: .metadata.creationTimestamp, kind: .kind, av: .apiVersion, conditions: (.status.conditions // []), evaluated: .status.healthEvaluatedChildren, managed: .status.managedChildrenCount, unreadable: .status.unreadableChildrenCount, wh: .status.workloadHealthy, whMsg: (.status.healthMessage // ""), cd: ((.metadata.labels // {})["krateo.io/composition-definition-name"] // ""), cdNs: ((.metadata.labels // {})["krateo.io/composition-definition-namespace"] // ""), placement: (.status.placement // null), st: ({url: .status.url, urlLabel: .status.urlLabel, unrefreshedFields: .status.unrefreshedFields, installRecovery: .status.installRecovery, installFailures: .status.installFailures, healthyChildrenCount: .status.healthyChildrenCount, managedChildrenCount: .status.managedChildrenCount} + (if ((.status // {}) | has("managed")) then {managed: []} else {} end) + (if (.status.firstReadyTime // "") != "" then {firstReadyTime: .status.firstReadyTime} else {} end) + (if (.status.helmChartVersion // "") != "" then {helmChartVersion: .status.helmChartVersion} else {} end)), platform: ((((.metadata.labels // {})["krateo.io/composition-name"]) == "installer") or (((.metadata.labels // {})["krateo.io/composition-definition-name"]) == "installer"))}
     + (((.metadata.labels // {})["krateo.io/composition-version"] // "") as $lv | if $lv != "" and $lv != ((.apiVersion // "") | split("/") | if length > 1 then .[1] else "" end) then {lv: $lv} else {} end)]
{{- end -}}

{{/*
  portal.labelServedStage — is the version a composition's label names served for its kind? The address of a write is that version, never the
  one the list read the composition through (see compositions.writeTarget, _composition-pick.tpl: core-provider labels an instance with the version
  of the endpoint a write came through, so a write through another version moves it). The label travels in a row as `lv`, ONLY when it differs from the version the row was read at (a row on the version read carries nothing more). This reads the discovery
  document of each DISTINCT label version that differs from the version the row was read at: with every composition on the version read, no call.
  The consumer reads (.labelServed | arrays | .[] | objects) as rows {servedVersion, kind}. Needs the stage `allCompositions`.
*/}}
{{- define "portal.labelServedStage" -}}
- name: labelServed
  dependsOn:
    name: allCompositions
    iterator: >-
      [ ((.allCompositions // []) | if type == "array" then . else [] end)[] | objects
        | (.lv // "") as $l
        | select($l != "" and ($l | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) and $l != ((.av // "") | split("/") | if length > 1 then .[1] else "" end))
        | { version: $l } ] | unique
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: labelServedError
  filter: '[ (.labelServed | objects) | (.groupVersion // "") as $gv | ((.resources // [])[]? | select(((.name // "") | test("/") | not)) | { servedVersion: ($gv | split("/") | .[1] // ""), kind: (.kind // "") }) ]'
{{- end -}}
