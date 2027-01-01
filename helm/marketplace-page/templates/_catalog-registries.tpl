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
def keepParts($n): if (.catalogPart | type) == "array" then .catalogPart |= map(keepEntries($n)) else . end;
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

{{/*
  marketplace.catalogMoreDef: `withMore`, for the final filter of a page that has the catalogPartMore step: the input with those parts beside its own one,
  and a failed read of any of them counted as a failed read of the catalog. The steps before it read only the page's own part.
*/}}
{{- define "marketplace.catalogMoreDef" -}}
def withMore: .catalogPart = (((.catalogPart | arrays) // []) + ((.catalogPartMore | arrays) // [])) | .catalogPartError = (.catalogPartError // .catalogPartMoreError);
{{- end -}}

{{/*
  marketplace.successorPart: `parts` (portal.catalogPartStep) of the catalogPartMore step of the install page and its form: the part of the chart a
  DEPRECATED entry names as the one to use instead (deprecatedOf offers it only when the catalog holds it). Nothing for every other entry: no call.
  Every version of the entry is looked at, those of the catalog ConfigMap too, so whichever version the page settles on has its successor read.
*/}}
{{- define "marketplace.successorPart" -}}
((.name // "") | tostring) as $id | ((($id | split("~")[0]) // "") as $n | . as $in | [ (withLiveOne, $in) | (.catalog, .operators) | (.entries[$id]? // empty) | arrays | .[] | objects | select(.deprecated == true) | (((.annotations // {})["krateo.io/deprecated-successor"]? // "") | tostring | gsub("^\\s+|\\s+$"; "")) | select(. != "" and . != $n) ] | unique | .[]) | catalogPartOf(.; {{ include "portal.catalogPartCount" . }})
{{- end -}}

{{/* marketplace.operatorOtherParts: `parts` of the catalogPartMore step of the detail page: every part but its own, when the entry is an operator (the page then lists the blueprints that need it); none for a blueprint. */}}
{{- define "marketplace.operatorOtherParts" -}}
((.name // "") | tostring) as $id | ({{ include "portal.catalogPartOfName" . }}) as $own | (withLiveOne | ((.catalog // {}).entries[$id]?) // ((.operators // {}).entries[$id]?) // [] | [ .[]? | objects ] | sort_by(.version // "" | withLiveVer) | (last // {})) as $l | if ($l | isOperator) then (range(0; {{ include "portal.catalogPartCount" . }}) | select(. != $own)) else empty end
{{- end -}}

{{/*
  marketplace.catalogListDefs: the grid's list (portal.catalogListName), worked out once by the fetcher and shared, and WHEN IT MAY BE USED.

    listGood   true when the list says exactly what the parts and the catalog ConfigMap say now: it was made for the status that is there
               (updatedAt), from the catalog ConfigMap that is there (its resourceVersion, `snapshot`), in the shape this page knows (format).
               False for a list that is missing, empty, refused, from another run or another version: the page then reads the parts and the
               catalog ConfigMap, as it does where there is no list. So an older fetcher, a list too large to be written and a catalog
               ConfigMap that has just changed show the same page, only not as fast.
    withList   the input with the list in the places the filter reads: the merged blueprints as the one part, the operators, and the catalog
               ConfigMap as read (an index that was not valid stays null, so the page still says it could not be read).
  marketplace.catalogListGood is listGood alone, for the steps that decide whether to read the parts (they must not name what they do not wait for).
  Defs only, no single quote and no hash sign.
*/}}
{{- define "marketplace.catalogListGood" -}}
def listGood: ((.catalogList | objects) // {}) as $l | ((.catalogStatus | objects) // {}) as $s
  | $l.format == "1" and ($l.updatedAt // "") != "" and $l.updatedAt == $s.updatedAt and ($l.snapshot // "") != "" and $l.snapshot == .catalogSnapshot;
{{- end -}}
{{- define "marketplace.catalogListDefs" -}}
{{ include "marketplace.catalogListGood" . }}
def withList: if listGood then .catalogList as $l
    | .catalog = (if $l.published == null then null else { entries: {} } end)
    | .catalogPart = [ { entries: $l.blueprints } ]
    | .operators = (if $l.operators == null then null else { entries: $l.operators } end)
  else . end;
{{- end -}}
