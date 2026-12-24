{{/*
  portal.blueprintRegistryOriginDefs — whether the Registry row of a blueprint's About card may NAME the registry. STRICTER than installedOf
  (_installed.tpl, copied from the Marketplace): installedOf lets an OCI install count by chart name alone ("same name counts"), which is right
  for the card, the newest version and the update, but a name alone does not say WHICH registry the chart came from, so it must not name one.
    helm repo  the definition's chart repo is the entry's name AND its url is the base of one of the entry's tarball urls (as installedOf).
    OCI        the definition's address, with its :tag or @digest and trailing slash dropped, equals an address the entry itself carries:
               one of its bases (the live channel's repoBase, else the directory of a tarball url) or such a base followed by the chart name.
  Otherwise no row. The copied _installed.tpl is not changed. Needs portal.marketplaceInstalledDefs (installedBases, installedChartName).
  registryRowOf($name; $entries; $cd) -> true / false, $cd one definition projected with repo and url.
  Emits defs only, with no jq `#` comment, so it also works in a folded (`>`) filter.
*/}}
{{- define "portal.blueprintRegistryOriginDefs" -}}
def ociAddress: tostring | sub("@[^/]*$"; "") | sub("/+$"; "") | sub(":[^:/]*$"; "");
def registryRowOf($name; $entries; $cd):
  (($entries // []) | installedBases) as $bases
  | (($cd.url // "") | tostring) as $url
  | if (($cd.repo // "") != "") then
      (($cd.repo == $name) and (($url | sub("/+$"; "")) as $u | any($bases[]; . == $u)))
    elif ($url | startswith("oci://")) then
      (($url | ociAddress) as $a | any($bases[]; (. | ociAddress) as $b | $a == $b or $a == ($b + "/" + $name)))
    else false end;
{{- end -}}
