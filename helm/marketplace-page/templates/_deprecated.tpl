{{/*
  marketplace.deprecatedDefs: whether a catalog entry is DEPRECATED, and what the index says about it, read the same way by the grid,
  the install page and its form, so they cannot disagree.

  A chart is deprecated only when its NEWEST version carries the boolean `deprecated: true` (the fetcher keeps that one key,
  registry-fetch.sh; a helm index entry has it from Chart.yaml). Text "true" does not count. Two optional annotations refine it,
  and each is read only on a deprecated entry:
    krateo.io/deprecated-reason     one line, why (the first line, 200 characters at most), shown as delivered
    krateo.io/deprecated-successor  the name of the chart to use instead; kept only when the catalog holds a chart of that name (and
                                    not the chart itself), so a name that leads nowhere is never offered
  A deprecated blueprint is NOT OFFERED FOR NEW INSTALLATIONS (Install is off, with the reason); it stays visible and an installed one keeps working: nothing here touches an installed composition.

  deprecatedOf($entry; all): `all` is a filter that gives the catalog entries object (id to versions); it is evaluated only for a deprecated entry that names a successor, so a caller may pass the whole-catalogue merge (withLive) without paying for it on every entry. Returns
    { on, reason, successor, successorId } with on false and the rest empty when the entry is not deprecated.
  Defs only, no single quote and no hash sign.
*/}}
{{- define "marketplace.deprecatedDefs" -}}
def deprecatedOf($entry; all):
  (($entry // {}) | if type == "object" then . else {} end) as $x
  | (($x.annotations // {}) | if type == "object" then . else {} end) as $a
  | if ($x.deprecated == true) then
      ((((($a["krateo.io/deprecated-reason"] // "") | tostring | split("\n")[0]) // "") | gsub("^\\s+|\\s+$"; "") | .[0:200])) as $reason
      | (((($a["krateo.io/deprecated-successor"] // "") | tostring | gsub("^\\s+|\\s+$"; ""))) as $want
         | (if $want == "" or $want == ($x.name // "") then ""
            else (([ (all // {}) | keys[] | select((split("~")[0]) == $want) ] | first) // "") end)) as $sid
      | { on: true,
          reason: $reason,
          successor: (if $sid == "" then "" else ($sid | split("~")[0]) end),
          successorId: $sid }
    else { on: false, reason: "", successor: "", successorId: "" } end;
{{- end -}}
