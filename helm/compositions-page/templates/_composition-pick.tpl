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
  no rows. mineOf returns that composition's rows. A row with no _capi/_ckind (nothing else to tell them apart by) belongs to
  one anonymous composition, so a single composition reads as it always did.

  Every stage that reads the rows (the apiresources and resources iterators, the final filter) begins with these defs, so
  they pick the same composition.
*/}}
{{- define "compositions.pickComposition" -}}
def pickComp($rows; $n; $ns):
  [ ($rows // [])[] | select(._cn == $n and ._cns == $ns) ] as $mine
  | ([ $mine[] | {capi: (._capi // ""), ckind: (._ckind // "")} ] | unique) as $comps
  | ([ $comps[] | . as $c
       | select(([ $mine[] | select(((._capi // "") != $c.capi or (._ckind // "") != $c.ckind)
                                    and ((._grp // "") + "/" + (._ver // "")) == $c.capi and ._name == $n and ._rns == $ns) ] | length) == 0) ]) as $outer
  | (if ($outer | length) > 0 then $outer else $comps end) | sort_by(.capi + "/" + .ckind) | .[0];
def mineOf($rows; $n; $ns):
  pickComp($rows; $n; $ns) as $c
  | [ ($rows // [])[] | select(._cn == $n and ._cns == $ns and (._capi // "") == $c.capi and (._ckind // "") == $c.ckind) ];
{{- end -}}
