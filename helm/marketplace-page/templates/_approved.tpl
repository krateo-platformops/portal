{{/*
  portal.marketplaceApprovedDefs — whether a blueprint is APPROVED HERE, read from the onboarding records the same way the blueprint
  page reads them (blueprints-page, restaction.blueprint-detail: the record `blueprint-record-<name>` and acmp's `blueprint-rollout`
  ConfigMap), so a card, an entry page and the blueprint page cannot disagree. A blueprint is Approved here only when all three hold,
  each AT THE CATALOG ENTRY'S DIGEST (a record of another digest is about another chart):
    validated   the record's validated.digest is its chart.digest
    sandbox     rollout `<name>.last-test` starts with Passed and `<name>.tested-digest` is that digest
    approved    approved.by is set, approved.digest is that digest, and approved.by is not chart.by (a second person)
  approvedHere($recs; $ro; $name; $digest): $recs is the records projected as [{name, data}], $ro the rollout data, true or false.
  A record the caller may not read is simply absent, so the answer is false: the page shows the level the evidence it can see supports.
  Defs only, no single quote and no `#`.
*/}}
{{- define "portal.marketplaceApprovedDefs" -}}
def approvedHere($recs; $ro; $name; $digest):
  (([ ($recs // [])[] | objects | select(.name == ("blueprint-record-" + $name)) ] | first // {}) | (.data // {})) as $rd
  | (($rd["chart.digest"] // "") | tostring) as $cd
  | (($rd["chart.by"] // "") | tostring) as $by
  | (($ro[$name + ".last-test"] // "") | tostring) as $lt
  | (($ro[$name + ".tested-digest"] // "") | tostring) as $td
  | (($rd["approved.by"] // "") | tostring) as $ab
  | ($cd != "" and $cd == ($digest | tostring)
     and ((($rd["validated.digest"] // "") | tostring) == $cd)
     and (($lt | startswith("Passed")) and $td == $cd)
     and ($ab != "" and ((($rd["approved.digest"] // "") | tostring) == $cd) and $ab != $by));
{{- end -}}
