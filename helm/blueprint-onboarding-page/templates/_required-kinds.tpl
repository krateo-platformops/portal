{{/* COPIED FROM helm/marketplace-page/templates/_required-kinds.tpl into the blueprint onboarding page, which reads the same prerequisites before the sandbox Run as the Marketplace entry page does (the same declarations, the same reads, the same words). Copied rather than referenced: a define lives in the chart that declares it. */}}
{{/*
  portal.marketplaceRequiredKinds — the two prerequisites that name an OBJECT, not a version:

    krateo.io/requires-namespace: a,b       each namespace must exist
    krateo.io/requires-provider: <plural>.<group>[,...]
                                            at least one object of that kind must be Ready (a status condition
                                            Ready=True), the kind named as `kubectl get` names it: plural, a dot, group

  Both are CHECKED AS THE CALLER, from reads a person's own access decides. No Secret is named or read.

    namespace   one access stage question (may the caller get that namespace: RBAC only, no call; it names the namespaces to read, from the
                catalog's declaration) and one GET of the namespace, its path guarded by portal.fetchableDefs (lint-ra-secrets). met = it answered; notfound = it did not AND the caller may
                get it (so it is truly absent); unchecked = it did not and the caller may not get it, or the review could
                not be read: a refused read and an absent namespace answer alike, so it is never called missing then
    provider    three chained reads, each iterating over the one before:
                  providerGroups   GET /apis/<group>                 who serves the group, and its preferred version
                  providerKinds    GET /apis/<group>/<version>       the kinds that version serves (plural -> Kind)
                  providers        GET /apis/<group>/<version>/<plural>   the whole list, as the caller (no limit: snowplow drops a list's continue token, so a cut list could not be told from a whole one)
                states: met (at least one object is Ready), notmet (objects exist, none is Ready), notfound (no
                server serves the kind), unchecked (the kind is served but the caller's own list was refused or failed: it CANNOT BE CHECKED WITH
                THIS ACCESS, which is never reported as missing). The group and kinds reads can FAIL too (a 5xx, a timeout, a refusal): a read that
                failed for any reason but "not found" never says notfound, it says unchecked. Their errors carry no name, so one failed read makes
                every kind it could not tell about unchecked, never missing (the same for a CRD: crdRows).
  The group read needs no permission beyond signing in; the object list is the only read access decides.

  A name that is not a valid namespace or provider is dropped (it is spliced into a path). Defs only, no single quote and no `#`.
  Needs withLive (portal.catalogLiveDefs) and withLiveVer.

  A declaration this page does not understand is SHOWN, never dropped (a dropped name looks like a requirement that was met): notUnderstood gives one
  row per key or element, saying the word as the author wrote it; a near miss (case, separator or plural variant of a reserved word) names the word it
  likely meant, and the row counts as could-not-be-checked.

  kindRows($nsNames; $nsFound; $nsAccess; $provs; $groups; $kinds; $lists; $provErr)  one row per requirement ($provErr: the errors of the group and kinds reads, [.providerGroupsError, .providerKindsError]):
      { name, state, found, labelKey, labelParams, text }
*/}}
{{- define "portal.marketplaceRequiredKinds" -}}
{{- include "portal.marketplaceReqKeyDefs" . }}
def latestAnn: withLiveOne
  | ((.name // "") | tostring) as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$n]) // ((.operators // {}).entries[$n]) // [] | [ .[] | objects ]) end) as $vers
  | (($vers | sort_by(.version // "" | withLiveVer) | reverse | .[0] // {}).annotations // {});
def csvOf($k): [ ((latestAnn[$k] // "") | tostring | split(",") | .[] | gsub("^\\s+|\\s+$"; "") | select(. != "")) ];
def kindName: test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)+$");
def nsName: test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$");
def provSpecs: [ csvOf("krateo.io/requires-provider")[] | select(kindName) | { plural: split(".")[0], group: (split(".")[1:] | join(".")) } ];
def crdNames: [ csvOf("krateo.io/requires-crd")[] | select(kindName) ];
def reqReason($k): ((latestAnn[$k + "-reason"] // "") | tostring);
def nearReserved($x): ($x | ascii_downcase | gsub("_"; "-")) as $n | ([ reservedWords[] | select($n == . or $n == . + "s") ] | first);
def notUnderstood:
  . as $in | latestAnn as $A
  | [ $A | to_entries[] | select((.key | test("^krateo\\.io/requires[-_]"; "i")) and ((.key | test("[-_]reason$"; "i")) | not))
      | .key as $k | ($k | sub("^krateo\\.io/requires[-_]"; ""; "i")) as $x
      | select((componentKey($k) or $k == "krateo.io/requires-crd" or $k == "krateo.io/requires-namespace" or $k == "krateo.io/requires-provider") | not)
      | (if ($k | startswith("krateo.io/requires-")) and ([ reservedWords[] | select($x == .) ] | length) > 0 then null else nearReserved($x) end) as $near
      | { word: ($k | sub("^krateo\\.io/"; "")), near: $near } ]
  | map(. as $w | { name: $w.word, state: (if $w.near == null then "notunderstood" else "didyoumean" end), found: (if $w.near == null then "" else ("requires-" + $w.near) end),
                    labelKey: (if $w.near == null then "app.marketplace.detail.row-notunderstood" else "app.marketplace.detail.row-didyoumean" end),
                    labelParams: { hint: (if $w.near == null then "" else ("requires-" + $w.near) end) },
                    text: (if $w.near == null then "not understood" else ("not understood: did you mean requires-" + $w.near + "?") end), why: "" })
  + [ ($in | csvOf("krateo.io/requires-namespace"))[] | select(nsName | not) | { name: ("Namespace " + .), state: "notunderstood", found: "", labelKey: "app.marketplace.detail.row-notunderstood", labelParams: { hint: "" }, text: "not understood", why: "" } ]
  + [ ($in | csvOf("krateo.io/requires-provider"))[] | select(kindName | not) | { name: ("Provider " + .), state: "notunderstood", found: "", labelKey: "app.marketplace.detail.row-notunderstood", labelParams: { hint: "" }, text: "not understood", why: "" } ]
  + [ ($in | csvOf("krateo.io/requires-crd"))[] | select(kindName | not) | { name: ("CRD " + .), state: "notunderstood", found: "", labelKey: "app.marketplace.detail.row-notunderstood", labelParams: { hint: "" }, text: "not understood", why: "" } ];
def requiredNamespaces: [ csvOf("krateo.io/requires-namespace")[] | select(nsName) | { ns: . } ];
def requiredProviderGroups: [ provSpecs[] | { group: .group } ] | unique;
def docs($x): [ ($x // []) | if type == "array" then . else [.] end | flatten | .[] | objects ];
def requiredProviderVersions: . as $d
  | ([ docs($d.providerGroups)[] | select((.preferredVersion.version // "") != "") | { group: (.name // ""), version: .preferredVersion.version } ]) as $gv
  | [ provSpecs[] | . as $p | ([ $gv[] | select(.group == $p.group) ] | first) | select(. != null) | { group: .group, version: .version } ] | unique;
def requiredProviderLists: . as $d
  | ([ docs($d.providerKinds)[] | { gv: (.groupVersion // ""), names: [ (.resources // [])[] | select((.name | contains("/")) | not) | .name ] } ]) as $served
  | [ provSpecs[] | . as $p | ([ $served[] | select((.gv | startswith($p.group + "/")) and (.names | index($p.plural) != null)) ] | first) | select(. != null) | { group: $p.group, version: (.gv | split("/")[1]), plural: $p.plural } ] | unique;
def readFailedBeyondNotFound: [ [.] | flatten[] | select(. != null and . != "" and . != []) | (if type == "object" then ((((.code // 0) | tonumber?) // 0) == 404 or ((.reason // "") | tostring) == "NotFound" or ((.message // .error // "") | tostring | test("not found|\\b404\\b|could not find the requested resource|no matches for"; "i"))) else (tostring | test("not found|\\b404\\b|could not find the requested resource|no matches for"; "i")) end) ] | any(. == false);
def crdRows($names; $found; $err): ($err | readFailedBeyondNotFound) as $unsure
  | [ $names[] | . as $c | (($found | index($c)) != null) as $ok
      | { name: ("CRD " + $c), state: (if $ok then "found" elif $unsure then "unchecked" else "missing" end) } ];
def kindRows($nsNames; $nsFound; $nsAccess; $provs; $groups; $kinds; $lists; $provErr):
  reqReason("krateo.io/requires-namespace") as $nsWhy | reqReason("krateo.io/requires-provider") as $provWhy | notUnderstood as $bad
  | [ $nsNames[] | . as $n | (($nsFound | index($n)) != null) as $ok
    | ([ $nsAccess[] | select((.name // "") == $n) | .allowed == true ] | any) as $mayGet
    | (if $ok then "met" elif $mayGet then "notfound" else "unchecked" end) as $state
    | { name: ("Namespace " + $n), state: $state, found: "", why: $nsWhy,
        labelKey: ({ met: "app.marketplace.detail.row-found", notfound: "app.marketplace.detail.row-crd-missing", unchecked: "app.marketplace.detail.row-unchecked" }[$state]), labelParams: {},
        text: ({ met: "found", notfound: "not found here", unchecked: "can not be checked with your access" }[$state]) } ]
  + [ $provs[] | . as $p
      | ([ $kinds[] | select((.groupVersion // "") | startswith($p.group + "/")) | select(any((.resources // [])[]; .name == $p.plural)) ] | first) as $k
      | (if $k == null then null else ([ $k.resources[] | select(.name == $p.plural) ] | first | .kind) end) as $kind
      | (if $kind == null then null else ([ $lists[] | select((.apiVersion // "") == $k.groupVersion and (((.kind // "") | ascii_downcase) as $lk | ($lk == (($p.plural + "list") | ascii_downcase) or $lk == (($kind + "list") | ascii_downcase)))) ] | first) end) as $list
      | (if $list == null then 0 else ([ ($list.items // [])[] | select(any(.status.conditions[]?; .type == "Ready" and .status == "True")) ] | length) end) as $ready
      | (if $kind == null then (if ($provErr | readFailedBeyondNotFound) then "unchecked" else "notfound" end)
         elif $list == null then "unchecked"
         elif $ready > 0 then "met"
         else "notmet" end) as $state
      {{/* A list that was read and holds no object at all is not "found, none Ready": nothing was found. Still not met; the row says so in its own words. */}}
      | (($state == "notmet") and ($list != null) and ((($list.items // []) | length) == 0)) as $none
      | { name: ("Provider " + $p.plural + "." + $p.group), state: $state, why: $provWhy, found: (if $state == "met" then ($ready | tostring) + " ready" else "" end),
          labelKey: (if $none then "app.marketplace.detail.row-none-set-up" else ({ met: "app.marketplace.detail.row-ready", notmet: "app.marketplace.detail.row-notready", notfound: "app.marketplace.detail.row-crd-missing", unchecked: "app.marketplace.detail.row-unchecked" }[$state]) end),
          labelParams: { count: $ready },
          text: ({ met: (($ready | tostring) + " ready"), notmet: (if $none then "installed, but nothing is set up yet" else "found, none Ready" end), notfound: "not found here", unchecked: "can not be checked with your access" }[$state]) } ]
  + $bad;
{{- end -}}

{{/* The four steps, shared by the entry page and the install form (the prerequisites are read once, one way). $dependsOn is the step they wait for. */}}
{{- define "portal.marketplaceRequiredKindsSteps" -}}
{{- $dep := .dependsOn -}}
- name: reqNamespaceAccess
  dependsOn:
    name: {{ $dep }}
    iterator: >-
      {{- include "marketplace.catalogDefs" .ctx | nindent 6 }}
      {{- include "portal.marketplaceRequiredKinds" .ctx | nindent 6 }}
      requiredNamespaces
  continueOnError: true
  errorKey: reqNamespaceAccessError
  access:
    verb: get
    group: ""
    resource: namespaces
    name: ${ .ns }
- name: reqNamespaces
  dependsOn:
    name: reqNamespaceAccess
    iterator: >-
      {{- include "portal.fetchableDefs" .ctx | nindent 6 }}
      [ ((.reqNamespaceAccess // []) | if type == "array" then . else [.] end | flatten | .[] | objects | ((.name // "") | tostring) | select(. != "") | { path: ("/api/v1/namespaces/" + .) } | (.path | fetchableTarget))]
  path: ${ {{ include "portal.targetPath" .ctx }} }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: reqNamespacesError
- name: providerGroups
  dependsOn:
    name: {{ $dep }}
    iterator: >-
      {{- include "marketplace.catalogDefs" .ctx | nindent 6 }}
      {{- include "portal.marketplaceRequiredKinds" .ctx | nindent 6 }}
      requiredProviderGroups
  path: ${ "/apis/" + .group }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: providerGroupsError
- name: providerKinds
  dependsOn:
    name: providerGroups
    iterator: >-
      {{- include "marketplace.catalogDefs" .ctx | nindent 6 }}
      {{- include "portal.marketplaceRequiredKinds" .ctx | nindent 6 }}
      requiredProviderVersions
  path: ${ "/apis/" + .group + "/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: providerKindsError
- name: providers
  dependsOn:
    name: providerKinds
    iterator: >-
      {{- include "marketplace.catalogDefs" .ctx | nindent 6 }}
      {{- include "portal.marketplaceRequiredKinds" .ctx | nindent 6 }}
      requiredProviderLists
  path: ${ "/apis/" + .group + "/" + .version + "/" + .plural }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: providersError
{{- end -}}
