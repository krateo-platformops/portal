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

  THE KIND THE LINK NAMES. A link into the page may carry `?apiVersion=<group/version>&kind=<Kind>`, or only what it knows: the
  `kind` alone, or the `plural` (with or without the apiVersion). They reach the RESTActions as extras, like every query param. The
  page then shows exactly the composition of that kind, whichever of the same name is outermost. `hintKind` is the kind the link
  means: its `kind`, else the kind of the row `crds` or `namedkind` carries for its `plural` (in the apiVersion's group when it names
  one); a plural no row knows is a kind nothing has, so it picks none. An apiVersion alone names no kind and the rule above applies, as
  it does to a link that carries no hint at all, so an old link or bookmark reads as it always did. A hint that matches no composition
  picks none: the page's not-found state, never another composition of that name. Several versions of one kind and name are the same
  object: the version the link names, else the last.

  Every stage that reads the rows (the apiresources and resources iterators, the final filter) begins with these defs, so
  they pick the same composition.
*/}}
{{- define "compositions.pickComposition" -}}
def hintKind: ((.kind // "") | select(. != "")) // (if (.plural // "") == "" then "" else ((.plural | tostring) as $p | (((.apiVersion // "") | split("/")[0]) // "") as $g | [ ((.crds | arrays | .[] | objects), (.namedkind | arrays | .[] | objects)) | select((.plural // "") == $p and (.kind // "") != "" and ($g == "" or (.group // "") == $g)) | .kind ] | (.[0] // "(no kind has this plural)")) end);
def compGrp($a): (($a // "") | split("/")[0]);
def verKey($a): (($a // "") | split("/") | (.[1] // "") | ltrimstr("v") | split("-") | map(tonumber? // 0));
def oneVersion($av): group_by([compGrp(.capi), .ckind]) | map(. as $g | (([ $g[] | select(.capi == $av) ] + [ ($g | sort_by(verKey(.capi)) | last) ]) | .[0]));
def pickComp($rows; $n; $ns; $av; $k):
  [ ($rows // [])[] | select(._cn == $n and ._cns == $ns) ] as $mine
  | ([ $mine[] | {capi: (._capi // ""), ckind: (._ckind // "")} ] | unique) as $comps0
  | (if ($k // "") != "" then [ $comps0[] | select(.ckind == $k and (($av // "") == "" or compGrp(.capi) == compGrp($av))) ] else $comps0 end | oneVersion($av // "")) as $comps
  | ([ $comps[] | . as $c
       | select(([ $mine[] | select(((compGrp(._capi) != compGrp($c.capi)) or (._ckind // "") != $c.ckind)
                                    and (._grp // "") == compGrp($c.capi) and ._name == $n and ._rns == $ns) ] | length) == 0) ]) as $outer
  | (if ($k // "") != "" then $comps elif ($outer | length) > 0 then $outer else $comps end) | sort_by(.capi + "/" + .ckind) | .[0];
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
  Of several versions of one kind the highest is chosen by its NUMBERS (v0-2-170 after v0-2-99), never by text.
  WHICH ROW THE PAGE SHOWS says nothing about where a write goes: both rows are the same object. The address of a write is
  compositions.writeTarget, below.
*/}}
{{- define "compositions.pickItem" -}}
def hintKind: ((.kind // "") | select(. != "")) // (if (.plural // "") == "" then "" else ((.plural | tostring) as $p | (((.apiVersion // "") | split("/")[0]) // "") as $g | [ ((.crds | arrays | .[] | objects), (.namedkind | arrays | .[] | objects)) | select((.plural // "") == $p and (.kind // "") != "" and ($g == "" or (.group // "") == $g)) | .kind ] | (.[0] // "(no kind has this plural)")) end);
def pickItem($rows; $av; $k):
  ($rows // []) as $mine
  | def grpOf($a): (($a // "") | split("/")[0]);
    def verKey($a): (($a // "") | split("/") | (.[1] // "") | ltrimstr("v") | split("-") | map(tonumber? // 0));
    def oneVer($rs; $want): ([ $rs[] | select(.av == $want) ]) as $e
      | if ($e | length) > 0 then $e else ($rs | sort_by(verKey(.av)) | (last // {}) | .av) as $l | [ $rs[] | select(.av == $l) ] end;
    def collapse($rs; $want): [ $rs | group_by([grpOf(.av), .k])[] | oneVer(.; $want)[] ];
  if ($k // "") != "" then collapse([ $mine[] | select(.k == $k and (($av // "") == "" or grpOf(.av) == grpOf($av))) ]; $av)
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

  Gated on ?extras name, namespace, apiVersion and a kind or a plural: without them the step makes no call. (A kind or a plural alone names
  no version to read, so it is resolved only among the kinds `crds` knows.)
*/}}
{{- define "compositions.namedKindStage" -}}
- name: namedkind
  dependsOn:
    name: crds
    iterator: '(.apiVersion // "") as $av | (.kind // "") as $k | (.plural // "") as $pl | if (.name // "") == "" or (.namespace // "") == "" or (($k != "" or $pl == "") and ($k | test("^[A-Za-z][A-Za-z0-9]*$") | not)) or ($k == "" and ($pl | test("^[a-z0-9]+$") | not)) or ($av | test("^composition\\.krateo\\.io/[a-z0-9]([-a-z0-9]*[a-z0-9])?$") | not) then [] else [ { version: ($av | split("/")[1]) } ] end'
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: namedkindError
  filter: '(.extras.kind // "") as $k | (.extras.plural // "") as $pl | (.extras.apiVersion // "") as $av | [ .namedkind.resources[]? | select((($k != "" and (.kind // "") == $k) or ($k == "" and $pl != "" and (.name // "") == $pl)) and ((.name // "") | test("/") | not)) | {plural: .name, version: ($av | split("/")[1]), kind: .kind, group: "composition.krateo.io", cdName: "", cdNamespace: "", target: ""} ]'
{{- end -}}

{{/* The kinds a stage may search: the definitions the caller may list, plus the one kind the link names. */}}
{{- define "compositions.searchKinds" -}}
[ ((.crds | arrays | .[] | objects), (.namedkind | arrays | .[] | objects)) ]
{{- end -}}

{{/* SHARING A SINGLE COMPOSITION. The detail pages find their composition with a `list` read (stage `found`);
     a person who holds `get` on it by name only is answered nothing by it, so the pages carry a twin stage, `foundShared`, under `get` by name, and
     read both.
       compositions.foundRows   the expression the pages read the found composition from
       compositions.foundLast   the stage a dependent stage waits on, so it runs after both reads */}}
{{- define "compositions.foundRows" -}}
([ (.found // empty), (.foundShared // empty) ] | map(if type == "array" then .[] else empty end) | reduce .[] as $r ({seen: {}, out: []}; ($r | tojson) as $k | if .seen[$k] then . else (.seen[$k] = true | .out += [$r]) end) | .out)
{{- end -}}
{{- define "compositions.foundLast" -}}foundShared{{- end -}}
{{/*
  compositions.writeTarget — THE VERSION A WRITE GOES THROUGH. A write never changes the version of a composition.

  core-provider stamps krateo.io/composition-version on every write with the version of the endpoint the request came through (a
  MutatingAdmissionPolicy: label = request.requestKind.version), and the controller of each version looks after the instances that
  carry ITS label (core-provider docs/design/composition-version-management.md, section 2). So a Pause, an edit or a retry sent through
  the version the page happened to read (the definition's, or the one in an old link) moves an instance that is still on another version:
  with a Manual upgrade policy, or while a move is running, a plain Pause would silently upgrade it. The version a page SHOWS is only the
  version it read; the address of a write is this one.

  writeVersion($label; $read; $served; $owner; $defs; $link), the first that holds:
    (a) the composition's own label, when that version is served for the kind: it was read at that version ($read), or the discovery document of
        that version names the kind ($served; the `labelserved` stage, which reads a version only when the label differs from the ones read);
    (b) the version the composition's own definition reports ($owner: its labels name the definition), else the one version the definitions of
        the kind report when they all agree ($defs has one);
    (c) the version the link names, when it was read;
    (d) the highest of the versions read, by their NUMBERS (v0-2-170 is after v0-2-99), never by text.
  A label that is not one path segment is never used (it is spliced into the discovery path).

  writeTarget($in) takes the whole input of a RESTAction that has the stages crds, found and labelserved (and the extras name, namespace,
  apiVersion, kind), picks the composition as pickItem does, and returns {group, kind, version, apiVersion, unknown}: apiVersion is the address of a write, `unknown` is true when the label names a version nothing read shows to be served BECAUSE the discovery read FAILED (labelservedError): the address is then a guess and the writes are off,
  and is the picked object's own apiVersion when nothing above decides. Needs pickItem in the same program.
*/}}
{{- define "compositions.writeTarget" -}}
def wvOf($av): (($av // "") | split("/") | if length > 1 then .[1] else "" end);
def wvGrp($av): (($av // "") | split("/") | .[0]);
def wvKey($v): (($v // "") | ltrimstr("v") | split("-") | map(tonumber? // 0));
def wvSegment($v): (($v // "") | tostring | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"));
def writeVersion($label; $read; $served; $owner; $defs; $link):
  (($read + $defs) | unique) as $known
  | if ($label // "") != "" and wvSegment($label) and ((($read | index($label)) != null) or (($served | index($label)) != null)) then $label
    elif ($owner // "") != "" then $owner
    elif ($defs | length) == 1 then $defs[0]
    elif ($link // "") != "" and (($known | index($link)) != null) then $link
    else (($known | sort_by(wvKey(.)) | last) // "") end;
def writeTarget($in):
  ($in.name // "") as $n | ($in.namespace // "") as $ns
  | ([ ($in | {{ include "compositions.foundRows" . }})[]? | select((try (.metadata.name == $n and .metadata.namespace == $ns) catch false)) ]) as $mine
  | (pickItem([ $mine[] | {av: (.apiVersion // ""), k: (.kind // ""), n: .metadata.name, ns: .metadata.namespace, paths: [ (.status.managed // [])[]? | .path? | strings ], v: .} ];
              ($in.apiVersion // ""); ($in | hintKind)) | map(.v)[0] // {}) as $d
  | wvGrp($d.apiVersion) as $g
  | ($d.kind // "") as $k
  | ([ $mine[] | select((.kind // "") == $k and wvGrp(.apiVersion) == $g) | wvOf(.apiVersion) ] | unique) as $read
  | ((($d.metadata.labels // {})["krateo.io/composition-version"] // "") | tostring) as $label
  | ([ ($in.labelserved | arrays | .[] | objects) | select((.kind // "") == $k) | .servedVersion ] | unique) as $served
  | ([ (($in.crds | arrays | .[]), ($in.namedkind | arrays | .[])) | objects | select((try (.group == $g and .kind == $k) catch false)) ]) as $defRows
  | ((($d.metadata.labels // {})["krateo.io/composition-definition-name"] // "") | tostring) as $cdn
  | ((($d.metadata.labels // {})["krateo.io/composition-definition-namespace"] // "") | tostring) as $cdns
  | ([ $defRows[] | select($cdn != "" and (.cdName // "") == $cdn and (.cdNamespace // "") == $cdns) | .version ] | first // "") as $owner
  | ($defRows | map(.version) | unique) as $defs
  | writeVersion($label; $read; $served; $owner; $defs; wvOf($in.apiVersion)) as $wv
  | (((($in.labelservedError // null) | (. != null and . != [] and . != "")) and $label != "" and wvSegment($label)
      and (($read | index($label)) == null) and (($served | index($label)) == null))) as $unknown
  | { group: $g, kind: $k, version: $wv, apiVersion: (if $wv == "" or $g == "" then ($d.apiVersion // "") else ($g + "/" + $wv) end), unknown: $unknown };
{{- end -}}

{{/*
  compositions.labelServedStage — the discovery document of the version a composition's label names, read ONLY when it differs from every
  version the composition was read at (a composition on the version the page read needs no extra read). It answers "is that version served for
  this kind" for writeTarget. One read per distinct label version; with no name and namespace in the extras there is no call. Needs the
  stages `found` and `foundShared` (compositions.foundLast). The consumer reads (.labelserved | arrays | .[] | objects) as rows {servedVersion, kind}.
*/}}
{{- define "compositions.labelServedStage" -}}
- name: labelserved
  dependsOn:
    name: {{ include "compositions.foundLast" . }}
    iterator: >-
      (.name // "") as $n | (.namespace // "") as $ns
      | if $n == "" or $ns == "" then [] else
          ([ {{ include "compositions.foundRows" . }}[]? | select((try (.metadata.name == $n and .metadata.namespace == $ns) catch false)) ]) as $mine
          | [ $mine[] | . as $it
              | ((($it.apiVersion // "") | split("/") | if length > 1 then .[1] else "" end)) as $rv
              | ((($it.metadata.labels // {})["krateo.io/composition-version"] // "") | tostring) as $l
              | select($l != "" and ($l | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"))
                       and ([ $mine[] | select((.kind // "") == ($it.kind // "") and ((.apiVersion // "") | split("/") | if length > 1 then .[1] else "" end) == $l) ] | length) == 0)
              | { version: $l } ] | unique
        end
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: labelservedError
  filter: '[ (.labelserved | objects) | (.groupVersion // "") as $gv | ((.resources // [])[]? | select(((.name // "") | test("/") | not)) | { servedVersion: ($gv | split("/") | .[1] // ""), kind: (.kind // "") }) ]'
{{- end -}}
