{{/*
  marketplace.catalogDefs: the catalog's jq defs as every reader of THIS chart uses them.

  `portal.catalogLiveDefs` (_catalog.tpl) is a copy that must stay byte-identical to the portal chart's, so what only
  the Marketplace adds lives here: after these defs `withLive` is the live merge AND the registries an administrator
  added in Settings > Marketplace (portal.registriesDefs). A reader calls `withLive` as before and has no step of its own
  to wire. Without the registryIndex step in its dictionary the input comes through unchanged.

  `withLiveIndex` keeps the shared definition under another name, because a jq def that calls its own name is a recursion.
*/}}
{{- define "marketplace.catalogDefs" -}}
{{ include "portal.catalogLiveDefs" . }}
{{ include "portal.registriesDefs" . }}
def withLiveIndex: withLive;
def withLive: withLiveIndex | withRegistries;
{{- end -}}
