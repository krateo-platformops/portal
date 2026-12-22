{{/* COPIED FROM helm/portal/templates/_composition-pick.tpl so this chart can include its define (a define lives in the chart that declares it; the dashboard's first-composition card and the compositions page share it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  compositions.pickComposition — the jq defs that choose WHICH composition a page of `?extras` name/namespace means.

  The route is /compositions/{namespace}/{name}: it carries no group or kind, and two compositions of different kinds
  may share a name in one namespace (a composition that creates another of the same name: a SelfserviceKrateo `redi` and
  the Vcluster `redi` it manages). `found` lists every composition of that name and namespace across ALL composition
  kinds, and each of its rows carries the composition it belongs to (_capi apiVersion, _ckind kind). Without a choice the
  rows of both merged: their managed children were fetched and counted together under one name.

  pickComp($rows; $n; $ns) is the one composition the page shows: of the compositions with that name and namespace, the
  OUTERMOST one (not a managed child of another of them: a row of the other whose group, version, name and namespace are
  this composition's), then the first by apiVersion and kind so the choice is the same on every call. `null` when there are
  no rows. mineOf returns that composition's managed rows (never its _meta row). `found` also emits ONE _meta row per matching composition, carrying its trimmed status (_st) so a composition with no managed entries yet (just created, or managed=[]) is still picked and its rollout can be read; metaOf returns it. A row with no _capi/_ckind (nothing else to tell them apart by) belongs to
  one anonymous composition, so a single composition reads as it always did.

  THE KIND THE LINK NAMES. A link into the page may carry `?apiVersion=<group/version>&kind=<Kind>` (they reach the
  RESTActions as extras, like every query param): the page then shows exactly that composition, whichever of the same
  name is outermost. Both must be present to count; with either missing the rule above applies, so a link or bookmark
  that carries no kind reads as it always did. A kind that matches no composition picks none: the page's not-found state,
  never another composition of that name.

  Every stage that reads the rows (the apiresources and resources iterators, the final filter) begins with these defs, so
  they pick the same composition.
*/}}
{{- define "compositions.pickComposition" -}}
def compGrp($a): (($a // "") | split("/")[0]);
def oneVersion($av): group_by([compGrp(.capi), .ckind]) | map(. as $g | (([ $g[] | select(.capi == $av) ] + [ ($g | sort_by(.capi) | last) ]) | .[0]));
def pickComp($rows; $n; $ns; $av; $k):
  [ ($rows // [])[] | select(._cn == $n and ._cns == $ns) ] as $mine
  | ([ $mine[] | {capi: (._capi // ""), ckind: (._ckind // "")} ] | unique) as $comps0
  | (if ($av // "") != "" and ($k // "") != "" then [ $comps0[] | select(compGrp(.capi) == compGrp($av) and .ckind == $k) ] else $comps0 end | oneVersion($av // "")) as $comps
  | ([ $comps[] | . as $c
       | select(([ $mine[] | select(((compGrp(._capi) != compGrp($c.capi)) or (._ckind // "") != $c.ckind)
                                    and (._grp // "") == compGrp($c.capi) and ._name == $n and ._rns == $ns) ] | length) == 0) ]) as $outer
  | (if ($av // "") != "" and ($k // "") != "" then $comps elif ($outer | length) > 0 then $outer else $comps end) | sort_by(.capi + "/" + .ckind) | .[0];
def mineOf($rows; $n; $ns; $av; $k):
  pickComp($rows; $n; $ns; $av; $k) as $c
  | if $c == null then [] else [ ($rows // [])[] | select(._cn == $n and ._cns == $ns and (._capi // "") == $c.capi and (._ckind // "") == $c.ckind and ((._meta // false) | not)) ] end;
def metaOf($rows; $n; $ns; $av; $k):
  pickComp($rows; $n; $ns; $av; $k) as $c
  | if $c == null then null else ([ ($rows // [])[] | select((._meta // false) and ._cn == $n and ._cns == $ns and (._capi // "") == $c.capi and (._ckind // "") == $c.ckind) ] | .[0]) end;
{{- end -}}

{{/*
  compositions.pickItem — the same choice over the composition OBJECTS themselves, for the RESTActions that read the
  composition and not its managed rows (detail, edit definition, events). pickItem($rows; $av; $k) takes rows already
  normalised to {av, k, n, ns, paths, v}: the composition's apiVersion, kind, name, namespace, the paths of its
  status.managed entries, and the value to return. $rows are the compositions of ONE name and namespace.

  With both $av and $k: the rows of exactly that apiVersion and kind (none when there is no such composition).
  Without: the outermost one, then the first by apiVersion and kind, as pickComp. Always a list of at most one row.
*/}}
{{- define "compositions.pickItem" -}}
def pickItem($rows; $av; $k):
  ($rows // []) as $mine
  | def grpOf($a): (($a // "") | split("/")[0]);
    def oneVer($rs; $want): ([ $rs[] | select(.av == $want) ]) as $e
      | if ($e | length) > 0 then $e else ($rs | sort_by(.av) | (last // {}) | .av) as $l | [ $rs[] | select(.av == $l) ] end;
    def collapse($rs; $want): [ $rs | group_by([grpOf(.av), .k])[] | oneVer(.; $want)[] ];
  if ($av // "") != "" and ($k // "") != "" then collapse([ $mine[] | select(.k == $k and grpOf(.av) == grpOf($av)) ]; $av)
    else ([ $mine[] | . as $h
            | select(([ $mine[] | select(grpOf(.av) != grpOf($h.av) or .k != $h.k) | (.paths // [])[] | tostring | . as $s | split("/") as $p
                        | select(($p | length) >= 5 and $p[1] == "apis" and $p[2] == grpOf($h.av) and $p[-1] == $h.n
                                 and (($s | contains("/namespaces/") | not) or $p[-3] == $h.ns)) ] | length) == 0) ]) as $outer
         | collapse((if ($outer | length) > 0 then $outer else $mine end); "") | sort_by(.av + "/" + .k) | .[0:1] end;
{{- end -}}

{{/*
  compositions.namedKindStage — the step that learns the plural of the kind a link names, for a caller who cannot read its CompositionDefinition.

  The kinds a page can search come from the CompositionDefinitions the CALLER may list (`crds`). A tenant may read a composition of a
  kind whose definition lives in a namespace it cannot list (the Vcluster definition is in krateo-system; the tenant's Vcluster is in
  its own namespace), so that kind was never searched and the link's page said "Not found". Here the plural of exactly the kind the
  link names is read from the API's own discovery document (/apis/composition.krateo.io/<version>, which every authenticated caller may
  read), never from the URL: the version must be a composition.krateo.io one, the kind must be a Kind-shaped word, and only a plural
  discovery serves for that Kind is used. The composition itself is still read as before: a cluster list under the caller's own access
  filter, so the apiserver's RBAC decides what is visible. Nothing about the definition (name, namespace, blueprint, target) is learned
  here: the rows carry empty cdName/cdNamespace/target.

  Gated on ?extras name, namespace, apiVersion and kind: without them the step makes no call.
*/}}
{{- define "compositions.namedKindStage" -}}
- name: namedkind
  dependsOn:
    name: crds
    iterator: '(.apiVersion // "") as $av | (.kind // "") as $k | if (.name // "") == "" or (.namespace // "") == "" or ($k | test("^[A-Za-z][A-Za-z0-9]*$") | not) or ($av | test("^composition\\.krateo\\.io/[a-z0-9]([-a-z0-9]*[a-z0-9])?$") | not) then [] else [ { version: ($av | split("/")[1]) } ] end'
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: namedkindError
  filter: '(.extras.kind // "") as $k | (.extras.apiVersion // "") as $av | [ .namedkind.resources[]? | select((.kind // "") == $k and ((.name // "") | test("/") | not)) | {plural: .name, version: ($av | split("/")[1]), kind: .kind, group: "composition.krateo.io", cdName: "", cdNamespace: "", target: ""} ]'
{{- end -}}

{{/* The kinds a stage may search: the definitions the caller may list, plus the one kind the link names. */}}
{{- define "compositions.searchKinds" -}}
[ ((.crds | arrays | .[] | objects), (.namedkind | arrays | .[] | objects)) ]
{{- end -}}
