{{/*
  portal.conditionRowsDefs: the composition's conditions as the card draws them, ONE source for the two widgets that share them
  (list-composition-detail-conditions: the rows that lead; collapse-composition-detail-conditions-rest: the rest behind one line).
  Needs portal.readyReasonDefs (isConvergingFalse, compDisplay) and portal.reasonActionsDefs (compositionReasonAction) ahead of it.

  Input: the composition-detail answer. Output (conditionRows): one row per condition, sorted Ready, Synced, Workload, then the order given:
    type, status (the True/False/Unknown word, kept), title ("Type · Reason"), description (the condition's own message, verbatim, English),
    since ({date:<instant>} the browser writes), tone, top (true: the row leads), and, only on a row that leads and is not healthy or
    paused, hint and hintKey (the sentence core-provider words for that type, status and reason, from the same table the failure notes use).
  tone: Ready and Workload by their verdict (False failed, red, unless Ready's reason converges: orange); every OTHER condition by core-provider's own
  `display` for it (compDisplay: error red, warning orange, info gray, none green when True; a False with no row there is info, never red); ReconcilePaused
  is paused (gray); an Unknown is unknown (gray). A condition that could not be checked is never red. top: Ready and Synced always (the two every
  page reads first), and every row whose tone is failed, error, warning or converging.
  Defs only. No double brace anywhere, so it can open a jq program.
*/}}
{{- define "portal.conditionRowsDefs" -}}
def workloadRows: (.conditions // []) as $c
  | (if (.workloadHealthy == true) and (($c | map(.type) | index("Workload")) == null) then [ { type: "Workload", status: "True", reason: "Healthy" } ] else [] end)
  + (if (.workloadHealthy == null) and (($c | map(.type) | index("Workload")) == null) and (((.rollout.phase // "") | tostring) as $ph | ["submitted", "accepted", "installing", "converging", "failed"] | any(. == $ph)) then [ { type: "Workload", status: "Unknown", reason: "NotEvaluated", notEvaluated: true, nothingRunning: (((.rollout.stages // []) | any(.key == "installed" and .state == "done")) | not) } ] else [] end);
def conditionTone: (.status | tostring) as $s | (.reason // "") as $r
  | if $r == "ReconcilePaused" then "paused"
    elif .type == "Ready" and $s == "False" and ($r | isConvergingFalse) then "converging"
    elif .type == "Ready" or .type == "Workload" then (if $s == "True" then "healthy" elif $s == "False" then "failed" else "unknown" end)
    else (compDisplay[.type + "/" + $s + "/" + $r]) as $d | (if $d == "error" or $d == "warning" or $d == "info" then $d elif $s == "True" then "healthy" elif $s == "False" then "info" else "unknown" end) end;
def conditionRows: ((.rollout.phase // "") == "failed" and (((.failure.message // "") != "") or ((.failure.lastError // "") != ""))) as $toldAbove
  | (((.conditions // []) + workloadRows) | sort_by({Ready: 0, Synced: 1, Workload: 2}[.type] // 3))
  | map((.status | tostring) as $s | (.reason // "") as $r | conditionTone as $tone
    | (.type == "Ready" or .type == "Synced" or ($tone | IN("failed", "error", "warning", "converging"))) as $top
    | (compositionReasonAction) as $h
    | { type: .type, status: $s, title: (.type + (if ($r | length) > 0 then " · " + $r else "" end)), description: (.message // ""),
        since: (if ((.lastTransitionTime // "") | length) > 0 then "{date:" + .lastTransitionTime + "}" else "" end), tone: $tone, top: $top }
      + (if (.notEvaluated // false) then { title: "Workload · not evaluated", titleKey: "app.compositions.conditions.workload-not-evaluated" } + (if (.nothingRunning // false) then { description: "nothing is running yet", descriptionKey: "app.compositions.conditions.workload-nothing-running" } else {} end) else {} end)
      + (if $top and ($tone | IN("healthy", "paused") | not) and $h != null and (($h.action // "") != "") then { hint: $h.action, hintKey: ($h.actionKey // "") } else {} end)
      {{/* A failed Ready is told once: the Status card already prints its message and what to do. */}}
      + (if $toldAbove and .type == "Ready" and $tone == "failed" then { description: "The Status section says why and what to do.", descriptionKey: "app.compositions.conditions.told-in-status", hint: "", hintKey: "" } else {} end));
{{- end -}}
