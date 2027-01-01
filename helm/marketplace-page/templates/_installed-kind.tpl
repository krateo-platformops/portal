{{/*
  portal.marketplaceInstalledKind — the Kind(s) a Marketplace chart's compositions are made of, as the
  CompositionDefinition that is its install says (status.apiVersion + status.resource, the kind
  core-provider generated from the chart). Read by the detail page to list the compositions created from
  the blueprint, in the same dict the page's other steps read, so it names the install by the SAME rule
  as the page (portal.marketplaceInstalledDefs) and cannot list the compositions of another chart.

  installedKinds returns [{group, version, resource}], empty when the chart is not installed, the install
  has no generated kind yet, or the route has no name. A group/version is split here and not in the path
  (scripts/lint-ra-secrets.py reads a data-driven path as one field per segment, and the iterator's
  `test` keeps a core-group apiVersion, which has no slash, from becoming an empty path segment).
  Needs the compdefs step to project apiVersion and resource, portal.catalogLiveDefs and
  portal.marketplaceInstalledDefs before it. Defs only, no single quote and no `#`, so it can open a
  jq program in a folded block.
*/}}
{{- define "portal.marketplaceInstalledKind" -}}
def installedKinds:
  withLiveOne
  | ((.name // "") | tostring) as $id
  | (($id | split("~")[0]) // "") as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ]) end) as $vers
  | (if $n == "" then null else installedOf($n; $vers; (.compdefs // [])) end) as $inst
  | [ $inst | objects | { apiVersion: (.apiVersion // ""), resource: (.resource // "") }
      | select(.apiVersion != "" and .resource != "" and (.apiVersion | test("^[^/]+/[^/]+$")))
      | { group: (.apiVersion | split("/")[0]), version: (.apiVersion | split("/")[1]), resource: .resource } ];
{{- end -}}

{{/* The CompositionDefinition of the chart installed here, as the {namespace, name} the access probe of the operator page's Delete asks about (the delete a person's own RBAC allows or not). Needs withLiveOne, installedOf, as installedKinds does. */}}
{{- define "portal.marketplaceInstalledCd" -}}
def installedCd:
  withLiveOne
  | ((.name // "") | tostring) as $id
  | (($id | split("~")[0]) // "") as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ]) end) as $vers
  | (if $n == "" then null else installedOf($n; $vers; (.compdefs // [])) end) as $inst
  | [ $inst | objects | { namespace: (.ns // ""), name: (.name // "") } | select(.namespace != "" and .name != "") ];
{{- end -}}

{{/* The namespace the operator is always installed in, and the resource its Composition is made of, as the rows the namespace read and the create-right probe iterate. Needs catalogDefs, operatorDefs, installedDefs. One row when the newest entry is an operator naming a valid install-namespace; none otherwise (and for the create-right: none until the definition is installed). */}}
{{- define "portal.marketplaceInstallNs" -}}
def installNsLatest:
  withLiveOne
  | ((.name // "") | tostring) as $id
  | ( ((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ] | sort_by(.version // "" | withLiveVer) | reverse | (.[0] // {}) ) as $latest
  | (($id | split("~")[0]) // "") as $n
  | ( ((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ] ) as $vers
  | { latest: $latest, ns: ($latest | installNsOf).name, inst: (if $n == "" then null else installedOf($n; $vers; (.compdefs // [])) end) };
def installNsRows: installNsLatest | if (.latest | isOperator) and .ns != "" then [ { ns: .ns } ] else [] end;
def installNsCompRows: installNsLatest | if (.latest | isOperator) and .ns != "" and .inst != null and ((.inst.resource // "") != "") then [ { ns: .ns, resource: .inst.resource } ] else [] end;
{{- end -}}
