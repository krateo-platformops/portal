{{/* COPIED FROM helm/marketplace-page/templates/_required-components.tpl into the blueprint onboarding page, which reads the same prerequisites before the sandbox Run as the Marketplace entry page does (the same declarations, the same reads, the same words). Copied rather than referenced: a define lives in the chart that declares it. */}}
{{/*
  portal.marketplaceComponentDefs — checks the COMPONENT RANGES a chart declares (`krateo.io/requires-<component>: <range>`,
  charts PUBLISHING.md rule 21) against what is running, as the CALLER, from the one source every Helm install leaves and
  that needs no Secret and no installer object:

    Helm stamps each object it installs with the label `helm.sh/chart: <chart>-<version>`, and charts usually carry
    `app.kubernetes.io/name` and `app.kubernetes.io/version`. A component is a chart whose Deployments carry
    `app.kubernetes.io/name=<component>`. The caller lists Deployments with that selector (a userAccessFilter list, so only
    namespaces the caller may read are returned) and the version is read from `helm.sh/chart` (the part after the chart
    name), else from `app.kubernetes.io/version`.

  The four answers, per requirement:
    met          a Deployment of the component runs a version that satisfies the range
    notmet       the component is found but no version found satisfies the range (the versions found are listed)
    notfound     no Deployment the caller may read carries the component's name
    unreadable   the list failed or was refused, and nothing was found
    unparsed     the range is not one this reads (operators: >= > <= < = != , comma-separated)
  `requires-namespace` and `requires-provider` name OBJECTS and are read by _required-kinds.tpl, never here. A requirement named like `<x>-crd` is the range of the definitions an operator needs (the operator page reads it): not a component, left as declared. Any other `requires-<x>` is a
  component: an unknown name simply reads "not found here" (the vocabulary is the publishing rules', never this file's).

  requiredComponents      the iterator: [{component}] for each valid requirement of the newest entry (needs withLive).
  componentRows($reqs; $deps; $failed)   $reqs [{name, range, why}], $deps the Deployments listed, $failed true when the read failed.
  Defs only, no single quote and no `#`.
*/}}
{{- define "portal.marketplaceComponentDefs" -}}
{{- include "portal.marketplaceReqKeyDefs" . }}
def csv: tostring | sub("^v"; "") | (split("-")[0] // "") | split(".") | map(tonumber? // 0) | (. + [0, 0, 0])[0:3];
def cOne($v): (([ capture("^(?<op>>=|<=|!=|==|=|>|<)?\\s*(?<r>v?[0-9][0-9A-Za-z.+-]*)$") ] | first) // null) as $c
  | if $c == null then null
    else ($v | csv) as $a | ($c.r | csv) as $b | ($c.op // "=") as $op
      | (if $op == ">=" then $a >= $b elif $op == "<=" then $a <= $b elif $op == ">" then $a > $b elif $op == "<" then $a < $b elif $op == "!=" then $a != $b else $a == $b end) end;
def cSatisfies($v; $range): ($range | tostring | split(",") | map(gsub("^\\s+|\\s+$"; "")) | map(select(. != ""))) as $parts
  | ([ $parts[] | cOne($v) ]) as $r
  | if ($parts | length) == 0 or any($r[]; . == null) then null else all($r[]; .) end;
def helmVersion: (.metadata.labels // {}) as $l
  | (([ ($l["helm.sh/chart"] // "") | tostring | capture("-(?<v>v?[0-9]+\\.[0-9]+\\.[0-9]+[^ ]*)$").v ] | first) // "") as $fromChart
  | if $fromChart != "" then $fromChart else (($l["app.kubernetes.io/version"] // "") | tostring) end;
def requiredComponents:
  withLiveOne
  | ((.name // "") | tostring) as $id
  | (($id | split("~")[0]) // "") as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ]) end) as $vers
  | ($vers | sort_by(.version // "" | withLiveVer) | reverse | .[0] // {}) as $latest
  | [ (($latest.annotations // {}) | to_entries[]
       | select(componentKey(.key) and ((.key | endswith("-crd")) | not))
       | (.key | sub("^krateo.io/requires-"; "")) | select(test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) | { component: . }) ];
def componentRows($reqs; $deps; $failed):
  [ $reqs[] | . as $r
    | ([ ($deps // [])[] | objects | select(((.metadata.labels // {})["app.kubernetes.io/name"] // "") == $r.name) | helmVersion | select(. != "") ] | unique) as $found
    | ([ ($deps // [])[] | objects | select(((.metadata.labels // {})["app.kubernetes.io/name"] // "") == $r.name) ] | length) as $matches
    | ([ $found[] | cSatisfies(.; $r.range) ]) as $sat
    | (if any($sat[]; . == true) then "met"
       elif ($matches == 0 and $failed) then "unreadable"
       elif $matches == 0 then "notfound"
       elif ($found | length) > 0 and all($sat[]; . == null) then "unparsed"
       elif ($found | length) == 0 then "notfound"
       else "notmet" end) as $state
    | $r + { state: $state, found: $found } ];
{{- end -}}

{{/* Which krateo.io/requires-* keys name a COMPONENT (a chart): every one that is a valid chart name, is not a reason, and is neither a reserved word
     (crd, namespace, provider, target) nor its plural (a near miss, shown as "not understood", see _required-kinds.tpl). Defs only, no single quote and no `#`. */}}
{{- define "portal.marketplaceReqKeyDefs" -}}
def reservedWords: ["crd", "namespace", "provider", "target"];
def componentKey($k): ($k | test("^krateo\\.io/requires-[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) and (($k | test("-reason$")) | not)
  and (($k | sub("^krateo\\.io/requires-"; "")) as $x | ([ reservedWords[] | select($x == . or $x == . + "s") ] | length) == 0);
{{- end -}}
