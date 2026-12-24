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
