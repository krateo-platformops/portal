{{/*
  tenancy.platformPatterns: the Namespaces that are the platform's, not a tenant's, as a JSON list of names and prefixes (a name ending in `*` is a prefix:
  `krateo-*` is every Namespace whose name starts with `krateo-`). Call it with the chart's context.

  `tenancy.platformNamespaces` (chart value) names them. Unset or empty, the list is kube-system, kube-public, kube-node-lease and krateo-*: the
  Namespaces a cluster and the platform keep for themselves. `default` is NOT in it (an install may keep customers there). Every other Namespace a
  person may read is a tenant's. Each entry is held to what a Namespace name may hold, plus the closing `*`: anything else fails the render, and so
  does a bare `*` (it would call every Namespace the platform's).
  This file is the source; dashboard-page, incidents-page, alerts-page, observability-page and blueprints-page carry a COPIED FROM copy (scripts/test-copied-helpers.py), and so do they of _tenancy-label.tpl, which it uses.

  `tenancy.tenantsBy` (chart value) says what makes a Namespace a tenant's: `namespace` (the preset: every readable Namespace outside the list above) or `label` (only a
  Namespace that carries `tenancy.label` is; every other readable one is the platform's, and the list above is then optional: what it names is the platform's even
  when it carries the label, and its preset is not applied). It never switches by itself; an unknown word fails the render,; `label` uses `tenancy.label` (unset: krateo.io/tenant).
*/}}
{{- define "tenancy.tenantsBy" -}}
{{- $t := (.Values.tenancy | default dict) -}}
{{- $by := ($t.tenantsBy | default "namespace" | toString) -}}
{{- if not (has $by (list "namespace" "label")) -}}
{{- fail (printf "tenancy.tenantsBy %q is not namespace or label" $by) -}}
{{- end -}}
{{- $by -}}
{{- end -}}

{{- define "tenancy.platformPatterns" -}}
{{- $given := ((.Values.tenancy | default dict).platformNamespaces | default list) -}}
{{- $preset := ternary (list) (list "kube-system" "kube-public" "kube-node-lease" "krateo-*") (eq (include "tenancy.tenantsBy" .) "label") -}}
{{- $list := ternary $given $preset (gt (len $given) 0) -}}
{{- range $list -}}
{{- if not (regexMatch "^[a-z0-9][-a-z0-9.]*\\*?$" (toString .)) -}}
{{- fail (printf "tenancy.platformNamespaces entry %q is not a Namespace name, or a prefix ending in *" (toString .)) -}}
{{- end -}}
{{- end -}}
{{- $list | toJson -}}
{{- end -}}

{{/*
  tenancy.platformDefs: jq definitions for a RESTAction's filter, so `?projects=` can name the platform. Same call as tenancy.platformPatterns.

  `~platform` in ?projects= (the namespace menu's Platform entry; it cannot be a Namespace name, so it never collides with one) stands for every
  Namespace matching the patterns above. It is decided PER ROW, on the rows this RESTAction already read as the caller: a person who may read
  none of those Namespaces gets no row from it, whatever the address says, so nothing is widened and nothing is checked twice. It mixes with names
  (`?projects=~platform,shop`), and an address without it reads as before.
    isPlatformNs($ns)         is this Namespace one of the platform's
    inProjects($sel; $ns)     does the selection (a list of names and `~platform`) cover this Namespace; an EMPTY selection is the caller's business
    projectsView($sel)        the selection in words: "namespace shop and the platform namespaces"
  With tenancy.tenantsBy=label the Namespaces without the tenant label are the platform's too, and they come from `.platformNs` (the steps tenancy.platformStage carries, or the Namespaces the menu already read); the filter must therefore start with these defs, while `.` is still the whole input.
  No comment inside the jq: the filter is a folded scalar and a `#` would swallow the rest of its line.
*/}}
{{- define "tenancy.platformDefs" -}}
{{ if eq (include "tenancy.tenantsBy" .) "label" }}(.platformNs // []) as $platformNsNames | {{ end -}}
def platformPatterns: {{ include "tenancy.platformPatterns" . }};
def isPlatformNs($ns): ($ns // "") as $n | any(platformPatterns[]; . as $p | if ($p | endswith("*")) then ($n | startswith($p[0:-1])) else $p == $n end){{ if eq (include "tenancy.tenantsBy" .) "label" }} or (($platformNsNames | index($n)) != null){{ end }};
def inProjects($sel; $ns): any($sel[]; if . == "~platform" then isPlatformNs($ns) else . == $ns end);
def projectsView($sel): ($sel | map(select(. != "~platform"))) as $n | (($sel | index("~platform")) != null) as $p | [ (if ($n | length) == 0 then null else ("namespace" + (if ($n | length) > 1 then "s " else " " end) + ($n | join(", "))) end), (if $p then "the platform namespaces" else null end) ] | map(select(. != null)) | join(" and ");
{{- end -}}

{{/*
  tenancy.platformStage: the api steps a RESTAction carries when tenancy.tenantsBy=label (and none otherwise), so `~platform` can tell the platform's Namespaces
  without the label. They are the namespace menu's own steps (restaction.projects: the composition kinds the caller may list, the kinds the discovery names, then the Namespaces where the caller
  may list one of them, under the same userAccessFilter), so the page reads exactly what the menu offered, whoever the caller is: a person who may not list Namespaces
  cluster-wide but may read rows in one unlabelled Namespace gets that Namespace from `~platform` on every page. The second step keeps the names of those WITHOUT the
  tenant label (tenancy.label) as `.platformNs`. Indent it with nindent to the list's own indentation.
*/}}
{{- define "tenancy.platformStage" -}}
{{- include "tenancy.platformStageAfter" (list . "") -}}
{{- end -}}

{{/*
  tenancy.platformStageAfter: the same steps, for a RESTAction whose own step reads `.platformNs` (in its path, its iterator or its filter). Call it with
  (list ctx "stepName"): the first step then waits for the step named, so the chain is stepName, platformCrds, platformSharedVersions, platformSharedKinds, platformNs, and the step that reads `.platformNs`
  lists `platformNs` as ITS dependsOn. snowplow runs the steps that depend on nothing first and the others as they become ready, so a step that reads `.platformNs`
  without waiting for it may run before it is there. Only the filter that closes a RESTAction runs after every step; a step must wait. An empty name is
  tenancy.platformStage.
*/}}
{{- define "tenancy.platformStageAfter" -}}
{{- $ctx := index . 0 -}}
{{- $after := index . 1 -}}
{{- if eq (include "tenancy.tenantsBy" $ctx) "label" }}
- name: platformCrds
  path: /apis/core.krateo.io/v1alpha1/compositiondefinitions
  verb: GET
  headers:
    - 'Accept: application/json'
{{- if $after }}
  dependsOn:
    name: {{ $after }}
{{- end }}
  userAccessFilter:
    verb: list
    group: core.krateo.io
    resource: compositiondefinitions
    namespaceFrom: .metadata.namespace
  filter: "[.platformCrds.items[]? | select(.status.resource != null) | .status.resource] | unique"
  continueOnError: true
  errorKey: platformCrdsError
{{/* The kinds a person may read without may-list on the blueprint (restaction.projects, stage sharedKinds): from the API server's discovery, as the caller. */}}
- name: platformSharedVersions
  dependsOn:
    name: platformCrds
  path: /apis/composition.krateo.io
  verb: GET
  headers:
    - 'Accept: application/json'
  filter: "[.platformSharedVersions.versions[]? | {version: .version}]"
  continueOnError: true
  errorKey: platformSharedVersionsError
- name: platformSharedKinds
  dependsOn:
    name: platformSharedVersions
    iterator: ".platformSharedVersions"
  path: ${ "/apis/composition.krateo.io/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  filter: "(.platformSharedKinds // .) as $r | [$r.resources[]? | select((.name | test(\"/\")) | not) | {plural: .name, kind: .kind, version: ($r.groupVersion | split(\"/\")[1])}]"
  continueOnError: true
  errorKey: platformSharedKindsError
- name: platformNs
  path: /api/v1/namespaces
  verb: GET
  headers:
    - 'Accept: application/json'
  dependsOn:
    name: platformSharedKinds
  continueOnError: true
  errorKey: platformNsError
  userAccessFilter:
    verb: list
    group: composition.krateo.io
    resourcesFrom: "[ ((.platformCrds // []) + ((.platformSharedKinds // []) | flatten | map(.plural)))[] ] | unique"
    namespaceFrom: .metadata.name
  filter: '[ (.platformNs.items // [])[] | select(({{ include "tenancy.labelSelect" (dict "ctx" $ctx "default" "krateo.io/tenant=true") }}) | not) | .metadata.name ]'
{{- end -}}
{{- end -}}
