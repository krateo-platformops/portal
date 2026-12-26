{{/* THE PREREQUISITES BEFORE RUN. A chart declares what it needs (krateo.io/requires-<component>, -crd, -namespace, -provider; charts PUBLISHING.md rule 21) on its
     catalog entry. The Marketplace entry page and the install form read that entry and check it as the CALLER; the sandbox step reads the same entry, by the registered
     name and the record's chart.version, and runs the same reads (the copied _required-*.tpl), so the three pages cannot disagree about what a chart needs.

     The onboarding RECORD carries no such annotations (the chart's annotations are known only at Register, from the render service's answer, and the record does not keep them),
     so the declaration is read from the catalog entry. When the catalog ConfigMap itself cannot be read (not found, or refused), the page says THAT (state "nocatalog", the name in the details), not "can't be checked here": the cause is a setting, not the chart. A chart with NO entry of that name and version (a chart not yet published to the Marketplace catalog, a version the catalog
     does not list) cannot be checked here, and the page SAYS so ("nocheck"); it never shows an empty list that reads as "none needed". An entry that declares nothing draws nothing.
     Only on the sandbox step with a record, and one read of the catalog per page view (no render call). No Secret is named or read. Never blocks Run. */}}
{{/* THE ONE PLACE THE DECLARATION IS READ: the record's `chart.requires` (compact JSON, the requires-* annotations without the krateo.io/ prefix, written with version and digest) when the record has it, otherwise the catalog entry. Nothing else on the page knows which. The record's value wins, so a chart not in the catalog is checkable once Register writes it. */}}
{{/* The defs the copied _required-*.tpl expect from the catalog reader: withLive returns the dict with .catalog holding ONLY the entries of the record's chart.version, so the "newest
     entry" those defs pick is exactly the registered one, and withLiveVer orders versions. It also sets .operators to an empty index: the copied defs fall back to the operators index of the Marketplace page, which this page does not read, so there is no request extra of that name to depend on (lint-extras-read). Defs only, no single quote and no `#`. */}}
{{- define "marketplace.catalogDefs" -}}
def withLiveVer: (tostring | sub("^v"; "") | (split("-")[0] // "") | split(".") | map(tonumber? // 0));
def withLive: ((((.record // {}) | .data // {})["chart.version"] // "") | tostring | sub("^v"; "")) as $v
  | ((try ((((.record // {}) | .data // {})["chart.requires"] // "") | tostring | fromjson) catch null) | if type == "object" then . else null end) as $rec
  | if $rec != null then
      .catalog = { entries: { ((((.name // "") | tostring | split("~")[0]) // "")): [ { version: $v, annotations: ($rec | with_entries(select((.value | type) == "string") | .key |= ("krateo.io/" + .))) } ] } }
    else
      .catalog = { entries: (((.prCatalog // {}) | if type == "object" then (.entries // {}) else {} end) | if type == "object" then . else {} end
        | with_entries(.value |= (if type == "array" then [ .[] | objects | select(((.version // "") | tostring | sub("^v"; "")) == $v) ] else [] end))) }
    end
  | .operators = {};
{{/* withLiveOne is what the copied _required-*.tpl call; here the record already names the one version, so withLive above is already the one-entry merge and the two are the same. */}}
def withLiveOne: withLive;
{{- end -}}
{{- define "blueprint-onboarding.prereqStages" }}
    {{/* The catalog index, once, as the caller, only for the sandbox step with a record. A failed read leaves the step empty and the page says "can't be checked here". */}}
    - name: prCatalog
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | select((($d.step // "") | tostring) == "sandbox" and ($d.record // null) != null) | { catalog: true } ]
      path: /api/v1/namespaces/{{ .Release.Namespace }}/configmaps/{{ .Values.catalogConfigMapName }}
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: prCatalogError
      filter: '(try (.prCatalog.data["blueprints-index.json"] | fromjson) catch null)'
    {{/* Namespaces, providers: the Marketplace's own steps, as the caller. */}}
    {{- include "portal.marketplaceRequiredKindsSteps" (dict "ctx" . "dependsOn" "prCatalog") | nindent 4 }}
    - name: crds
      dependsOn:
        name: prCatalog
        iterator: >-
          {{- include "marketplace.catalogDefs" . | nindent 10 }}
          {{- include "portal.marketplaceRequiredCrds" . | nindent 10 }}
          requiredCrds
      path: ${ "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/" + .crd }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: crdsError
    - name: components
      dependsOn:
        name: prCatalog
        iterator: >-
          {{- include "marketplace.catalogDefs" . | nindent 10 }}
          {{- include "portal.marketplaceComponentDefs" . | nindent 10 }}
          requiredComponents
      path: ${ "/apis/apps/v1/deployments?labelSelector=app.kubernetes.io%2Fname%3D" + .component }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: componentsError
      userAccessFilter:
        verb: list
        group: apps
        resource: deployments
        namespaceFrom: .metadata.namespace
{{- end }}
{{/* The answer, the same shape as the install form's `prereq` (state, count, tone, rows), or { state: "nocheck" } for a chart with no entry of this name and version, or null when the
     entry declares nothing. Defs only: it is spliced into the state filter after the copied defs, and reads the root dict. */}}
{{- define "blueprint-onboarding.prereqDefs" -}}
def prereqOf:
  . as $root
  | withLive as $w
  | ((((.name // "") | tostring) | split("~")[0]) // "") as $id
  | (if $id == "" then [] else [ (($w.catalog.entries[$id] // []) | .[]? | objects) ] end) as $vers
  | if (($root.step // "") | tostring) != "sandbox" or ($root.record // null) == null then null
    elif ($vers | length) == 0 and (($root.prCatalogError // null) | . != null and . != [] and . != "") then { state: "nocatalog", count: 0, tone: "warning", retry: false, rows: [], configMap: "{{ .Values.catalogConfigMapName }}" }
    elif ($vers | length) == 0 then { state: "nocheck", count: 0, tone: "info", retry: false, rows: [] }
    else
      ($vers[0].annotations // {}) as $ann
      | ([ $ann | to_entries[] | select(componentKey(.key))
           | { name: (.key | sub("^krateo.io/requires-"; "")), range: (.value | tostring), why: (($ann[.key + "-reason"] // "") | tostring) } ] | sort_by(.name)) as $reqs0
      | (($root.components // []) | if type == "array" then . else [.] end | map(if type == "object" and has("items") then .items else . end) | flatten | map(select(type == "object"))) as $deployments
      | ((($root.componentsError // null) | . != null and . != [] and . != "")) as $componentsFailed
      | (componentRows([ $reqs0[] | select((.name | endswith("-crd") | not)) ]; $deployments; $componentsFailed)) as $checked
      | ($reqs0 | map(. as $r | (([ $checked[] | select(.name == $r.name) ] | first) // ($r + { state: "declared", found: [] })))) as $reqs
      | crdNames as $crdNames
      | ([ (($root.crds // []) | if type == "array" then . else [.] end | flatten | .[] | objects
            | select(any(.status.conditions[]?; .type == "Established" and .status == "True")) | .metadata.name) ]) as $crdsFound
      | crdRows($crdNames; $crdsFound; $root.crdsError) as $crdRows
      | ([ (($root.reqNamespaces // []) | if type == "array" then . else [.] end | flatten | .[] | objects | .metadata.name // empty) ]) as $nsFound
      | (kindRows(csvOf("krateo.io/requires-namespace") | map(select(test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"))); $nsFound; docs($root.reqNamespaceAccess); provSpecs; docs($root.providerGroups); docs($root.providerKinds); docs($root.providers); [$root.providerGroupsError, $root.providerKindsError])) as $kindRows
      | ([ $reqs[] | { name: .name, need: .range, state: .state, found: (.found | join(", ")) } ]
         + [ $crdRows[] | { name: .name, need: "", state: ({ found: "crdfound", missing: "notfound", unchecked: "unchecked" }[.state]), found: "" } ]
         + [ $kindRows[] | { name: .name, need: "", state: .state, found: .found } ]) as $rows
      | ([ $rows[] | select(.state == "notmet") ] | length) as $pNotmet
      | ([ $rows[] | select(.state == "notfound") ] | length) as $pNotfound
      | ([ $rows[] | select(.state == "unreadable") ] | length) as $pUnread
      | ([ $rows[] | select(.state == "unchecked") ] | length) as $pUnchecked
      | ([ $rows[] | select(.state == "notunderstood" or .state == "didyoumean") ] | length) as $pNotUnderstood
      | ([ $rows[] | select(.state == "declared" or .state == "unparsed") ] | length) as $pDeclared
      | if ($rows | length) == 0 then null
        else (if $pNotmet > 0 then { state: "notmet", count: $pNotmet, tone: "warning" }
              elif $pNotfound > 0 then { state: "notfound", count: $pNotfound, tone: "warning" }
              elif $pNotUnderstood > 0 then { state: "notunderstood", count: $pNotUnderstood, tone: "info" }
              elif $pUnchecked > 0 then { state: "unchecked", count: $pUnchecked, tone: "info" }
              elif $pUnread > 0 then { state: "unreadable", count: $pUnread, tone: "info" }
              elif $pDeclared > 0 then { state: "declared", count: $pDeclared, tone: "info" }
              else { state: "allmet", count: 0, tone: "success" } end)
             + { retry: false,
                 rows: [ $rows[] | { name: (if .need == "" then .name else .name + " " + .need end), state: .state, found: .found,
                                     tone: ({ met: "green", crdfound: "green", notmet: "orange", notfound: "orange", unchecked: "gray", notunderstood: "gray", didyoumean: "gray" }[.state] // "gray") } ] } end
    end;
{{- end -}}
