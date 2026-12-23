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
