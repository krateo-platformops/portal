{{/* COPIED FROM helm/marketplace-page/templates/_approved.tpl so this chart can include portal.waitingApprovalDefs (and portal.marketplaceApprovedDefs) (a define lives in the chart that declares it). Byte-identical below; edit the source and copy it. */}}
{{/*
  portal.marketplaceApprovedDefs — whether a blueprint is APPROVED HERE, read from the onboarding record the same way the blueprint
  page reads it (blueprints-page, restaction.blueprint-detail), so a card, an entry page and the blueprint page cannot disagree.
  A blueprint is Approved here when the record's approved.digest is the CATALOG ENTRY'S digest and approved.by is set. chart.digest only says
  what has been submitted: a new submission leaves approved.* untouched, so the old version stays approved until the new one is. The record guard
  never lets anybody approve without a validation, a passed sandbox test and a second person for exactly that digest, so none of the three is read again.
  approvedHere($recs; $ro; $name; $digest): $recs is the records projected as [{name, data}], $ro the rollout data (kept for the callers), true or false.
  A record the caller may not read is simply absent, so the answer is false.
  sameDigest($a; $b): the catalog index carries an archive digest as bare hex, the onboarding record writes sha256:<hex> (_onboard-state.tpl), so both sides are read in one form: 64 hex digits, with or
  without sha256: before them, in either case, are the same digest. Any other text counts only as it is written, and an empty one equals nothing.
  approvalState($recs; $errs; $name): what the NAMED read of blueprint-record-<name> said: found (the record is in $recs), none (the apiserver answered 404: no record, not approved),
  denied (403: the caller may not read it, or an error that names no record is a 403: the caller may not read the records at all) or unknown (any other failure). Denied and unknown are never read as no approval: the card says nothing about it.
  accessAnswer($v): the answer of an access stage ({allowed}): true, false, or null when it could not be asked.
  recordFailed($errs): the read failed for a reason other than a plain 404. Defs only, no single quote and no `#`.
*/}}
{{- define "portal.marketplaceApprovedDefs" -}}
def sameDigest($a; $b):
  def form: (. // "") | tostring | . as $s | (ascii_downcase | ltrimstr("sha256:")) as $h | if ($h | test("^[a-f0-9]{64}$")) then "sha256:" + $h else $s end;
  ($a | form) as $x | $x != "" and $x == ($b | form);
def approvedHere($recs; $ro; $name; $digest):
  (([ ($recs // [])[] | objects | select(.name == ("blueprint-record-" + $name)) ] | first // {}) | (.data // {})) as $rd
  | (($rd["approved.digest"] // "") | tostring) as $ad
  | ((($rd["approved.by"] // "") | tostring) != "" and $ad != "" and sameDigest($ad; $digest));
def errCodeOf:
  (if type == "object" then . else { message: tostring } end) as $o
  | (($o.code // 0) | if type == "number" then . else 0 end) as $c
  | (($o.message // $o.error // "") | tostring) as $m
  | if $c != 0 then $c
    elif (($o.reason // "") == "NotFound") or ($m | test("not found"; "i")) then 404
    elif (($o.reason // "") == "Forbidden") or ($m | test("forbidden"; "i")) then 403
    else 0 end;
def errMentions($rn):
  (($rn + "([^-a-z0-9]|$)")) as $re
  | if type == "object" then (((.details.name // "") == $rn) or ((.message // "") | tostring | test($re)))
    else (tostring | test($re)) end;
def accessAnswer($v): (($v // []) | if type == "array" then . else [.] end | flatten | map(objects) | first | (if type == "object" and has("allowed") then .allowed else null end));
def approvalErrs($errs): [ [ $errs // [] ] | flatten[] | select(. != null and . != "") ];
def recordFailed($errs): approvalErrs($errs) as $a | (($a | length) > 0 and ($a | map(errCodeOf) | any(. != 404)));
def approvalState($recs; $errs; $name):
  ("blueprint-record-" + $name) as $rn
  | if any(($recs // [])[]?; type == "object" and .name == $rn) then "found"
    else approvalErrs($errs) as $all
      | [ $all[] | select(errMentions($rn)) | errCodeOf ] as $mine
      | [ $all[] | select((tojson | contains("blueprint-record-")) | not) ] as $other
      | if ($mine | length) > 0 then (if all($mine[]; . == 404) then "none" elif any($mine[]; . == 403) then "denied" else "unknown" end)
        elif ($other | length) > 0 then (if any($other[]; errCodeOf == 403) then "denied" else "unknown" end)
        else "none" end end;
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

{{/*
  portal.installedDigestDefs: the digest of the version that is INSTALLED, which an approval is compared with. installedDigest($chart; $entryDigest; $version; $rd): $chart is the definition's spec.chart
  ({url, digest, archiveDigest}) with readDigest, the manifest digest core-provider recorded for the OCI chart it read (status.chartImages.chartDigest), $entryDigest the catalog entry's digest of that version, $rd the onboarding record's data ({} when there is none). In this order:
    1. the digest the definition pins (digest or archiveDigest, or @sha256: at the end of its address);
    2. for a chart that is not an OCI one, the catalog entry's digest. An OCI chart is approved at the digest of its OCI manifest, the catalog lists the digest of the archive: two digests of one chart;
    3. for an OCI chart the digest that was read (readDigest): a tag can be moved, the recorded digest is the chart that is here;
    4. nothing recorded: the approved digest, when the record says the approval is for exactly this version;
    5. "" when the record names no approved version, or its submission is this version (the reader then takes the digest the record pins), and "-", equal to nothing, when the record is about other versions.
  Defs only, no single quote and no `#`.
*/}}
{{- define "portal.installedDigestDefs" -}}
def installedDigest($chart; $entryDigest; $version; $rd):
  (($chart.url // "") | tostring) as $u
  | ([ $chart.digest, $chart.archiveDigest ] | map((. // "") | tostring | select(. != "")) | first // "") as $pin
  | (($rd["approved.version"] // "") | tostring) as $av
  | if $pin != "" then $pin
    elif ($u | test("@sha256:[a-fA-F0-9]{64}$")) then ($u | sub("^.*@"; ""))
    elif (($u | startswith("oci://")) | not) and (($entryDigest // "") != "") then ($entryDigest | tostring)
    elif ($u | startswith("oci://")) and (($chart.readDigest // "") != "") then ($chart.readDigest | tostring)
    elif $av != "" and $av == ($version | tostring) and (($rd["approved.digest"] // "") != "") then ($rd["approved.digest"] | tostring)
    elif $av == "" or (($rd["chart.version"] // "") | tostring) == ($version | tostring) then ""
    else "-" end;
{{- end -}}
