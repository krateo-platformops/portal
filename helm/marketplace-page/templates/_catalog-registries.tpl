{{/*
  marketplace.catalogDefs: the catalog's jq defs as every reader of THIS chart uses them.

  `portal.catalogLiveDefs` (_catalog.tpl) is a copy that must stay byte-identical to the portal chart's, so what only
  the Marketplace adds lives here: after these defs `withLive` is the live merge AND the registries an administrator
  added in Settings > Marketplace (portal.registriesDefs). A reader calls `withLive` as before and has no step of its own
  to wire. Without the registryIndex step in its dictionary the input comes through unchanged.

  `withLiveIndex` keeps the shared definition under another name, because a jq def that calls its own name is a recursion.

  `withLiveOne` is `withLive` for a reader that needs only THE ONE blueprint the route names (.name): the detail page, the install
  form and its header. It keeps, in every index it merges, the entries whose name before the first `~` is that blueprint's
  (the entry itself, the same chart from each registry, which is all those readers look up), and only then merges, so a merge
  works on a few entries and not on the whole catalogue. The result for those entries is the one `withLive` gives: each entry is
  merged on its own key. Nothing else of the merged input is guaranteed (the other entries and `.registries` are not there), so
  a reader of the whole catalogue (the grid, search) keeps `withLive`. Anything it cannot read as an index (not an object, a
  registry file that is not JSON) is left as it is, so a broken input gives the same answer as with `withLive`.
  The rule lives only here: the readers call `withLiveOne` in place of `withLive`.
*/}}
{{- define "marketplace.catalogDefs" -}}
{{ include "portal.catalogLiveDefs" . }}
{{ include "portal.registriesDefs" . }}
def withLiveIndex: withLive;
def withLive: withLiveIndex | withRegistries;
def keepBase($n): if type == "object" then with_entries(select((((.key | split("~")[0]) // "") == $n)) ) else . end;
def keepEntries($n): if (type == "object") and ((.entries | type) == "object") then .entries |= keepBase($n) else . end;
def keepParts($n): reduce ({{ range $i := until (include "portal.catalogPartCount" . | int) }}{{ if $i }}, {{ end }}"catalogLive{{ $i }}"{{ end }}) as $k (.; if (.[$k] | type) == "object" then .[$k] |= keepEntries($n) else . end);
def withLiveOne:
  (((.name // "") | tostring | split("~")[0]) // "") as $n
  | (if (.catalog | type) == "object" then .catalog |= keepEntries($n) else . end)
  | keepParts($n)
  | (if (.operators | type) == "object" then .operators |= keepEntries($n) else . end)
  | (if (.registryIndex | type) == "object"
     then .registryIndex |= with_entries(
            if ((.key | endswith(".json")) and .key != "_registries.json" and ((.value | type) == "string"))
            then ((.value | try fromjson catch null) as $i
                  | if ($i | type) == "object" and (($i.entries | type) == "object") then .value = ($i | .entries |= keepBase($n) | tojson) else . end)
            else . end)
     else . end)
  | withLive;
{{- end -}}
