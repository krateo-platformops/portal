{{/* COPIED FROM helm/marketplace-page/templates/_installed.tpl so the blueprint page decides "this catalog entry is the chart this definition installs" by the SAME rule as the Marketplace's tiles and entry page (a define lives in the chart that declares it). */}}
{{/*
  portal.marketplaceInstalledDefs — whether a Marketplace chart is INSTALLED here, and as which
  CompositionDefinition. ONE rule for the catalog grid's tiles (restaction.blueprints-catalog) and the
  chart's detail page (marketplace-detail), so a tile and its page cannot disagree. They did: the tile
  joined by the chart's helm repo and the page by the CompositionDefinition's NAME, so acme-feedback
  (installed from oci://ghcr.io/krateo-blueprints/charts/acme-feedback) offered "Install" on its tile
  and "Configure" on its page (UX audit MKT-2), a chart installed under another name through the
  Install form's `name` was installed on the tile only, and a same-named chart from a foreign repo on
  the page only.

  CHART IDENTITY (decided 2026-11-25: "same name counts"). A CompositionDefinition is an install of
  catalog chart <name> when
    helm-repo  spec.chart.repo is <name> and spec.chart.url is the base of one of the entry's versions
               (a version's tarball URL with the file name dropped, or the live channel's base it
               carries as repoBase), trailing slashes ignored; or
    OCI        spec.chart.repo is empty, spec.chart.url is oci://…, and its last path segment, with a
               :tag or @digest dropped, is <name>.
  The CompositionDefinition's own name plays no part. With several, the first by namespace, then name.

  Input: the CompositionDefinitions projected as objects with name, ns, version, repo, url (more fields
  ride along). installedOf($name; $entries; $cds) returns the matching object, or null.
  $entries is the catalog entry's versions (the index's array for <name>), [] when it has none.
  kindHolder($name; $entries; $cds) returns the CompositionDefinition that already generates the SAME KIND as chart <name> from ANOTHER
  source, or null. core-provider names the kind after the chart (Kind = Pascalize(chart name), group composition.krateo.io, chart.go
  and chartfs/gvr.go), so two charts of one name from two registries are ONE cluster-wide kind whatever their definitions are called
  and in whichever namespace they sit. The definitions need `chart` (spec.chart.repo, else the last segment of an oci:// url) beside
  repo and url; only the ones the caller may list are seen. The first by namespace, then name.

  WHAT THE PLATFORM SERVES. A visible definition proves a clash only for the definitions the caller may list, and core-provider refuses
  nothing: with the same chart version the second becomes a follower (Ready, its instances checked against the FIRST chart's schema), with
  another version it adds a version to the existing CRD. So the page also asks the API's own discovery, which every signed-in person may
  read: GET /apis (is composition.krateo.io served, and its versions), then GET /apis/composition.krateo.io/<version> (the kinds). 
  servedDisc($groups; $kinds) -> { read, kinds } with the kinds as kindKey (lowercase letters and digits: Kind = Pascalize(chart name),
  so the chart name without its separators, lowercased, names it whatever the acronym casing). `read` is false when /apis, or a served
  version's document, could not be read: nothing is then known, and an absent group is NOT unread (a platform with no composition yet).
  kindVerdict($name; $entries; $cds; $disc) -> { state, holder }:
    taken      a visible definition of ANOTHER source already creates this chart's kind (kindHolder): a clash that is proven
    unchecked  discovery could not be read: nothing is known, and the damage would be silent
    inuse      the kind is served and no visible install of THIS source explains it: possibly installed where the person cannot see
    ok         everything else
  Emits defs only, with no jq `#` comment, so it also works in a folded (`>`) filter.
*/}}
{{- define "portal.marketplaceInstalledDefs" -}}
def installedChartName: tostring | sub("@[^/]*$"; "") | sub("/+$"; "") | split("/") | last | sub(":[^:/]*$"; "");
def installedBases: [ .[]? | objects | (.repoBase // ((.urls[0]? // "") | tostring | sub("/[^/]+$"; ""))) | tostring | sub("/+$"; "") | select(. != "") ] | unique;
def installedOf($name; $entries; $cds):
  (($entries // []) | installedBases) as $bases
  | [ ($cds // [])[] | objects
      | select( (((.repo // "") != "") and (.repo == $name) and (((.url // "") | tostring | sub("/+$"; "")) as $u | any($bases[]; . == $u)))
                or (((.repo // "") == "") and ((.url // "") | tostring | startswith("oci://")) and (((.url // "") | installedChartName) == $name)) ) ]
  | sort_by((.ns // ""), (.name // "")) | (.[0] // null);
def kindHolder($name; $entries; $cds):
  [ ($cds // [])[] | objects | select((.chart // "") == $name) | select(installedOf($name; $entries; [.]) == null) ]
  | sort_by((.ns // ""), (.name // "")) | (.[0] // null);
def kindKey: tostring | ascii_downcase | gsub("[^a-z0-9]"; "");
def servedDisc($groups; $kinds):
  (if ($groups | type) == "object" and (($groups.read // false) == true) then $groups else null end) as $g
  | ([ ($kinds // []) | if type == "array" then . else [.] end | flatten | .[] | objects ]) as $docs
  | if $g == null then { read: false, kinds: [] }
    else (($g.versions // [])) as $vs
      | ([ $docs[] | (.groupVersion // "") | split("/")[1]? | select(. != null) ] | unique) as $got
      | { read: (all($vs[]; . as $v | ($got | index($v)) != null)),
          kinds: ([ $docs[] | (.resources // [])[] | select((.name // "" | contains("/")) | not) | (.kind // "") | select(. != "") | kindKey ] | unique) } end;
def kindVerdict($name; $entries; $cds; $disc):
  kindHolder($name; $entries; $cds) as $h
  | if $h != null then { state: "taken", holder: $h }
    elif ($disc.read | not) then { state: "unchecked", holder: null }
    elif ((($disc.kinds | index($name | kindKey)) != null) and (installedOf($name; $entries; $cds) == null)) then { state: "inuse", holder: null }
    else { state: "ok", holder: null } end;
{{- end -}}
