{{/*
  marketplace.levelDefs: the TEST LEVEL of a blueprint, read from the published list (the blueprints index the catalog ConfigMap holds), never calculated.

  THE LIST. The list's entries are the tested versions: entries.<name>[0] carries version and digest (the digest is 64 hex, no "sha256:") and the annotations
  krateo.io/maturity (alpha | beta | stable), krateo.io/tested-on and krateo.io/tested-until (YYYY-MM-DD, the LAST day the test is valid). The page READS the end date; the 90 days are
  the publisher's rule and are never counted here. A version is tested only when its version AND its digest are the listed ones; a newer version is "not tested yet".
  KRATEO CERTIFIED. Only the catalogue entry's own `certified` field, as before, and never on a chart from an ADDED registry (its entry carries `registry`: a source an administrator added is never the platform's word). The annotation krateo.io/certified is never read, on no source: certification is a fact of the entry, not something a chart or a list writes about itself.
  Operators come from the same list with the same fields (the operator cards do not draw it yet).

  OLD LIST OR NEW. krateo.io/maturity alone does NOT tell them apart: a chart author has always been able to write it, and the catalogs in use carry it on their entries. What the publisher
  adds with the test is krateo.io/tested-on / krateo.io/tested-until, so an entry is LISTED (tested) when it carries a maturity AND a tested-on or tested-until key (a value that cannot be read
  still counts: the card then has no level). A list in which NO entry is listed is a list from before the levels: levelsLive is false and every reader behaves exactly as it did
  (the grid's footer says certified or approved, no level, nothing hidden). Once ONE entry is listed the list is the new one: an entry of it that is not listed is not
  listed (the grid leaves it out), an entry only the live index or a registry has is not in the list (a blueprint published from the Builder says Not approved yet, a registry chart
  Community, as before). A list that could not be read has no entries, so it is the old one: never "nothing is tested".

  DESCRIPTION. For a listed blueprint the description is the LIST entry's, never the package's (the package keeps the sentence it was built with; the list is corrected without a new package). Where the matched version is not the newest one the fetched catalog keeps only its version and digest: every other field (name, publish day, keywords) is then the list entry's own, which is that same package. levelPick lays the list entry's description over the matched entry, on the card, the entry page and everywhere the entry is read.

  A level that cannot be read does not refuse a card: an unknown maturity word or an unreadable date gives a card WITHOUT a level badge (the closed lists of the widget CRDs would
  refuse a value outside them, so the word is never passed on as it is).

  TODAY is the UTC day (jq's now, written %Y-%m-%d): a test valid until 24 Mar is still valid on 24 Mar and expired from 25 Mar 00:00 UTC. snowplow keeps a rendered answer with `now`
  as it was when it rendered it, so the change shows when the cached answer is renewed, not at the second. Tests set the day by a `def now: <seconds>;` before the program.
  Defs only, no single quote and no `#`.
*/}}
{{- define "marketplace.levelDefs" -}}
def levelDay($v): (($v // "") | tostring | gsub("^\\s+|\\s+$"; "")) | if test("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$") then . else "" end;
def levelToday: (now | strftime("%Y-%m-%d"));
def levelRead($e):
  ((($e.annotations // {}) | if type == "object" then . else {} end)) as $a
  | ((($a["krateo.io/maturity"] // "") | tostring | ascii_downcase | gsub("^\\s+|\\s+$"; ""))) as $m
  | levelDay($a["krateo.io/tested-on"]) as $on
  | levelDay($a["krateo.io/tested-until"]) as $until
  | ((($a | has("krateo.io/tested-on")) or ($a | has("krateo.io/tested-until")))) as $tested
  | { listed: ($m != "" and $tested),
      word: (if $m == "alpha" or $m == "beta" or $m == "stable" then $m else "" end),
      on: $on, until: $until,
      state: (if ($m == "" or ($tested | not)) then "none" elif $until == "" then "undated" elif $until >= levelToday then "valid" else "expired" end) };
def levelList($in): ((($in.catalog // {}) | if type == "object" then . else {} end).entries // {}) | if type == "object" then . else {} end;
def levelsLive($lst): any($lst | to_entries[]; ((.value | if type == "array" then (map(select(type == "object")) | first // {}) else {} end) | levelRead(.).listed));
def levelFirst: if type == "array" then (map(select(type == "object")) | first // null) else null end;
def levelPick($key; $versions; $lst; $live):
  (($lst[$key] // null) | levelFirst) as $L
  | if ($live | not) then { entry: ($versions | levelFirst), level: null }
    elif $L == null then { entry: ($versions | levelFirst), level: { listed: false } }
    elif (levelRead($L).listed | not) then { drop: true }
    else ([ $versions[]? | select(type == "object" and .version == $L.version and ((.digest // "") | tostring | sub("^sha256:"; "")) == (($L.digest // "") | tostring | sub("^sha256:"; ""))) ] | first) as $m
      | if $m == null then { entry: ($versions | levelFirst), level: { listed: false } }
        else { entry: ((if ($m.name // null) == null then $L else {} end) + $m + { annotations: ((($m.annotations // {})) + (($L.annotations // {}))) } + (if ((($L.description // "") | tostring) | length) > 0 then { description: $L.description } else {} end)), level: (levelRead($L) + { listed: true }) } end end;
def certifiedOf: (((.registry // "") == "") and (((.certified // "") | tostring) == "true"));
def levelWordKey($w): if $w == "alpha" then "app.marketplace.level.tested-alpha" elif $w == "beta" then "app.marketplace.level.tested-beta" elif $w == "stable" then "app.marketplace.level.tested-stable" else "" end;
def levelFootKey($w): if $w == "alpha" then "app.marketplace.level.foot-alpha" elif $w == "beta" then "app.marketplace.level.foot-beta" elif $w == "stable" then "app.marketplace.level.foot-stable" else "" end;
def levelDetailKey($w): if $w == "alpha" then "app.marketplace.level.detail-valid-alpha" elif $w == "beta" then "app.marketplace.level.detail-valid-beta" elif $w == "stable" then "app.marketplace.level.detail-valid-stable" else "app.marketplace.level.detail-valid" end;
def levelMeaning($w): if $w == "alpha" then " Installed and removed again in a test cluster." elif $w == "beta" then " Also created, used and deleted once on the real cloud or, if it uses no cloud, really used in a test cluster." elif $w == "stable" then " The beta test is repeated for every new version and every operator update, started by someone other than the author." else "" end;
def levelTok($d): if $d == "" then "" else "{date:" + $d + "}" end;
def levelFoot($lv; $named): if ($lv.listed // false) | not then { key: "", label: "", params: {} }
  elif $lv.state == "expired" then { key: "", label: "", params: {} }
  elif $lv.on == "" then { key: "", label: "", params: {} }
  elif $named and $lv.state == "valid" and $lv.word != "" then { key: levelFootKey($lv.word), label: ("Tested · " + $lv.word + " on " + $lv.on), params: { date: levelTok($lv.on) } }
  else { key: "app.marketplace.level.foot-tested", label: ("Tested on " + $lv.on), params: { date: levelTok($lv.on) } } end;
def levelBadge($certified; $approved; $lv; $ast; $own):
  (if ($lv.listed // false) then $lv else { listed: false } end) as $l
  | if $certified then { cert: "krateo", key: "app.marketplace.grid.cert-krateo", label: "Krateo certified", params: {}, color: "violet", foot: levelFoot($l; true) }
    elif $approved then { cert: "approved", key: "app.marketplace.grid.cert-approved", label: "Approved here", params: {}, color: "green", foot: levelFoot($l; true) }
    elif $l.listed and $l.state == "expired" then { cert: "expired", key: "app.marketplace.level.expired", label: ("Test expired on " + $l.until), params: { date: levelTok($l.until) }, color: "orange", foot: levelFoot($l; false) }
    elif $l.listed and $l.state == "valid" and $l.word != "" then { cert: "tested", key: levelWordKey($l.word), label: ("Tested · " + $l.word), params: {}, color: "slate", foot: levelFoot($l; false) }
    elif $l.listed then { cert: "tested", key: "", label: "", params: {}, color: "", foot: levelFoot($l; false) }
    elif ($ast == "denied" or $ast == "unknown") then { cert: "unknown", key: "", label: "", params: {}, color: "", foot: levelFoot($l; false) }
    elif $own then { cert: "notapproved", key: "app.marketplace.level.not-approved-yet", label: "Not approved yet", params: {}, color: "gray", foot: levelFoot($l; false) }
    else { cert: "community", key: "app.marketplace.grid.cert-community", label: "Community", params: {}, color: "gray", foot: levelFoot($l; false) } end;
{{- end -}}
