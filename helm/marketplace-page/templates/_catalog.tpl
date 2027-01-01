{{/* COPIED FROM helm/portal/templates/_catalog.tpl when the marketplace pages became their own chart (#261).

     Copied rather than referenced: a `define` lives in the chart that declares it, so calling
     portal.* from here renders "template not defined" and fails the install. Same reason the
     Portal Builder copies its own partials into a published page set.

     ONE SUBSTANTIVE EDIT, and it is the thing that would otherwise break silently: every
     `.Release.Namespace` here named where the DATA is — the catalog ConfigMap and the
     blueprints-endpoint Secret, both rendered into the portal's release namespace by other
     components. This chart's release namespace is no longer that, so they are
     `.Release.Namespace`. Left as Release.Namespace they would resolve to the page namespace,
     find nothing, and `continueOnError` would turn it into an empty marketplace rather than an
     error. */}}
{{/*
  portal.catalogStep — render ONE marketplace catalog fetch step, switchable by `.Values.marketplace.source`.

  Every RESTAction that reads the blueprint/operator catalog uses this instead of an inline endpointRef step,
  so a single value flips ALL of them between the in-cluster ConfigMap (default) and the legacy external
  Helm-repo endpoint (one-release fallback) — no per-RESTAction drift.

  Both branches produce the SAME output under the step name — the parsed Helm v1 index object (with `.entries`)
  — so every downstream jq filter is UNCHANGED:
    * external  : endpointRef GET of <endpoint>/charts/<index>/index.yaml; snowplow YAML->JSON's the text/yaml
                  response (external_fetch.go), so `.<name>` is the parsed index.
    * configmap : bare-path GET of the catalog ConfigMap, then a per-step `filter` does
                  `.data["<index>-index.json"] | fromjson` — snowplow does NOT YAML->JSON an in-cluster read
                  and jq has no fromyaml, so the catalog is stored as JSON and fromjson'd here. `.<name>` is
                  again the parsed index.

  continueOnError stays true (a missing ConfigMap / unreachable endpoint degrades to an empty catalog, not a
  broken widget). errorKey is derived from the step name to match the existing <name>Error convention.

  POST-FILTER (#302). A caller that needs to PROJECT the index must pass `postFilter` instead of
  appending its own `filter:` key after this include. Two keys in one YAML map decode last-wins, so
  the caller's filter silently REPLACED the configmap branch's fromjson, the projection then read
  `.entries` on the raw ConfigMap (which has none), and `// {}` turned that into an empty catalog —
  no error, zero rows. Measured on the demo cluster: global-search and blueprint-builder-deliverables had lost
  fromjson entirely while the five callers that append nothing kept it.

  The composition RE-WRAPS rather than chaining, so a caller's jq is byte-identical in both modes.
  A per-step filter receives an ENVELOPE keyed by the step name (which is why the configmap branch
  reads `.<name>.data[...]`), but after `fromjson` the parsed index is the bare value — so a plain
  `<fromjson> | <postFilter>` would leave the caller's `.<name>.entries` looking at nothing. Wrapping
  the result back under the step name restores the envelope the caller is written against:
    configmap : filter: '(<parsed index, or null>) as $indexRead | if $indexRead == null then null else {<name>: $indexRead} | <postFilter> end'
    external  : filter: '<postFilter>'        (the step output is already the parsed index)
  Omit postFilter and the behaviour is exactly as before.

  args: dict { ctx: $ (root, for .Values/.Release), name: "<step-name>", index: "blueprints"|"operators",
               postFilter: "<single-line jq>" (optional), after: "<step it waits for>" (optional),
               when: "<jq condition over the dictionary, defs before it allowed>" (optional: the step makes no call where it is false) }
*/}}
{{- define "portal.catalogStep" -}}
{{- $ctx := .ctx -}}
{{- $name := .name -}}
{{- $index := .index -}}
{{- $post := .postFilter | default "" -}}
{{- $after := .after | default "" -}}
{{- $mp := $ctx.Values.marketplace | default dict -}}
{{- $src := $mp.source | default "configmap" -}}
- name: {{ $name }}
{{- if $after }}
  dependsOn:
    name: {{ $after }}
{{- with .when }}
    iterator: >-
      {{- . | nindent 6 }}
      | if . then [ {} ] else [] end
{{- end }}
{{- end }}
{{- if eq $src "external" }}
  endpointRef:
    name: blueprints-endpoint
    namespace: {{ $ctx.Release.Namespace }}
  path: /charts/{{ $index }}/index.yaml
  verb: GET
  headers:
    - 'Accept: application/x-yaml, text/yaml, application/json'
{{- if $post }}
  filter: '{{ $post }}'
{{- end }}
{{- else }}
  path: /api/v1/namespaces/{{ $ctx.Release.Namespace }}/configmaps/{{ $mp.configMapName | default "blueprints-catalog-index" }}
  verb: GET
  headers:
    - 'Accept: application/json'
{{- if $post }}
  filter: '(.{{ $name }}.data["{{ $index }}-index.json"]? | if type == "string" then (try fromjson catch null) else null end) as $indexRead | if $indexRead == null then null else {{ "{" }}{{ $name }}: $indexRead{{ "}" }} | {{ $post }} end'
{{- else }}
  filter: '(.{{ $name }}.data["{{ $index }}-index.json"]? | if type == "string" then (try fromjson catch null) else null end)'
{{- end }}
{{- end }}
  continueOnError: true
  errorKey: {{ $name }}Error
{{- end -}}

{{/*
  portal.blueprintsServerUrl — the host of the krateo-blueprints Helm repos (marketplace.blueprintsServerUrl, else the public one). The
  registry fetcher reads the blueprints channel under it and stamps it as the repo an index-only card installs from (repoBase); the
  blueprints-endpoint Secret (source=external only) carries it as server-url. One definition, so they cannot point at different hosts.
*/}}
{{- define "portal.blueprintsServerUrl" -}}
{{- ((.Values.marketplace | default dict).blueprintsServerUrl | default "https://krateo-blueprints.github.io") | trimSuffix "/" -}}
{{- end -}}

{{/*
  THE PARTS of the built-in catalog (the registry fetcher writes them, the RESTActions and the Role read them). ONE list of names, so the
  three places cannot drift: portal.catalogPartNames is what rbac.catalog-index-read.yaml names in resourceNames, what the fetcher gets
  in CATALOG_PART_NAMES and what a RESTAction path is built from. The count is FIXED (eight), not a value: a chart goes to the part
  catalogPartOf(name), so changing the count would move charts between objects, and the Role would have to follow.
    <configMapName>-charts-0 .. -charts-7   the charts, newest version in full, older ones as {version, digest, repoBase}
    <configMapName>-status                  what the last run did, and the `creates` of every version
  portal.catalogPartJq is the jq text of the rule that puts a chart in a part. The fetcher runs it in jq and the readers in gojq: the
  same text, both ways (scripts/test-catalog-parts.py checks every real chart name on both).
*/}}
{{- define "portal.catalogPartCount" -}}8{{- end -}}
{{- define "portal.catalogPartNames" -}}
{{- $base := ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") -}}
{{- range $i := until (include "portal.catalogPartCount" . | int) }}
- {{ printf "%s-charts-%d" $base $i }}
{{- end }}
- {{ printf "%s-status" $base }}
{{- end -}}
{{/*
  portal.catalogListName — <configMapName>-list, the ONE more object the fetcher keeps: what the cards, chips and counts of the Marketplace grid show, worked
  out once from the parts and the catalog ConfigMap (key list.json; its shape is written beside build_list in registry-fetch.sh). Not one of the parts:
  it holds nothing they do not, and a page that cannot use it reads them. Read by exact name like them (rbac.catalog-index-read.yaml).
*/}}
{{- define "portal.catalogListName" -}}
{{- printf "%s-list" ((.Values.marketplace | default dict).configMapName | default "blueprints-catalog-index") -}}
{{- end -}}
{{- define "portal.catalogPartJq" -}}
def catalogPartOf($n; $count): (reduce ($n | explode[]) as $c (7; (. * 31 + $c) % 1000003)) % $count;
{{- end -}}

{{/*
  portal.catalogLiveEnabled — "true" when the blueprint RESTActions also read the built-in catalog's PARTS (the live blueprints index
  merged by the registry fetcher; marketplace.liveIndex, on unless set to false: off is the air-gapped reading, the catalog ConfigMap alone).
  Never with source=external: there the catalog step already IS the live index. Empty otherwise, so it reads as a template condition.
*/}}
{{- define "portal.catalogLiveEnabled" -}}
{{- $mp := .Values.marketplace | default dict -}}
{{- if and (ne ($mp.source | default "configmap") "external") (ne (toString $mp.liveIndex) "false") -}}
true
{{- end -}}
{{- end -}}

{{/*
  portal.catalogPartStep — the ONE part of the built-in catalog a page about ONE blueprint needs (a chart is in the part catalogPartOf(name) and in
  no other), instead of all eight (a reader of the whole catalogue gives all the numbers). An iterator step: `parts` is a jq filter over the
  dictionary that gives the numbers of the parts to read (catalogPartOf is defined for it), each read by exact name as the signed-in person.
  The output, under the step's name, is a list of indexes, null for an object that was never filled; portal.catalogLiveDefs reads it beside
  the snapshot. A part that cannot be read is <name>Error: liveErr and liveUnfetched say so, so the page says the catalog could not be read and
  never that the blueprint is not in it. `parts` must give at least one number for the page's own part (a missing name reads the part of ""):
  with no part read at all the list counts as not read. For the parts of other entries (`catalogPartMore`) it may give none: no call is made.

  args: dict {ctx, after, name (default catalogPart), parts, defs}: `after` names the step it waits for ("" for none), `defs` are jq defs `parts` uses.
  portal.catalogStatusStep reads what the fetcher's last run did (catalogStatus), for liveUnfetched.
  The order a page states: catalog, catalogPart, catalogStatus, registryIndex, operators, then catalogPartMore where a page has it:
    portal.catalogPartRead      the step the registries wait for: catalogStatus when the parts are read, else catalog;
    portal.catalogPartReadLast  the last of catalog, catalogPart, catalogStatus and registryIndex (the `operators` step waits for it).
  portal.catalogPartOfName is `parts` for a route that names a blueprint (.name, before the first `~`).
*/}}
{{- define "portal.catalogPartStep" -}}
{{- $ctx := .ctx -}}{{- $name := .name | default "catalogPart" -}}
{{- if include "portal.catalogLiveEnabled" $ctx -}}
{{- $mp := $ctx.Values.marketplace | default dict -}}
- name: {{ $name }}
  dependsOn:
    name: {{ .after | default "" | quote }}
    iterator: >-
      {{ include "portal.catalogPartJq" $ctx }}
{{- with .defs }}
      {{- . | nindent 6 }}
{{- end }}
      [ ({{ .parts }}) | { part: ("{{ $mp.configMapName | default "blueprints-catalog-index" }}-charts-" + tostring) } ] | unique
  path: ${ "/api/v1/namespaces/{{ $ctx.Release.Namespace }}/configmaps/" + .part }
  verb: GET
  headers:
    - 'Accept: application/json'
  filter: '[ (.{{ $name }}.data["index.json"]? | if type == "string" then (try fromjson catch null) else null end) ]'
  continueOnError: true
  errorKey: {{ $name }}Error
{{- end }}
{{- end -}}
{{- define "portal.catalogStatusStep" -}}
{{- if include "portal.catalogLiveEnabled" .ctx -}}
- name: catalogStatus
{{- with .after }}
  dependsOn:
    name: {{ . }}
{{- end }}
  path: /api/v1/namespaces/{{ .ctx.Release.Namespace }}/configmaps/{{ last (include "portal.catalogPartNames" .ctx | fromYamlArray) }}
  verb: GET
  headers:
    - 'Accept: application/json'
  filter: '(.catalogStatus.data["status.json"]? | if type == "string" then (try fromjson catch null) else null end)'
  continueOnError: true
  errorKey: catalogStatusError
{{- end }}
{{- end -}}
{{- define "portal.catalogPartRead" -}}
{{- if include "portal.catalogLiveEnabled" . -}}catalogStatus{{- else -}}catalog{{- end -}}
{{- end -}}
{{- define "portal.catalogPartReadLast" -}}
{{- if include "portal.registriesEnabled" . -}}registryIndex{{- else -}}{{ include "portal.catalogPartRead" . }}{{- end -}}
{{- end -}}
{{- define "portal.catalogPartOfName" -}}
(((.name // "") | tostring | split("~")[0]) // "") | catalogPartOf(.; {{ include "portal.catalogPartCount" . }})
{{- end -}}

{{/*
  portal.catalogLiveDefs — jq defs for the head of a blueprint RESTAction's filter that has the catalogPart step beside its
  catalog step. The parts are read from the list catalogPart; a page that has the catalogPartMore step too joins it to that list first.
  Emits defs only (each ends in `;`) and no comments, so it sits in a literal (|) or a folded (>) filter alike.

    liveOf     {entries} — the entries of the parts that were read together (a chart is in ONE part, so the union loses nothing): the built-in catalog as the fetcher
               built it, the live index first and the snapshot's other versions below, each newest version carrying only what a reader uses,
               repoBase on the live ones. An unread or never-fetched part adds nothing.
    liveErr    the first read failure of a part, or null.
    liveUnfetched  true while no good list was ever written (no status, a first fill that could not fetch, or no part ever
               filled), and where the one part a page asked for could not be read: the snapshot's entries stay, and nothing may then be called absent or counted as none. False where the parts are not read at all.
    withLive   the input with .catalog.entries = the catalog ConfigMap's entries overlaid by liveOf's (a name in both: the part's). With every
               part unread or never fetched the catalog is unchanged: the ConfigMap alone, as before the first fetch.
    withLiveVer  the sort key of a version.
*/}}
{{- define "portal.catalogLiveOfDef" -}}
def liveOf: { entries: ((reduce (.catalogPart | arrays | .[] | objects | (.entries // {}) | if type == "object" then . else {} end) as $e ({}; . + $e)) | with_entries(.value |= (if type == "array" and (.[0] | type) == "object" and (.[0].repoBase // null) != null then (.[0].repoBase as $rb | map(if type == "object" then (.repoBase //= $rb) else . end)) else . end))) };
{{- end -}}
{{- define "portal.catalogLiveDefs" -}}
def withLiveVer: (tostring | sub("^v"; "") | (split("-")[0] // "") | split(".") | map(tonumber? // 0));
{{ include "portal.catalogLiveOfDef" . }}
def liveErr: (.catalogPartError // null);
def withLive:
  (liveOf.entries) as $live
  | (((.catalog // {}) | if type == "object" then . else {} end)) as $cat
  | (($cat.entries // {}) | if type == "object" then . else {} end) as $cur
  | .catalog = ($cat | .entries = ($cur + $live)) ;
{{- end -}}

{{/*
  portal.registriesEnabled — "true" when the blueprint RESTActions also read the registries an admin added in Settings >
  Marketplace (marketplace.registries.enabled, on by default), and only where the live index is read at all: an air-gapped
  installation (liveIndex false, or source=external) reads the in-cluster snapshot alone, and a registry added there has no
  effect. Empty otherwise, so it reads as a template condition.
*/}}
{{- define "portal.registriesEnabled" -}}
{{- $r := ((.Values.marketplace | default dict).registries | default dict) -}}
{{- if and (include "portal.catalogLiveEnabled" .) $r.enabled -}}true{{- end -}}
{{- end -}}

{{/*
  portal.registriesSteps — the api step that reads the registries as the CALLER: `registryIndex`, the fetcher's aggregated ConfigMap,
  one JSON key `<name>.json` per enabled registry plus `_registries.json`, the five facts about every registry (name, enabled, ok,
  result as one of a fixed set of words, last fetch) and its address. The MarketplaceRegistry objects are NOT read here: they are for
  administrators, so a signed-in person never sees who added a registry or which credentials it names. Not a Secret either: the fetcher
  Job reads a registry's credentials, the RESTAction never does. continueOnError, with errorKey registryIndexError: where it cannot be
  read the catalog says so (`.registriesUnreadable`) instead of passing as one with no registries.
  Renders nothing when portal.registriesEnabled is empty.

  args: the root context ($), or a dict {ctx, after}: `after` names a step this one waits for (by name only).
*/}}
{{- define "portal.registriesSteps" -}}
{{- $ctx := . -}}{{- $after := "" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $after = (.after | default "") -}}{{- end -}}
{{- if include "portal.registriesEnabled" $ctx -}}
{{- $r := $ctx.Values.marketplace.registries }}
- name: registryIndex
{{- if $after }}
  dependsOn:
    name: {{ $after }}
{{- end }}
  path: /api/v1/namespaces/{{ $ctx.Release.Namespace }}/configmaps/{{ $r.indexConfigMapName }}
  verb: GET
  headers:
    - 'Accept: application/json'
  filter: '.registryIndex.data // {}'
  continueOnError: true
  errorKey: registryIndexError
{{- end }}
{{- end -}}

{{/*
  portal.registriesDefs — jq defs for the head of a blueprint RESTAction's filter that has the registriesSteps beside its catalog
  step. Defs only (each ends in `;`), no comments, so it sits in a literal (|) or a folded (>) filter alike.

    withRegistries   the input with, for each ENABLED registry whose last fetch left an index:
                     - ALL its charts added to .catalog.entries under the key `<chart>~<registry>` (the catalog's own entry for the
                       same chart keeps its plain key, so both are listed and both are installable; `~` is in no Kubernetes name, so
                       the key splits unambiguously), each version stamped `registry: <name>` and `repoBase: <address>` (the address,
                       no trailing slash: core-provider fetches <chart.url>/index.yaml), newest first like every other entry;
                     - `.registries`, one object per registry, ENABLED OR NOT, so the page can say where entries went:
                       { name, enabled, ok, result, lastFetch, total (charts in its index), listed (charts the Marketplace lists:
                       newest version carries the listed annotation as "true"), added (charts it contributed), clashes (charts
                       it has that the catalog also carries: informational, both are listed) }.
                     The built-in registry is not in `.registries`: it is the catalog itself. "From N registries" is
                     1 + the enabled ones with ok. A chart name two registries carry is two entries, one per registry (decided: show both, labelled with the registry).
    With no registryIndex step the input is unchanged and `.registries` is []; where the read failed `.registriesUnreadable` is true.
*/}}
{{- define "portal.registriesDefs" -}}
def regListed: ((.[0].annotations // {})["{{ (((.Values.marketplace | default dict).registries) | default dict).listedAnnotation | default "krateo.io/kind" }}"] // "") == "{{ (((.Values.marketplace | default dict).registries) | default dict).listedValue | default "outcome" }}";
def withRegistries:
  ((.registryIndex // {}) | if type == "object" then . else {} end) as $idx
  | ((($idx["_registries.json"] // "") | if type == "string" then (fromjson? // []) else [] end) | if type == "array" then . else [] end) as $regs
  | ((.catalog // {}) | if type == "object" then . else {} end) as $cat
  | ((($cat.entries // {}) | if type == "object" then . else {} end)) as $cur
  | ([ $regs[] | select(type == "object") | (.name // "") as $n | select($n != "")
       | (($idx[$n + ".json"] // "") | if type == "string" then (fromjson? // {}) else {} end) as $i
       | ((($i.entries // {}) | if type == "object" then . else {} end)) as $e
       | { name: $n, enabled: (.enabled != false), ok: (.ok == true), result: (.result // ""),
           lastFetch: (.lastFetch // ""), generated: ($i.generated // ""), url: ((.url // "") | sub("/+$"; "")), entries: ($e | with_entries(select((.value | type) == "array"))) } ]) as $rs
  | (reduce $rs[] as $r ({ add: {}, per: [] };
      ([ $r.entries | keys[] ]) as $names
      | .add += (if $r.enabled then ($r.entries | with_entries(
            .key as $k
            | .key = ($k + "~" + $r.name)
            | .value |= (map(select(type == "object") | . + { registry: $r.name, repoBase: $r.url }) | sort_by(.version | withLiveVer) | reverse))) else {} end)
      | .per += [ { name: $r.name, enabled: $r.enabled, ok: $r.ok, result: $r.result, lastFetch: $r.lastFetch, generated: $r.generated,
                    total: ($names | length),
                    listed: ([ $r.entries | to_entries[] | select(.value | regListed) ] | length),
                    added: (if $r.enabled then ($names | length) else 0 end),
                    clashes: (if $r.enabled then [ $names[] | . as $k | select($cur | has($k)) ] else [] end) } ])) as $acc
  | .catalog = ($cat | .entries = ($cur + $acc.add))
  | .registries = $acc.per
  | .registriesUnreadable = ((.registryIndexError // null) != null) ;
{{- end -}}
{{/* liveUnfetched, on its own: only a filter that asks for it includes it, so no other step names catalogStatus without waiting for it. */}}
{{- define "portal.catalogUnfetchedDef" }}
def liveUnfetched: {{ if include "portal.catalogLiveEnabled" . }}((.catalogStatus | objects) // {} | .result != "OK" and .source != "live") or ([ .catalogPart | arrays | .[] ] | all(. == null)) or (.catalogPartError != null){{ else }}false{{ end }};
{{- end }}
