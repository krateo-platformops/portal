{{/*
  compositions.fallbackStages — a composition's BARE address (/compositions/{namespace}/{name}, no ?apiVersion and ?kind) finds its kind from what the person can read.

  The kinds the first reads search come from the CompositionDefinitions the CALLER may list (`crds`) and the one kind a link names (`namedkind`). A person whose
  only right on a composition is a share (`get` by name) can list no definition, so a bare address searched no kind and the page said "doesn't exist, or you can't
  read it". Here, only when (a) the address carries no hint, (b) a name and a namespace were asked for and (c) the first reads (`found`, `foundShared`) found
  nothing, the API's own discovery (every kind composition.krateo.io serves, which every authenticated caller may read) says which kinds exist, and the same two
  reads as before are made for each kind the definitions did not already name: a cluster list under the caller's own access filter, and the by-name twin. The
  apiserver's RBAC decides what is visible; the discovery only names kinds. One read per kind, in the highest version served (every served version returns the
  same objects, and the dashboard's discovery reads the same way). The reads cost 1 + V + 2K calls (V served versions, K kinds), only here and only for an address
  that found nothing; as before, the namespace is selected again in each filter (an iterator over lists of one kind may be answered with one list over the whole
  cluster for a caller who may list that kind everywhere).

  What this finds is NOT merged into `found`: the page offers each kind it found as a link that carries its ?apiVersion and ?kind (`choose`), which opens the
  composition through the reads every other widget on the page already makes. See restaction.composition-detail.yaml.

    compositions.fallbackStages   the four steps, after `foundShared`
    compositions.fallbackKinds    the jq that picks, from `fbKinds`, one {plural, version} per kind not already searched, in its highest version
*/}}
{{- define "compositions.fallbackKinds" -}}
(((.crds // []) + (.namedkind // [])) | map(.plural)) as $have
 | [ (.fbKinds // []) | flatten | .[]? | objects | select((.plural // "") | test("^[a-z0-9]+$")) | select((.version // "") | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"))
     | select(.plural as $p | ($have | index($p)) == null) | {plural, kind, version} ]
 | group_by(.plural) | map(max_by(.version | ltrimstr("v") | split("-") | map(tonumber? // 0)))
{{- end -}}

{{- define "compositions.fallbackStages" -}}
- name: fbVersions
  dependsOn:
    name: foundShared
    iterator: 'if (.namespace // "") == "" or (.name // "") == "" or (.kind // "") != "" or (.apiVersion // "") != "" or (.plural // "") != "" or ([ (.found // empty), (.foundShared // empty) ] | map(if type == "array" then .[] else empty end) | length) > 0 then [] else [ { go: true } ] end'
  path: /apis/composition.krateo.io
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: fbVersionsError
  {{/* In an iterated stage the response is the item itself, not under the stage's name (hence the // .). */}}
  filter: '[ ((.fbVersions // .) | .versions[]? | {version: .version}) ]'
- name: fbKinds
  dependsOn:
    name: fbVersions
    iterator: '(.fbVersions // []) | map(select((.version // "") | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")))'
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: fbKindsError
  filter: '(.fbKinds // .) as $r | [ $r.resources[]? | select((.name | test("/")) | not) | {plural: .name, kind: .kind, version: ($r.groupVersion | split("/")[1])} ]'
- name: fbFound
  dependsOn:
    name: fbKinds
    iterator: '{{ include "compositions.fallbackKinds" . }}'
  path: ${ "/apis/composition.krateo.io/" + .version + "/" + .plural }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: fbFoundError
  userAccessFilter:
    verb: list
    group: composition.krateo.io
    resourcesFrom: '[ (.fbKinds // []) | flatten | .[]? | objects | .plural ] | unique'
    namespaceFrom: .metadata.namespace
  filter: '(.extras.name // "") as $n | (.extras.namespace // "") as $ns | [ .fbFound.items[]? | select(.metadata.name == $n and .metadata.namespace == $ns) | del(.metadata.managedFields, .metadata.annotations["kubectl.kubernetes.io/last-applied-configuration"]) ]'
- name: fbFoundShared
  dependsOn:
    name: fbFound
    iterator: '{{ include "compositions.fallbackKinds" . }}'
  path: ${ "/apis/composition.krateo.io/" + .version + "/" + .plural }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: fbFoundSharedError
  userAccessFilter:
    verb: get
    group: composition.krateo.io
    resourcesFrom: '[ (.fbKinds // []) | flatten | .[]? | objects | .plural ] | unique'
    namespaceFrom: .metadata.namespace
    nameFrom: .metadata.name
  filter: '(.extras.name // "") as $n | (.extras.namespace // "") as $ns | [ .fbFoundShared.items[]? | select(.metadata.name == $n and .metadata.namespace == $ns) | del(.metadata.managedFields, .metadata.annotations["kubectl.kubernetes.io/last-applied-configuration"]) ]'
{{- end -}}
