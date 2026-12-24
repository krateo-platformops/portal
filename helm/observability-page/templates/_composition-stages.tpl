{{/* COPIED FROM helm/portal/templates/_composition-stages.tpl so this chart can include portal.sharedKindsStages, portal.sharedCompositionsStage and portal.compositionRows (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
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
  portal.crdsStage takes the root context, or a dict {ctx, after}: `after` names a stage `crds` waits for (by name only), for a page whose own steps
  read both that stage and `crds` (the Dashboard's tenants read `admin` and `crds`).
*/}}
{{- define "portal.crdsStage" -}}
{{- $after := "" -}}{{- if hasKey . "ctx" -}}{{- $after = (.after | default "") -}}{{- end -}}
- name: crds
{{- if $after }}
  dependsOn:
    name: {{ $after }}
{{- end }}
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
    {{/* ONE LIST PER KIND, not one per definition version. Two definitions of one kind at two versions share ONE CRD (core-provider
         docs/design/composition-version-management.md, section 3) and, with conversion None, a list at any served version returns EVERY stored
         object: reading once per definition version listed each composition twice, in the list, in the counts and on the dashboard. The kind is
         read at its highest version by numbers (v0-2-170 after v0-2-99); where a write goes does not depend on this version (compositions.writeTarget). */}}
    iterator: '[ (.crds // [])[] ] | group_by([.plural, .kind]) | map(sort_by(((.version // "") | ltrimstr("v") | split("-") | map(tonumber? // 0))) | last)'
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
     | {{ include "portal.compositionRow" . }}]
{{- end -}}

{{/* One row of a composition list: the projection every composition list reads, written ONCE so the `list` stage above and the
     `get` stage below cannot drift apart. Output is a jq object constructor on one line. */}}
{{- define "portal.compositionRow" -}}
{uid: .metadata.uid, name: .metadata.name, ns: .metadata.namespace, ts: .metadata.creationTimestamp, kind: .kind, av: .apiVersion, conditions: (.status.conditions // []), evaluated: .status.healthEvaluatedChildren, managed: .status.managedChildrenCount, unreadable: .status.unreadableChildrenCount, wh: .status.workloadHealthy, whMsg: (.status.healthMessage // ""), cd: ((.metadata.labels // {})["krateo.io/composition-definition-name"] // ""), cdNs: ((.metadata.labels // {})["krateo.io/composition-definition-namespace"] // ""), placement: (.status.placement // null), st: ({url: .status.url, urlLabel: .status.urlLabel, unrefreshedFields: .status.unrefreshedFields, installRecovery: .status.installRecovery, installFailures: .status.installFailures, healthyChildrenCount: .status.healthyChildrenCount, managedChildrenCount: .status.managedChildrenCount} + (if ((.status // {}) | has("managed")) then {managed: []} else {} end) + (if (.status.firstReadyTime // "") != "" then {firstReadyTime: .status.firstReadyTime} else {} end) + (if (.status.helmChartVersion // "") != "" then {helmChartVersion: .status.helmChartVersion} else {} end)), platform: ((((.metadata.labels // {})["krateo.io/composition-name"]) == "installer") or (((.metadata.labels // {})["krateo.io/composition-definition-name"]) == "installer"))} + (((.metadata.labels // {})["krateo.io/composition-version"] // "") as $lv | if $lv != "" and $lv != ((.apiVersion // "") | split("/") | if length > 1 then .[1] else "" end) then {lv: $lv} else {} end)
{{- end -}}


{{/*
  SHARING A SINGLE COMPOSITION. A person can be granted `get` on one composition by name (a Role with resourceNames) and nothing
  else. The `list` stages above answer them nothing: `list` is not what a by-name Role holds, and the CompositionDefinitions that
  name the kinds are not theirs to list. The three defines below read what `get` allows, and every page that lists compositions
  carries them: a person with nothing shared sees exactly what the list gives them (scripts/test-composition-sharing.py compares).

  portal.sharedKindsStages    the kinds, from the API server's own discovery (`/apis/composition.krateo.io`, `/apis/composition.krateo.io/<version>`),
                              read AS THE CALLER, which any signed-in person may do. The kinds the CompositionDefinitions name (stage crds) are
                              added in the next stage, never replaced: a platform that restricts discovery keeps what it had. Kind names never
                              leave the RESTAction: no output carries one, only the compositions the caller may `get`.
  portal.sharedCompositionsStage  one cluster-scope read per kind, each item kept only where the caller may `get` it BY NAME
                              (userAccessFilter verb get, nameFrom the item's own name). Same projection as allCompositions.
  portal.compositionRows      the jq expression a filter reads the rows from: `.allCompositions` (what the caller may list) plus
                              the rows only `get` reaches, each marked `sharedViaGet: true` (matched by kind, namespace and name).
*/}}
{{/* The three defines take the chart's root context (`.`), or a dict for a caller whose stages are not named or shaped as compositions-list's:
       ctx      the root context (required in the dict form)
       row      portal.sharedCompositionsStage: the define that writes the row projection, default portal.compositionRow
       listed   portal.compositionRows: the name of the stage the `list` rows are read from, default allCompositions
       gate     portal.sharedKindsStages: {name, iterator} of a gate stage the discovery stages depend on, for a page that reads nothing
                until its gate says the caller has the page (dashboard-inbox).
       after    portal.sharedKindsStages: the name of the stage that lists the compositions (and so reads `crds`): the discovery waits for it, so that
                `.crds` and that stage's rows are there when the shared read and whatever waits for it run. The order is stated, not left to the queue.
                With a gate the discovery keeps the gate's iterator and waits for `after` (which itself comes after the gate). */}}
{{- define "portal.sharedKindsStages" -}}
{{- $ctx := . -}}{{- $gate := dict -}}{{- $after := "" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $gate = (.gate | default dict) -}}{{- $after = (.after | default "") -}}{{- end -}}
{{- $dep := ($after | default $gate.name) -}}
- name: sharedVersions
  {{- if $dep }}
  dependsOn:
    name: {{ $dep }}
    {{- if $gate.iterator }}
    iterator: {{ $gate.iterator | quote }}
    {{- end }}
  {{- end }}
  path: /apis/composition.krateo.io
  verb: GET
  headers:
  - 'Accept: application/json'
  filter: "[.sharedVersions.versions[]? | {version: .version}]"
  continueOnError: true
  errorKey: sharedVersionsError
- name: sharedKinds
  dependsOn:
    name: sharedVersions
    iterator: ".sharedVersions"
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
  - 'Accept: application/json'
  {{/* In an iterated stage the response is the item itself, not under the stage's name (hence the // .). */}}
  filter: "(.sharedKinds // .) as $r | [$r.resources[]? | select((.name | test(\"/\")) | not) | {plural: .name, version: ($r.groupVersion | split(\"/\")[1])}]"
  continueOnError: true
  errorKey: sharedKindsError
{{- end -}}

{{- define "portal.sharedCompositionsStage" -}}
{{- $ctx := . -}}{{- $row := "portal.compositionRow" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $row = (.row | default $row) -}}{{- end -}}
- name: sharedCompositions
  dependsOn:
    name: sharedKinds
    {{/* ONE READ PER KIND, in ONE version: the version a CompositionDefinition names when one does (the highest, if two do), else the highest the discovery serves. Every served
         version of a kind returns the same objects, so reading each version would only multiply the reads (and the informers snowplow keeps, one per version) by the versions
         served. A kind a definition names is read in the version the list stage reads, so both stages share one cached read. Versions order by their numbers (v1-10-0 after v1-9-0). */}}
    iterator: '(((.crds // []) | map({plural, version})) as $def | (((.sharedKinds // []) | flatten) | map({plural, version})) as $disc | (($def + $disc) | group_by(.plural) | map(. as $g | ([ $g[] | select(. as $x | any($def[]; . == $x)) ]) as $fromDef | (if ($fromDef | length) > 0 then $fromDef else $g end) | max_by(.version | ltrimstr("v") | split("-") | map(tonumber? // 0)))))'
  path: ${ "/apis/composition.krateo.io/" + (.version) + "/" + (.plural) }
  verb: GET
  headers:
  - 'Accept: application/json'
  continueOnError: true
  errorKey: sharedCompositionsError
  userAccessFilter:
    verb: get
    group: composition.krateo.io
    resourcesFrom: "[ ((.crds // []) + ((.sharedKinds // []) | flatten))[] | .plural ] | unique"
    namespaceFrom: .metadata.namespace
    nameFrom: .metadata.name
  filter: >
    [.sharedCompositions.items[]?
     | {{ include $row $ctx }}]
{{- end -}}

{{- define "portal.compositionRows" -}}
{{- $ctx := . -}}{{- $listed := "allCompositions" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $listed = (.listed | default $listed) -}}{{- end -}}
((.{{ $listed }} // []) as $listed | ($listed | map({key: ((.kind // "") + "/" + (.ns // "") + "/" + (.name // "")), value: true}) | from_entries) as $seen | $listed + [((.sharedCompositions // []) | arrays | .[]?) | select(($seen[(.kind // "") + "/" + (.ns // "") + "/" + (.name // "")] // false) | not) | . + {sharedViaGet: true}])
{{- end -}}

{{/* portal.sharedReadErrors: the errors of the discovery reads (a list, empty when none), and ONLY when the page found no composition at all. A refused discovery
     means the kinds a person holds by name could not be looked for: with rows the page is whole (what the caller may list is shown), with none it must say it could
     not read, never "nothing here". With the discovery refused the by-name read still covers the kinds the CompositionDefinitions name. */}}
{{- define "portal.sharedReadErrors" -}}
(if (({{ include "portal.compositionRows" . }} | if type == "array" then . else [] end) | length) == 0 then ([ (.sharedVersionsError // empty), (.sharedKindsError // empty) ] | map(select(. != null and . != [] and . != ""))) else [] end)
{{- end -}}

{{/*
  portal.labelServedStage — is the version a composition's label names served for its kind? The address of a write is that version, never the
  one the list read the composition through (see compositions.writeTarget, _composition-pick.tpl: core-provider labels an instance with the version
  of the endpoint a write came through, so a write through another version moves it). The label travels in a row as `lv`, ONLY when it differs from the version the row was read at (a row on the version read carries nothing more). This reads the discovery
  document of each DISTINCT label version that differs from the version the row was read at: with every composition on the version read, no call.
  The consumer reads (.labelServed | arrays | .[] | objects) as rows {servedVersion, kind}. Needs the stages `allCompositions` and `sharedCompositions` (the rows are portal.compositionRows: what the caller may list and what only `get` reaches).
*/}}
{{- define "portal.labelServedStage" -}}
- name: labelServed
  dependsOn:
    name: sharedCompositions
    iterator: >-
      [ ({{ include "portal.compositionRows" . }} | if type == "array" then . else [] end)[] | objects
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
