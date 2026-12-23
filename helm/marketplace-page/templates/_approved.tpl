{{/*
  portal.marketplaceApprovedDefs — whether a blueprint is APPROVED HERE, read from the onboarding record the same way the blueprint
  page reads it (blueprints-page, restaction.blueprint-detail), so a card, an entry page and the blueprint page cannot disagree.
  A blueprint is Approved here when the record's approved.digest is the CATALOG ENTRY'S digest and approved.by is set. chart.digest only says
  what has been submitted: a new submission leaves approved.* untouched, so the old version stays approved until the new one is. The record guard
  never lets anybody approve without a validation, a passed sandbox test and a second person for exactly that digest, so none of the three is read again.
  approvedHere($recs; $ro; $name; $digest): $recs is the records projected as [{name, data}], $ro the rollout data (kept for the callers), true or false.
  A record the caller may not read is simply absent, so the answer is false. Defs only, no single quote and no `#`.
*/}}
{{- define "portal.marketplaceApprovedDefs" -}}
def approvedHere($recs; $ro; $name; $digest):
  (([ ($recs // [])[] | objects | select(.name == ("blueprint-record-" + $name)) ] | first // {}) | (.data // {})) as $rd
  | (($rd["approved.digest"] // "") | tostring) as $ad
  | ((($rd["approved.by"] // "") | tostring) != "" and $ad != "" and $ad == ($digest | tostring));
{{- end -}}

{{/*
  portal.waitingApprovalDefs: whether a version is WAITING for approval here: the onboarding record holds exactly this version as its submission (chart.version) and the submission is not the one approved
  (approved.by set and approved.digest equal to chart.digest, or chart.archiveDigest for an https chart). waitingApproval($rd; $version): $rd is the record's data, {} when there is no record (then false:
  a platform without approvals says nothing about it). The platform does not refuse such a version (the contract policy only matches the record's version to the definition's), so the Update and the
  Install say it in their confirmation. THE SAME TEXT stands in marketplace-page and blueprints-page (_approved.tpl and _waiting.tpl); scripts/test-blueprint-waiting-confirm.py fails when they differ.
  Defs only, no single quote and no `#`.
*/}}
{{- define "portal.waitingApprovalDefs" -}}
def waitingApproval($rd; $version):
  (($rd["chart.version"] // "") | tostring) as $cv
  | ((($rd["chart.digest"] // $rd["chart.archiveDigest"] // "")) | tostring) as $cd
  | (($rd["approved.digest"] // "") | tostring) as $ad
  | ($cv != "" and $cv == ($version | tostring) and (((($rd["approved.by"] // "") | tostring) != "" and $ad != "" and $ad == $cd) | not));
{{- end -}}
