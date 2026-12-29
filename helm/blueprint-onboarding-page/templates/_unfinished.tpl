{{/* WHICH SUBMITTED VERSIONS ARE NOT APPROVED, one definition for the onboarding start page ("Not finished yet") and the Approvals page.
     $records: [ { name, data } ] of the onboarding records; $sro: the data of blueprint-rollout ({} when there is none); $testsUnread: the test results could not be read;
     $viewer: the caller's username. The state is read from the record's own fields and the test results, never from a message's words. `rejected` and `approved` are the rules
     the Approve step applies. Waiting for approval first, then the newest submission first. `waits`: validated, the test passed, and nobody has decided. */}}
{{- define "blueprint-onboarding.unfinishedDefs" -}}
def unfinishedOf($records; $sro; $testsUnread; $viewer):
  def ustr: if type == "string" then . else "" end;
  [ ($records // [])[] | .name as $n | (.data // {}) as $d
         | (($d["chart.version"] // "") | ustr) as $cv
         | ((($d["chart.digest"] // $d["chart.archiveDigest"] // "")) | ustr) as $cd
         | select(((($d["approved.digest"] // "") | ustr) == $cd and $cd != "" and (($d["approved.version"] // "") | ustr) == $cv
                   and (($d["approved.metering"] // "") | ustr | if . == "" then "host" else . end) == (($d["chart.metering"] // "") | ustr | if . == "" then "host" else . end)
                   and (($d["approved.usage"] // "") | ustr) == (($d["chart.usage"] // "") | ustr)) | not)
         | ([ "by", "at", "version", "digest", "reason" ] | all(. as $k | (($d["rejected." + $k] // "") | ustr) != "") and (($d["rejected.digest"] // "") | ustr) == $cd) as $rejected
         | (($sro[$n + ".last-test"] // "") | ustr) as $last
         | ((($sro[$n + ".tested-digest"] // "") | ustr) == $cd and $cd != "") as $here
         | ((($d["validated.version"] // "") | ustr) == $cv and (($d["validated.digest"] // "") | ustr) == $cd and $cd != "") as $validated
         | (if $rejected then "rejected"
            elif $here and ($last | startswith("Failed")) then "failed"
            elif $validated and $here and ($last | startswith("Passed")) then (if $viewer != "" and (($d["chart.by"] // "") | ustr) == $viewer then "approve-mine" else "approve" end)
            elif $validated and $testsUnread then "unread"
            elif $validated then "sandbox"
            else "validate" end) as $s
         | (($d["chart.by"] // "") | ustr) as $by
         | (($d["chart.at"] // "") | ustr) as $at
         | { name: $n, version: $cv, by: $by, at: $at,
             line: ([ ($cv | if . == "" then "" else "v" + . end), $by, (if ($at | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$")) then "{date:" + $at + "}" else "" end) ] | map(select(. != "")) | join(" · ")),
             state: ({ rejected: "Rejected", failed: "Sandbox test failed", approve: "Waiting for approval", "approve-mine": "Someone else has to approve it", sandbox: "Next: sandbox test", validate: "Next: validate" }[$s] // ""),
             stateKey: ({ rejected: "app.blueprint-onboarding.progress.state-rejected", failed: "app.blueprint-onboarding.progress.state-failed", approve: "app.blueprint-onboarding.progress.state-approve", "approve-mine": "app.blueprint-onboarding.progress.state-approve-mine", sandbox: "app.blueprint-onboarding.progress.state-sandbox", validate: "app.blueprint-onboarding.progress.state-validate" }[$s] // ""),
             color: ({ rejected: "red", failed: "red", approve: "orange" }[$s] // "gray"),
             step: (if $s == "rejected" or $s == "approve" or $s == "approve-mine" then "approve" elif $s == "validate" then "validate" else "sandbox" end),
             waits: ($s == "approve" or $s == "approve-mine"),
             resumable: (if $s == "approve" or $s == "sandbox" or $s == "validate" then "true" else "false" end),
             openable: (if $s == "approve-mine" or $s == "unread" then "true" else "false" end),
             explained: (if $s == "rejected" or $s == "failed" then "true" else "false" end) } ]
| sort_by(.at) | reverse | (map(select(.waits)) + map(select(.waits | not)));
{{- end -}}
