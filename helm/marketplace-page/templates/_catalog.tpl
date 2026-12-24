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
    configmap : filter: '{<name>: (.<name>.data["<index>-index.json"] | fromjson)} | <postFilter>'
    external  : filter: '<postFilter>'        (the step output is already the parsed index)
  Omit postFilter and the behaviour is exactly as before.

  args: dict { ctx: $ (root, for .Values/.Release), name: "<step-name>", index: "blueprints"|"operators",
               postFilter: "<single-line jq>" (optional) }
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
  filter: '{{ "{" }}{{ $name }}: (.{{ $name }}.data["{{ $index }}-index.json"] | fromjson){{ "}" }} | {{ $post }}'
{{- else }}
  filter: '.{{ $name }}.data["{{ $index }}-index.json"] | fromjson'
{{- end }}
{{- end }}
  continueOnError: true
  errorKey: {{ $name }}Error
{{- end -}}

{{/*
  portal.blueprintsServerUrl — the host of the krateo-blueprints Helm repos. The blueprints-endpoint
  Secret carries it as server-url; portal.catalogLiveDefs names the blueprints channel under it as the
  repo an index-only card installs from. One definition, so the two cannot point at different hosts.
*/}}
{{- define "portal.blueprintsServerUrl" -}}
https://krateo-blueprints.github.io
{{- end -}}

{{/*
  portal.catalogLiveEnabled — "true" when the blueprint RESTActions also read the LIVE blueprints index
  (marketplace.liveIndex, on unless set to false). Never with source=external: there the catalog step
  already IS the live index. Empty otherwise, so it reads as a template condition.
*/}}
{{- define "portal.catalogLiveEnabled" -}}
{{- $mp := .Values.marketplace | default dict -}}
{{- if and (ne ($mp.source | default "configmap") "external") (ne (toString $mp.liveIndex) "false") -}}
true
{{- end -}}
{{- end -}}

{{/*
  portal.catalogLiveStep — the `catalogLive` api step: the LIVE blueprints channel index,
  <server-url>/charts/blueprints/index.yaml, through the blueprints-endpoint Secret (endpointRef; the
  RESTAction never reads the Secret, snowplow resolves the Endpoint). A blueprint the Blueprint Builder
  publishes is merged into that index by its repository's release (krateo-blueprints/builder-scaffold
  -> krateo-blueprints/charts publish-chart.yaml), and the ConfigMap only learns of it when the
  marketplace-catalog chart is released again. Reading the live index as well is what lets the card
  appear on its own. continueOnError: offline, air-gapped or rate-limited, the step is empty and the
  marketplace is exactly the ConfigMap's. Renders nothing when portal.catalogLiveEnabled is empty.

  args: the root context ($), or a dict {ctx, after}: `after` names a step this one waits for (by name only).
*/}}
{{- define "portal.catalogLiveStep" -}}
{{- $ctx := . -}}{{- $after := "" -}}
{{- if hasKey . "ctx" -}}{{- $ctx = .ctx -}}{{- $after = (.after | default "") -}}{{- end -}}
{{- if include "portal.catalogLiveEnabled" $ctx -}}
- name: catalogLive
{{- if $after }}
  dependsOn:
    name: {{ $after }}
{{- end }}
  endpointRef:
    name: blueprints-endpoint
    namespace: {{ $ctx.Release.Namespace }}
  path: /charts/blueprints/index.yaml
  verb: GET
  headers:
    - 'Accept: application/x-yaml, text/yaml, application/json'
  continueOnError: true
  errorKey: catalogLiveError
{{- end }}
{{- end -}}

{{/*
  portal.catalogLiveDefs — jq defs for the head of a blueprint RESTAction's filter that has the
  catalogLive step beside its catalog step. Emits defs only (each ends in `;`) and no comments, so it
  sits in a literal (|) or a folded (>) filter alike.

    withLive   the input with .catalog.entries merged with every live-index chart that a krateo-blueprints
               repository published: its newest version's `sources` lists
               https://github.com/krateo-blueprints/<repo>, which PUBLISHING.md requires of every chart,
               or it carries krateo.io/source-repo, which builder-scaffold repos commit. The owner is
               compared case-insensitively, as GitHub resolves it: the builders write `sources` with the
               owner as the person typed it, so Krateo-Blueprints/<repo> is the same repository. The
               prefix keeps its trailing slash, so krateo-blueprints-evil/<repo> is not. THE LIVE INDEX
               LEADS (decided 2026-11-07): for a name both carry, the live versions come first and the
               catalog's versions the live index lacks stay below them, newest first by version. So a
               publish shows on the next read, and the catalog is the fallback for offline or air-gapped
               installs and for names the live index does not have. A live chart with neither signal
               adds nothing, which keeps out the platform's own charts (portal, installer, ...; their
               sources are krateo-platformops repos) and any same-named chart from elsewhere. Each
               live version carries repoBase, the channel's base URL, because the publisher stores the
               tarball in a GitHub release, not beside index.yaml, and core-provider fetches
               <chart.url>/index.yaml. With no catalogLive step (disabled, or source=external) or an
               unreadable one, the catalog is unchanged.
*/}}
{{- define "portal.catalogLiveDefs" -}}
def withLiveVer: (tostring | sub("^v"; "") | split("-")[0] | split(".") | map(tonumber? // 0));
def withLiveOwned: (type == "object") and ((((.annotations // {})["krateo.io/source-repo"] // "") | tostring) != "" or any(((.sources // []) | if type == "array" then .[] else empty end); tostring | ascii_downcase | startswith("https://github.com/krateo-blueprints/")));
def withLive:
  (((.catalogLive // {}) | if type == "object" then (.entries // {}) else {} end) | if type == "object" then . else {} end) as $live
  | (((.catalog // {}) | if type == "object" then . else {} end)) as $cat
  | (($cat.entries // {}) | if type == "object" then . else {} end) as $cur
  | ($live | with_entries(select(((.value | type) == "array") and ((.value[0] // null) | withLiveOwned)) | .value |= map(select(type == "object") | . + {repoBase: "{{ include "portal.blueprintsServerUrl" . }}/charts/blueprints"}))) as $add
  | .catalog = ($cat | .entries = ($cur + ($add | with_entries(.key as $k | .value as $lv
      | .value = (($lv + ((($cur[$k] // []) | if type == "array" then . else [] end) | map(select(type == "object") | select(.version as $v | ($lv | any(.[]; .version == $v)) | not))))
                  | sort_by(.version | withLiveVer) | reverse))))) ;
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
  The catalog sources a page reads (catalog, catalogLive, registryIndex, operators) are independent fetches, and the steps that read what they
  declare (the prerequisites of a blueprint) must find all of them: the order is stated, not left to the queue. A page chains them with
  name-only dependsOn, and the step that starts the prerequisite checks waits for the last:
    portal.catalogBeforeRegistries   the step the registries wait for: catalogLive when it is read, else catalog;
    portal.catalogSourcesLast        the last of catalog, catalogLive and registryIndex that the page reads (the `operators` step, when the
                                     page reads it, waits for this one and is the last).
  args: the root context ($)
*/}}
{{- define "portal.catalogBeforeRegistries" -}}
{{- if include "portal.catalogLiveEnabled" . -}}catalogLive{{- else -}}catalog{{- end -}}
{{- end -}}
{{- define "portal.catalogSourcesLast" -}}
{{- if include "portal.registriesEnabled" . -}}registryIndex{{- else -}}{{ include "portal.catalogBeforeRegistries" . }}{{- end -}}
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
