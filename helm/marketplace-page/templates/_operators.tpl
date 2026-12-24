{{/*
  marketplace.operatorDefs — what makes a catalog entry an OPERATOR in the Marketplace's Operators section, and what it says about itself.
  EVERY annotation name this section reads is in THIS define and nowhere else, so a rename is one line:

    krateo.io/kind: operator            the chart is an operator a platform team installs once (the index also holds CRD packs, status
                                        pages and collectors; those carry no mark and stay out)
    krateo.io/manages                   what the operator manages: ids separated by commas, the same ids as runs-on (aws, azure, google-cloud,
                                        ovhcloud, openstack, github, any-cluster); no value counts in no filter, an unknown id is kept
                                        (managesUnknown) and shown as not understood, never dropped
    krateo.io/runs-on                   where a BLUEPRINT's result runs: the same ids as manages, read into the same cloud filter and the same
                                        labels (cloudsOf); missing or unknown ids show nothing and are never guessed
    krateo.io/display-name              the readable title, one line of plain text, 60 characters at most (longer: shown cut with an ellipsis), for every chart;
                                        without it the chart's name. Not the namespace annotation of the same name.
    krateo.io/provides-component        the component names blueprints require it by (`krateo.io/requires-<name>`), several separated by commas,
                                        matched by plain equality; absent: no match, no line, no link (nothing is derived from the chart's name)
    krateo.io/requires-<name>-crd       the range of definitions it needs (read by the detail page, not here)
    krateo.io/definitions-chart         the name of its definitions chart (kind definitions: never an entry of its own)
    krateo.io/definitions-version       the version a definition in the cluster carries (read by the detail page, not here)
    krateo.io/install-namespace         the one namespace the operator is always installed in: a lowercase DNS label (at most 63 characters); anything else counts as missing
                                        (the page tells an administrator it was not valid) and nothing is guessed

  neededByMap($raw)   {<component>: [{name, version}]}: the outcome blueprints whose newest entry declares `krateo.io/requires-<component>`
                      (the keys marketplaceReqKeyDefs calls components: not -crd, -crds, -reason or a reserved word).
  Needs portal.marketplaceReqKeyDefs. Defs only, no single quote and no `#`.
*/}}
{{- define "marketplace.operatorDefs" -}}
def annOperatorKind: "krateo.io/kind";
def annOperatorValue: "operator";
def annManages: "krateo.io/manages";
def annProvides: "krateo.io/provides-component";
def annDisplayName: "krateo.io/display-name";
def displayName: (((.annotations // {})[annDisplayName] // "") | tostring | split("\n")[0] // "" | gsub("^\\s+|\\s+$"; "") | if length > 60 then .[0:59] + "…" else . end);
def annInstallNs: "krateo.io/install-namespace";
def installNsOf: (((.annotations // {})[annInstallNs] // "") | tostring | gsub("^\\s+|\\s+$"; "")) as $r | { raw: $r, name: (if ($r | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) and ($r | length) <= 63 then $r else "" end) };
def isOperator: ((.annotations // {})[annOperatorKind] // "") == annOperatorValue;
def csvIds($v): ($v | tostring | split(",") | map(gsub("^\\s+|\\s+$"; "") | ascii_downcase) | map(select(. != "")) | reduce .[] as $i ([]; if any(.[]; . == $i) then . else . + [$i] end));
def managesTable: { "google-cloud": "Google Cloud", "aws": "AWS", "azure": "Microsoft Azure", "ovhcloud": "OVHcloud", "openstack": "OpenStack", "github": "GitHub", "any-cluster": "Any cluster" };
def managesKeys: { "google-cloud": "app.marketplace.where.google-cloud", "aws": "app.marketplace.where.aws", "azure": "app.marketplace.where.azure", "ovhcloud": "app.marketplace.where.ovhcloud", "openstack": "app.marketplace.where.openstack", "github": "app.marketplace.where.github", "any-cluster": "app.marketplace.where.any-cluster" };
def operatorManagesAll: csvIds((.annotations // {})[annManages] // "");
def operatorManages: [ operatorManagesAll[] | select(managesTable[.] != null) ];
def operatorManagesUnknown: [ operatorManagesAll[] | select(managesTable[.] == null) ];
def annRunsOn: "krateo.io/runs-on";
def blueprintRunsOn: csvIds((.annotations // {})[annRunsOn] // "") | map(select(managesTable[.] != null));
def cloudsOf: if (.source == "operator" and isOperator) then operatorManages else blueprintRunsOn end;
def cloudNames($ids): ([ $ids[] | select(. != "any-cluster") | managesTable[.] ] | if length == 0 then "none" else join(", ") end);
def cloudAny($ids): (if any($ids[]; . == "any-cluster") then "true" else "false" end);
def operatorProvides: csvIds((.annotations // {})[annProvides] // "");
def neededByMap($raw): reduce ($raw[] | select(.source == "blueprint" and (((.annotations // {})["krateo.io/kind"] // "") == "outcome"))
      | . as $b | (($b.annotations // {}) | keys[] | select(componentKey(.)) | select((endswith("-crd")) | not) | sub("^krateo\\.io/requires-"; "")) as $c
      | { c: $c, b: { name: $b.name, version: ($b.version // "") } }) as $x ({}; .[$x.c] = ((.[$x.c] // []) + [$x.b]));
{{- end -}}

{{/*
  marketplace.crdGroupDefs — the CustomResourceDefinitions a page needs, ONE ROW PER SOURCE instead of one row per kind.
  A CRD belongs to the source whose operator declares it: the newest entry of an operator lists the CRDs it needs (krateo.io/requires-crd) and the
  chart that provides them (krateo.io/definitions-chart, its first name). A CRD no operator of the catalog declares belongs to no source and
  is grouped with the others of its kind under "no source": nothing is guessed from a name.

    crdGroups($rows; $operators)   $rows: crdRows (name "CRD <name>", state found|missing|unchecked); $operators: the operators index ({entries}).
      -> [{ pack, count, missing, state, names, installId }], the sources first by name, "no source" (pack "") last.
         state: found (every kind), missing (none found), partial (some found), unchecked (any kind that could not be read, which wins).
         installId: the catalog entry of the definitions chart when the catalog has one (a "Install the definitions" button needs it), else "".
  Needs marketplace.catalogDefs (withLiveVer) and marketplace.operatorDefs (csvIds, isOperator). Defs only, no single quote and no `#`.
*/}}
{{- define "marketplace.crdGroupDefs" -}}
def latestOf: ([ .[] | objects ] | sort_by(.version // "" | withLiveVer) | reverse | (.[0] // {}));
def crdGroups($rows; $ops):
  ([ ($ops.entries // {}) | to_entries[] | (.value | latestOf) as $o | select($o | isOperator)
     | ((($o.annotations // {})["krateo.io/definitions-chart"] // "") | tostring | (split(",")[0] // "") | gsub("^\\s+|\\s+$"; "")) as $pack
     | select($pack != "")
     | { pack: $pack, crds: csvIds(($o.annotations // {})["krateo.io/requires-crd"] // "") } ]) as $src
  | ([ ($ops.entries // {}) | to_entries[] | select(((.value | latestOf | .annotations // {})["krateo.io/kind"] // "") == "definitions") | (.key | split("~")[0]) ]) as $defsIds
  | [ $rows[] | (.name | sub("^CRD "; "")) as $c
      | ([ $src[] | select(any(.crds[]; . == ($c | ascii_downcase))) ] | first // null) as $s
      | { c: $c, state: .state, pack: ($s.pack // "") } ]
  | group_by(.pack)
  | map(. as $g | ($g | map(.c)) as $cs | ([ $cs[] | split(".")[1:] | join(".") ] | unique) as $groups
        | { pack: $g[0].pack, count: ($g | length), missing: ([ $g[] | select(.state == "missing") ] | length),
            state: (if any($g[]; .state == "unchecked") then "unchecked"
                    elif all($g[]; .state == "found") then "found"
                    elif all($g[]; .state == "missing") then "missing" else "partial" end),
            names: (if ($groups | length) == 1 then (([ $cs[] | split(".")[0] ] | join(", ")) + " (" + $groups[0] + ")") else ($cs | join(", ")) end),
            installId: (if $g[0].pack != "" and (($defsIds | index($g[0].pack)) != null) then $g[0].pack else "" end) })
  | sort_by(.pack == "", .pack);
{{- end -}}
