{{/* COPIED FROM helm/portal/templates/_blueprint-evidence.tpl so the blueprint page and the Marketplace entry page say the certification evidence from ONE source (a define lives in the chart that declares it). */}}
{{/*
  portal.blueprintEvidenceDefs: ONE reader of a blueprint's certification evidence, used by the blueprint page and by the Marketplace entry page.

  blueprintEvidenceOf($bpName; $e; $want): over the RESTAction's dict (`record`, `recordError`, `rollout`, `rolloutError`: the blueprint's own onboarding record
  `blueprint-record-<name>` and the rollout ConfigMap, both read as the caller), for the catalog entry $e of THIS version, whose package digest is $want
  ("" = the digest the record itself pins: chart.digest, or chart.archiveDigest for an https chart). Every criterion is judged against the digest of the version shown: a record or test made at another digest
  is Not met, never evidence for this version. Returns { groups, rows, recState, cd, approvedHere, levelHidden, certified, rd, apd, apb } (the record's data and the approval's digest and author, for the readers that say a version waits for approval).
  sameDigest($a; $b): the catalog index carries an archive digest as bare hex, the onboarding record writes sha256:<hex> (_onboard-state.tpl), so both sides are read in one form: 64 hex digits, with or
  without sha256: before them, in either case, are the same digest. Any other text counts only as it is written, and an empty one equals nothing.
  Needs errCause (portal.readFailureDefs). Defs only; no single quote.
*/}}
{{- define "portal.blueprintEvidenceDefs" -}}
def sameDigest($a; $b):
  def form: (. // "") | tostring | . as $s | (ascii_downcase | ltrimstr("sha256:")) as $h | if ($h | test("^[a-f0-9]{64}$")) then "sha256:" + $h else $s end;
  ($a | form) as $x | $x != "" and $x == ($b | form);
def blueprintEvidenceOf($bpName; $e; $want):
{{/* EVIDENCE (BPD-2): what exists today for "Approved here": the onboarding record (validated.*, approved.*, chart.digest) and the
         rollout ConfigMap (last-test, tested-digest, tested-contract). Each criterion is Met, Not met or No evidence, with the value found
         and the field it came from. "Krateo certified" has no row at all until the catalog carries publisher evidence (krateo-blueprints/charts#105):
         a row reading "not available" would be read as "not certified". The contract is shown apart: it is not a criterion.
         Not shown when the caller may read neither the record nor the rollout (a refusal), only when it is known or none. */}}
    ((.recordError // null) | if . == null then [] else [ [.] | flatten[] | objects | (.code // empty) ] end) as $recCodes
    | ((.record // null) | if type == "object" and .kind == "ConfigMap" then . else null end) as $rec
    | (($recCodes | length) > 0 and all($recCodes[]; . == 403)) as $recDenied
    | (if $rec != null then "found" elif ($recCodes | index(404)) != null then "none" elif ((.recordError // null) | errCause) != "" then "unreadable" else "none" end) as $recState
    | (($rec.data // {}) | if type == "object" then . else {} end) as $rd
    {{/* WHO REJECTED stays in the answer only for a caller who may patch the records (the mayDecide access stage of the page's RESTAction); no answer is no name. */}}
    | (((.mayDecide // null) | if type == "object" then (.allowed == true) else false end)) as $mayDecide
    | ((.rollout // {}) | if type == "object" then . else {} end) as $ro
    | (if ($want | tostring) != "" then ($want | tostring) else (($rd["chart.digest"] // $rd["chart.archiveDigest"] // "") | tostring) end) as $chd
    {{/* APPROVED HERE is the approval's own digest equal to the ENTRY's digest (approved.digest = the catalog entry's digest); chart.digest only says what has been submitted, and a
         new submission leaves approved.* untouched. The record guard never lets anybody approve without a validation, a passed sandbox test and a second person for exactly that
         digest, so for such an entry (the approval not by the one who submitted it, and no sandbox test AT this digest that failed: that is said as it is) the three rows stay and say what was true at the approval: with their own dates while validated.digest / tested-digest still are the entry's
         digest, else undated, "checked before the approval". An entry that is not the approved one is read against the digest of the version shown, as before. */}}
    | (($rd["approved.digest"] // "") | tostring) as $apd
    | (($rd["approved.by"] // "") | tostring) as $apb
    | (($e.digest // "") | tostring) as $ed
    | ($apb != "" and $apd != "" and sameDigest($apd; $ed)) as $atApproval
    | (if $atApproval then $apd else $chd end) as $cd
    | (($rd["chart.by"] // "") | tostring) as $cby
    {{/* REJECTED at THIS version: all five rejected.* keys present and rejected.digest equal to the digest of the entry shown (the onboarding page's own rule). A new submission removes the keys, so
         a version submitted again shows nothing; a rejection of another digest says nothing here. Only the date is shown: the name and the reason stay on the onboarding page. */}}
    | (([ "rejected.by", "rejected.at", "rejected.version", "rejected.digest", "rejected.reason" ] | all(.[]; (($rd[.] // "") | tostring) != "")) and sameDigest($rd["rejected.digest"]; $ed)) as $rejected
    | ((.rolloutError // null) | if . == null then [] else [ [.] | flatten[] | objects | (.code // empty) ] end) as $roCodes
    | ((($roCodes | index(401)) != null) or (($roCodes | index(403)) != null)) as $rolloutHidden
    {{/* The rollout was asked for and failed for a reason other than permission or "not found" (a 404 is "no test yet"): what only it can say is unread, never "none" or "not". */}}
    | (((.rolloutError // null) != null) and ($rolloutHidden | not) and (($roCodes | length) == 0 or any($roCodes[]; . != 404))) as $roFailed
    | (($ro[$bpName + ".last-test"] // "") | tostring) as $lt
    | (($ro[$bpName + ".tested-digest"] // "") | tostring) as $td
    {{/* A time in a sentence is a token the browser writes in the viewer's zone ("5 Dec"), never a date cut from the ISO text; a value
         that is not a full RFC 3339 time (a bare date) stays as it is. */}}
    | def dateTok: if test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T") then "{date:" + . + "}" else .[0:10] end;
      def evRow($tk; $t; $st; $dk; $d; $dp; $src; $src_new):
        { title: $t, titleKey: $tk, source: $src, sourceNew: $src_new, detail: $d, detailKey: $dk, detailParams: $dp }
        + ({ met: { label: "Met", labelKey: "app.blueprints.detail.evidence-met", color: "green", icon: "fa-check" },
             not: { label: "Not met", labelKey: "app.blueprints.detail.evidence-not-met", color: "red", icon: "fa-xmark" },
             none: { label: "No evidence", labelKey: "app.blueprints.detail.evidence-none", color: "gray", icon: "fa-question" },
             unread: { label: "Could not be read", labelKey: "app.blueprints.detail.evidence-unread", color: "gray", icon: "fa-question" },
             hidden: { label: "Admins only", labelKey: "app.blueprints.detail.evidence-admins-only", color: "gray", icon: "fa-lock" } }[$st]);
      (if $recState != "found" then [ evRow("app.blueprints.detail.evidence-validated"; "Validated"; "none"; "app.blueprints.detail.evidence-norecord"; "No onboarding record."; {}; "blueprint-record-" + $bpName; false),
                                      evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "none"; "app.blueprints.detail.evidence-norecord"; "No onboarding record."; {}; "blueprint-rollout: last-test, tested-digest"; false),
                                      evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "none"; "app.blueprints.detail.evidence-norecord"; "No onboarding record."; {}; "blueprint-record-" + $bpName + ": approved.by"; false) ]
       else [
         (($rd["validated.digest"] // "") | tostring) as $vd
         | (if $atApproval and (sameDigest($vd; $cd) | not) then evRow("app.blueprints.detail.evidence-validated"; "Validated"; "met"; "app.blueprints.detail.evidence-before-approval"; "Checked before the approval."; {}; "blueprint-record-" + $bpName + ": approved.*"; false)
            elif sameDigest($vd; $cd) and ((($rd["validated.by"] // "") | tostring) == "" or (($rd["validated.at"] // "") | tostring) == "") then evRow("app.blueprints.detail.evidence-validated"; "Validated"; "met"; ""; ""; {}; "blueprint-record-" + $bpName + ": validated.*"; false)
            elif sameDigest($vd; $cd) then evRow("app.blueprints.detail.evidence-validated"; "Validated"; "met"; "app.blueprints.detail.evidence-validated-met"; ("Digest pinned and the chart renders. " + (($rd["validated.by"] // "") | tostring) + ", " + (($rd["validated.at"] // "") | tostring | dateTok)); { by: (($rd["validated.by"] // "") | tostring), at: (($rd["validated.at"] // "") | tostring | dateTok) }; "blueprint-record-" + $bpName + ": validated.*"; false)
            elif $vd != "" then evRow("app.blueprints.detail.evidence-validated"; "Validated"; "not"; "app.blueprints.detail.evidence-validated-moved"; "It was validated at another digest."; {}; "blueprint-record-" + $bpName + ": validated.digest"; false)
            else evRow("app.blueprints.detail.evidence-validated"; "Validated"; "none"; "app.blueprints.detail.evidence-validated-none"; "Not validated yet."; {}; "blueprint-record-" + $bpName + ": validated.*"; false) end),
         (if $atApproval and ($lt == "" or (sameDigest($td; $cd) | not)) then evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "met"; "app.blueprints.detail.evidence-before-approval"; "Checked before the approval."; {}; "blueprint-record-" + $bpName + ": approved.*"; false)
          elif $roFailed then evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "unread"; "app.blueprints.detail.evidence-sandbox-unread"; "The sandbox test could not be checked right now: the rollout record could not be read."; {}; "blueprint-rollout: last-test, tested-digest"; false)
          elif $rolloutHidden then evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "hidden"; "app.blueprints.detail.evidence-sandbox-admins"; "Visible to platform admins."; {}; "blueprint-rollout: last-test, tested-digest"; false)
          elif ($lt | startswith("Passed")) and sameDigest($td; $cd) then (($lt | split(";") | .[2] // "" | if test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T") then dateTok else "" end) as $at
            | evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "met"; (if $at == "" then "app.blueprints.detail.evidence-sandbox-met" else "app.blueprints.detail.evidence-sandbox-met-at" end); ("The sandbox install passed at this digest" + (if $at == "" then "." else ", " + $at end)); (if $at == "" then {} else { at: $at } end); "blueprint-rollout: last-test · tested-digest"; false))
          elif ($lt | startswith("Passed")) and $td != "" and (sameDigest($td; $cd) | not) then evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "not"; "app.blueprints.detail.evidence-sandbox-moved"; "The sandbox test was made at another digest."; {}; "blueprint-rollout: last-test · tested-digest"; false)
          elif $lt != "" then evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "not"; "app.blueprints.detail.evidence-sandbox-not"; "The last sandbox test did not pass at this digest."; {}; "blueprint-rollout: last-test · tested-digest"; false)
          else evRow("app.blueprints.detail.evidence-sandbox"; "Tested in the sandbox"; "none"; "app.blueprints.detail.evidence-sandbox-none"; "Not sandbox-tested yet."; {}; "blueprint-rollout: last-test · tested-digest"; false) end),
         ((($rd["approved.by"] // "") | tostring) as $ab | (($rd["approved.digest"] // "") | tostring) as $ad
          | if $atApproval and $ab != $cby and (($rd["approved.at"] // "") | tostring) != "" then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "met"; "app.blueprints.detail.evidence-second-approved"; ("Approved by " + $ab + ", " + (($rd["approved.at"] // "") | tostring | dateTok) + "."); { by: $ab, at: (($rd["approved.at"] // "") | tostring | dateTok) }; "blueprint-record-" + $bpName + ": approved.*"; false)
            elif $rejected then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "not"; (if $mayDecide then "app.blueprints.detail.evidence-second-rejected" else "app.blueprints.detail.evidence-second-rejected-why" end); (if $mayDecide then ("Rejected on " + (($rd["rejected.at"] // "") | tostring | dateTok) + ".") else ("Rejected on " + (($rd["rejected.at"] // "") | tostring | dateTok) + ". Reason: " + (($rd["rejected.reason"] // "") | tostring)) end); (if $mayDecide then { date: (($rd["rejected.at"] // "") | tostring | dateTok) } else { date: (($rd["rejected.at"] // "") | tostring | dateTok), reason: (($rd["rejected.reason"] // "") | tostring) } end); "blueprint-record-" + $bpName + ": rejected.*"; false)
            elif $ab != "" and sameDigest($ad; $cd) and $cby == "" then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "met"; ""; ""; {}; "blueprint-record-" + $bpName + ": approved.by"; false)
            elif $ab != "" and sameDigest($ad; $cd) and $ab != $cby then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "met"; "app.blueprints.detail.evidence-second-met"; ("Approved by " + $ab + ", submitted by " + $cby + "."); { by: $ab, submitter: $cby }; "blueprint-record-" + $bpName + ": approved.by"; false)
            elif $ab != "" and (sameDigest($ad; $cd) | not) then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "not"; "app.blueprints.detail.evidence-second-moved"; "It was approved at another digest."; {}; "blueprint-record-" + $bpName + ": approved.by"; false)
            elif $ab != "" then evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "not"; "app.blueprints.detail.evidence-second-not"; "The approval is not by a second person at this digest."; {}; "blueprint-record-" + $bpName + ": approved.by"; false)
            else evRow("app.blueprints.detail.evidence-second"; "Approved by a second person"; "none"; "app.blueprints.detail.evidence-second-none"; "Not approved yet."; {}; "blueprint-record-" + $bpName + ": approved.by"; false) end) ]
       end) as $approvedRows
    | ([ $approvedRows[] | select(.color == "green") ] | length) as $approvedMet
    | (($approvedMet == 3)) as $approvedHere
    | (($rolloutHidden and ($approvedHere | not) and $recState == "found")) as $levelHidden
    {{/* KRATEO CERTIFIED (the data contract): `certified: "true"` on the CATALOG ENTRY of the installed version, written at each catalog rebuild only after
         the attestation is verified (absent means not certified; revocation is delisting). A certified blueprint is supported for good: there is no support window. The claim is the catalog's, so everyone who can see the blueprint sees it, whatever they may read of the onboarding records. */}}
    | (((($e.certified // "") | tostring) == "true")) as $certified
    | (if $certified then [ { title: "Real install test passed", titleKey: "app.blueprints.detail.evidence-install-test", color: "green", icon: "fa-check", label: "Met", labelKey: "app.blueprints.detail.evidence-met",
                              detail: "Verified by Krateo when the catalog was built.", detailKey: "app.blueprints.detail.evidence-krateo-detail", source: "catalog entry: certified" } ]
       else [] end) as $krateoRows
    {{/* The panel is GROUPED as the canvas draws it: a head per badge with its criteria, the blueprint contract apart, the rule under it. Krateo certified is the
         catalog entry's `certified` (R8: earned by the install test, read from the entry, no support window), so its one criterion is that test; criteria whose data does
         not exist (a test report link, who owns the repository) are not drawn. */}}
    | (((if $cd != "" then $cd else $ed end) as $cmpD
         | (($ro | has($bpName + ".tested-contract")) and (($ro[$bpName + ".tested-contract"] // "") | tostring) == "v2") as $v2rec
         | (($v2rec and sameDigest($td; $cmpD))) as $v2
         | ($roFailed or ($v2rec and $cmpD == "")) as $cUnread
         | { title: "Blueprint contract", titleKey: "app.blueprints.detail.evidence-contract", color: (if $v2 then "green" else "gray" end), icon: (if $v2 then "fa-check" elif $cUnread then "fa-question" else "fa-minus" end),
             label: (if $v2 then "Follows contract v2" elif $cUnread then "Could not be read" elif $v2rec then "Does not follow the contract" else "No contract recorded" end),
             labelKey: (if $v2 then "app.blueprints.detail.evidence-contract-v2" elif $cUnread then "app.blueprints.detail.evidence-contract-unread" elif $v2rec then "app.blueprints.detail.evidence-contract-not-followed" else "app.blueprints.detail.evidence-contract-none" end),
             detail: (if $v2 then "Proven for this digest. Separate from certification." elif $cUnread then "The contract could not be checked right now: a record it needs could not be read." elif $v2rec then "The contract was proven for another digest of this blueprint." else "The contract version is recorded when a blueprint is installed and tested here; nothing is recorded for this one. This is neutral: adherence is optional." end),
             detailKey: (if $v2 then "app.blueprints.detail.evidence-contract-v2-detail" elif $cUnread then "app.blueprints.detail.evidence-contract-unread-detail" elif $v2rec then "app.blueprints.detail.evidence-contract-other-detail" else "app.blueprints.detail.evidence-contract-not-followed-detail" end),
             source: ("blueprint-rollout: " + $bpName + ".tested-contract") })) as $contractRow
    | { krateo: (if $certified then { head: { titleKey: "app.blueprints.detail.evidence-head-krateo", params: { met: 1, total: 1 }, color: "green" }, rows: $krateoRows }
                 else { head: { titleKey: "app.blueprints.detail.evidence-head-krateo-not", params: {}, color: "gray" },
                        {{/* Which check is missing: the one criterion there is, with no evidence (not a failed one). */}}
                        rows: [ evRow("app.blueprints.detail.evidence-install-test"; "Real install test passed"; "none"; "app.marketplace.detail.cert-krateo-value-no"; "No install test recorded for this version"; {}; "catalog entry: certified"; false) ] } end),
        approved: (if $recState == "unreadable" then (if $recDenied then null else { head: { titleKey: "app.blueprints.detail.evidence-record-unread", params: {}, color: "gray" }, rows: [] } end)
                   elif $approvedHere then { head: { titleKey: "app.blueprints.detail.evidence-head-approved", params: { met: 3, total: 3 }, color: "green" }, rows: $approvedRows }
                   elif $roFailed and $recState == "found" then { head: { titleKey: "app.blueprints.detail.evidence-head-approved-unread", params: {}, color: "gray" }, rows: $approvedRows }
                   elif $levelHidden then { head: { titleKey: "app.blueprints.detail.evidence-head-approved-not-known", params: {}, color: "gray" }, rows: $approvedRows }
                   else { head: { titleKey: "app.blueprints.detail.evidence-head-approved-not", params: { met: $approvedMet, total: 3 }, color: "gray" }, rows: $approvedRows } end),
        contract: (if $rolloutHidden then null else $contractRow end) } as $evGroups
    | { groups: $evGroups, rows: ($krateoRows + (if $recState == "unreadable" then [] else $approvedRows end) + (if $rolloutHidden then [] else [ $contractRow ] end)), recState: $recState, recDenied: $recDenied, cd: $cd, approvedHere: $approvedHere, rejected: $rejected, levelHidden: $levelHidden, certified: $certified, rd: (if $mayDecide then $rd else ($rd | del(."rejected.by")) end), apd: $apd, apb: $apb };
{{- end -}}
{{/*
  portal.blueprintEvidenceWidgets: the certification evidence PANEL (a Card, three heads, three lists, the rule), the same eight widgets for the blueprint page and the
  Marketplace entry page. Input: a dict with ctx (the chart's root), prefix (the widgets are named <prefix>-evidence-*; the card card-<prefix>-evidence), api (the RESTAction
  they read, which carries `evidence`), extras (the keyExtras list, as flow YAML) and eyebrow (false = the card's title in the page's own heading style, not small capitals; default true), note (the name of one more Paragraph, drawn after the Approved list; empty = none) with noteHideWhen (a jq condition, on the page's answer, under which it is left out) and onboard (true where the page offers the onboarding button, named blueprint-detail-onboard).
*/}}
{{- define "portal.blueprintEvidenceWidgets" -}}
{{- $p := .prefix }}{{- $api := .api }}{{- $extras := .extras }}{{- $ns := .ctx.Values.namespace }}{{- $onboard := .onboard }}{{- $note := (default "" .note) }}{{- $noteHideWhen := (default "false" .noteHideWhen) }}{{- $eyebrow := (ternary .eyebrow true (hasKey . "eyebrow")) }}
{{/* The certification evidence (the canvas's grouped panel): each badge the blueprint holds with the criteria under it, the value found for each, then the blueprint contract
     apart (it is not a criterion), and the rule for how a level is earned. Krateo certified is the catalog entry's own claim (R8: the install test, no support window).
     Mounted only when the caller may read the evidence: a caller refused both reads sees no panel rather than a wrong one. */}}
kind: Card
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: card-{{ $p }}-evidence
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    title: Certification evidence
    titleKey: app.blueprints.detail.evidence-title
{{- if $eyebrow }}
    titleVariant: eyebrow
{{- end }}
    variant: outlined
    allowedResources:
      - listies
      - paragraphs
      - buttons
    items:
      - resourceRefId: listy-{{ $p }}-evidence-approved
  {{/* GROUPED (the canvas): the Krateo certified head and its criteria, the Approved here head and its criteria, the blueprint contract apart, the rule, and, while the
       platform offers onboarding (a caller who may install, no onboarding record yet), the way to it. A group whose data cannot be read is not drawn. */}}
  widgetDataTemplate:
    {{/* The Marketplace entry page on the new list says "Tests and certification" (evidence.words, set by marketplace-detail); the blueprint page keeps its words. */}}
    - forPath: titleKey
      expression: '${ if (.evidence.words // "") == "levels" then "app.marketplace.detail.evidence-title-tests" else "app.blueprints.detail.evidence-title" end }'
    - forPath: items
      expression: '${ (if (.evidence.groups.tested // null) != null then [ { resourceRefId: "paragraph-{{ $p }}-evidence-head-tested" } ] + (if ((.evidence.groups.tested.rows // []) | length) > 0 then [ { resourceRefId: "listy-{{ $p }}-evidence-tested" } ] else [] end) else [] end) + [ { resourceRefId: "paragraph-{{ $p }}-evidence-head-krateo" } ] + (if ((.evidence.groups.krateo.rows // []) | length) > 0 then [ { resourceRefId: "listy-{{ $p }}-evidence-krateo" } ] else [] end)
        + (if (.evidence.groups.approved // null) != null then [ { resourceRefId: "paragraph-{{ $p }}-evidence-head-approved" } ] + (if ((.evidence.groups.approved.rows // []) | length) > 0 then [ { resourceRefId: "listy-{{ $p }}-evidence-approved" } ] else [] end) else [] end)
{{- if $note }}
        + (if ({{ $noteHideWhen }}) then [] else [ { resourceRefId: "{{ $note }}" } ] end)
{{- end }}
        + (if (.evidence.groups.contract // null) != null then [ { resourceRefId: "paragraph-{{ $p }}-evidence-contract-head" }, { resourceRefId: "listy-{{ $p }}-evidence-contract" } ] else [] end) + [ { resourceRefId: "paragraph-{{ $p }}-evidence-rule" } ]
{{- if $onboard }}
        + (if (.onboard.show // false) then [ { resourceRefId: "blueprint-detail-onboard" } ] else [] end) }'
{{- else }} }'
{{- end }}
  resourcesRefs:
    items:
      - id: paragraph-{{ $p }}-evidence-head-tested
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-head-tested
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
      - id: listy-{{ $p }}-evidence-tested
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-tested
        namespace: {{ $ns }}
        resource: listies
        verb: GET
      - id: paragraph-{{ $p }}-evidence-head-krateo
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-head-krateo
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
      - id: listy-{{ $p }}-evidence-krateo
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-krateo
        namespace: {{ $ns }}
        resource: listies
        verb: GET
      - id: paragraph-{{ $p }}-evidence-head-approved
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-head-approved
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
      - id: listy-{{ $p }}-evidence-approved
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-approved
        namespace: {{ $ns }}
        resource: listies
        verb: GET
      - id: paragraph-{{ $p }}-evidence-contract-head
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-contract-head
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
      - id: listy-{{ $p }}-evidence-contract
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-contract
        namespace: {{ $ns }}
        resource: listies
        verb: GET
      - id: paragraph-{{ $p }}-evidence-rule
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $p }}-evidence-rule
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
{{- if $note }}
      - id: {{ $note }}
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: {{ $note }}
        namespace: {{ $ns }}
        resource: paragraphs
        verb: GET
{{- end }}
{{- if $onboard }}
      - id: blueprint-detail-onboard
        apiVersion: widgets.templates.krateo.io/v1beta1
        name: blueprint-detail-onboard
        namespace: {{ $ns }}
        resource: buttons
        verb: GET
{{- end }}
---
{{/* card.{{ $p }}-evidence: the head of the TEST LEVEL group (Tested · beta, or Test expired on a date), from the published list: the page's `evidence.groups.tested`, drawn only when the list says a level. */}}
kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-head-tested
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    text: ""
    textKey: ""
    strong: true
  widgetDataTemplate:
    - forPath: textKey
      expression: '${ .evidence.groups.tested.head.titleKey // "app.marketplace.level.tested-alpha" }'
    - forPath: textParams
      expression: '${ .evidence.groups.tested.head.params // {} }'
    - forPath: type
      expression: '${ if (.evidence.groups.tested.head.color // "") == "green" then "success" else "secondary" end }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the test level group: the test with its day, the last valid day and the version ({{ $p }}'s evidence.groups.tested). The words are catalog keys with params. */}}
kind: Listy
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-tested
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    itemTemplate:
      iconVariant: inline
      icon: '{icon}'
      primaryText: '{title}'
      primaryTextKeyField: titleKey
      primaryTextParamsField: titleParams
      {{/* "Name · Met" on the title's own line, the value found under it. */}}
      {{/* the record the row was read from */}}
      trailingText: '{source}'
      subPrimaryText: '{label}'
      subPrimaryPlacement: inline
      subPrimaryTextKeyField: labelKey
      subSecondaryText: '{detail}'
      subSecondaryTextKeyField: detailKey
      subSecondaryTextParamsField: detailParams
      subSecondaryPlacement: left
      color:
        value: '{color}'
        map:
          green: green
          orange: orange
          red: red
        default: gray
    dataSource: []
  widgetDataTemplate:
    - forPath: dataSource
      expression: '${ .evidence.groups.tested.rows // [] }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the head of the krateo group: the badge and how many of its criteria are met ("Approved here · 3 of 3 criteria met").
     Its sentence is the key {{ $p }} emits in evidence.groups.krateo.head. */}}
kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-head-krateo
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    text: ""
    textKey: ""
    strong: true
  widgetDataTemplate:
    - forPath: textKey
      expression: '${ .evidence.groups.krateo.head.titleKey // "" }'
    - forPath: textParams
      expression: '${ .evidence.groups.krateo.head.params // {} }'
    - forPath: type
      expression: '${ if (.evidence.groups.krateo.head.color // "") == "green" then "success" else "secondary" end }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the krateo group: each criterion with its name, Met / Not met / No evidence and the value found
     ({{ $p }}'s evidence.groups.krateo). The words are catalog keys with params. */}}
kind: Listy
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-krateo
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    itemTemplate:
      iconVariant: inline
      icon: '{icon}'
      primaryText: '{title}'
      primaryTextKeyField: titleKey
      primaryTextParamsField: titleParams
      {{/* "Name · Met" on the title's own line, the value found under it. */}}
      {{/* the record the row was read from */}}
      trailingText: '{source}'
      subPrimaryText: '{label}'
      subPrimaryPlacement: inline
      subPrimaryTextKeyField: labelKey
      subSecondaryText: '{detail}'
      subSecondaryTextKeyField: detailKey
      subSecondaryTextParamsField: detailParams
      subSecondaryPlacement: left
      color:
        value: '{color}'
        map:
          green: green
          orange: orange
          red: red
        default: gray
    dataSource: []
  widgetDataTemplate:
    - forPath: dataSource
      expression: '${ .evidence.groups.krateo.rows // [] }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the head of the approved group: the badge and how many of its criteria are met ("Approved here · 3 of 3 criteria met").
     Its sentence is the key {{ $p }} emits in evidence.groups.approved.head. */}}
kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-head-approved
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    text: ""
    textKey: ""
    strong: true
  widgetDataTemplate:
    - forPath: textKey
      expression: '${ .evidence.groups.approved.head.titleKey // "" }'
    - forPath: textParams
      expression: '${ .evidence.groups.approved.head.params // {} }'
    - forPath: type
      expression: '${ if (.evidence.groups.approved.head.color // "") == "green" then "success" else "secondary" end }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the approved group: each criterion with its name, Met / Not met / No evidence and the value found
     ({{ $p }}'s evidence.groups.approved). The words are catalog keys with params. */}}
kind: Listy
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-approved
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    itemTemplate:
      iconVariant: inline
      icon: '{icon}'
      primaryText: '{title}'
      {{/* "Name · Met" on the title's own line, the value found under it. */}}
      {{/* the record the row was read from */}}
      trailingText: '{source}'
      subPrimaryText: '{label}'
      subPrimaryPlacement: inline
      subSecondaryText: '{detail}'
      subSecondaryPlacement: left
      color:
        value: '{color}'
        map:
          green: green
          red: red
        default: gray
    dataSource: []
  widgetDataTemplate:
    - forPath: dataSource
      expression: '${ .evidence.groups.approved.rows // [] }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the caption of the blueprint contract block, which is not a criterion of any badge. */}}
kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-contract-head
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  widgetData:
    text: Blueprint contract · separate from certification
    textKey: app.blueprints.detail.evidence-contract-head
    variant: eyebrow
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: the contract group: each criterion with its name, Met / Not met / No evidence and the value found
     ({{ $p }}'s evidence.groups.contract). The words are catalog keys with params. */}}
kind: Listy
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-contract
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    itemTemplate:
      iconVariant: inline
      icon: '{icon}'
      primaryText: '{label}'
      subPrimaryText: '{detail}'
      color:
        value: '{color}'
        map:
          green: green
          red: red
        default: gray
    dataSource: []
  widgetDataTemplate:
    - forPath: dataSource
      expression: '${ [ .evidence.groups.contract // empty ] }'
  resourcesRefs:
    items: []
---
{{/* card.{{ $p }}-evidence: how a level is earned, once, under the criteria: a badge is shown only when every criterion under it is met; everything
     else reads Community, and nothing is rated or counted. */}}
kind: Paragraph
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $p }}-evidence-rule
  namespace: {{ $ns }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ $extras }}
  apiRef:
    name: {{ $api }}
    namespace: {{ $ns }}
  widgetData:
    text: A badge is shown only when every criterion under it is met. Everything else reads Community. No ratings or install counts are used.
    textKey: app.blueprints.detail.evidence-rule
    type: secondary
    size: small
  widgetDataTemplate:
    {{/* On the Marketplace entry page with the new list, Community has one meaning: no test is recorded in the Marketplace list. */}}
    - forPath: textKey
      expression: '${ if (.evidence.words // "") == "levels" then "app.marketplace.detail.evidence-rule-community" else "app.blueprints.detail.evidence-rule" end }'
  resourcesRefs:
    items: []
{{- end -}}
