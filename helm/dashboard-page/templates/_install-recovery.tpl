{{/* COPIED FROM helm/compositions-page/templates/_install-recovery.tpl so this chart can include portal.installRecoveryDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.installRecoveryDefs: the automatic retries of a composition's first install (core-provider #636,
  core-provider > 2.13.128), shown only while the composition is not Ready (decided 2026-11-23). Approved
  mockup: https://claude.ai/artifact/6yK98K3k8CGHzeZEGewt3f

  Input: the composition. status.installRecovery {kind, lastAt, count, reason, message, revision} counts
  RETRIES, interrupted attempts included, and is never reset; status.installFailures {count, lastAt,
  lastError} counts consecutive failures and is removed on success. So the line says "retried", never
  "failed N times" (Ready's own message says that, and the numbers differ). Neither field, or a Ready
  composition, gives "". The error is the chart's own, verbatim, and only once core-provider itself calls
  the install failing (Ready reason InstallFailing, from the third failure).

  The same facts as arguments of a catalog message (installRetryParts: count, hasAt, at as a {moment:} token the browser writes, reason), so the sentence is the catalog's and never a pre-rendered English one: installRetryLine stays as the literal fallback.
  installErrorLine is the chart's own error, verbatim, without a leading "Last error: " (the label above it says so), so it is not translated and has no key.

  Defs only, one line each, no single quote.
*/}}
{{- define "portal.installRecoveryDefs" -}}
def installReady: [ (.status.conditions // [])[]? | select(.type == "Ready") ] | first; def installRetried: (.status.installRecovery // {}) as $r | if (installReady.status // "") == "True" then null elif (($r | type) == "object") and (($r.count | type) == "number") and $r.count > 0 then $r else null end; def installRetryAt: try (fromdateiso8601 | ((strftime("%d") | tonumber | tostring) + " " + strftime("%b %H:%M") + " UTC")) catch ""; def installRetryLine: installRetried as $r | if $r == null then "" else ((($r.lastAt // "") | tostring) | installRetryAt) as $at | "Install retried " + (if $r.count == 1 then "once" else (($r.count | tostring) + " times") end) + (if $at == "" then "" elif $r.count == 1 then (", on " + $at) else (", last on " + $at) end) + "." + (if $r.reason == "Failed" then " The attempt before it failed." elif $r.reason == "Interrupted" then " The attempt before it was interrupted." else "" end) end; def installRetryParts: installRetried as $r | if $r == null then null else ((($r.lastAt // "") | tostring) | installRetryAt) as $at | { count: $r.count, hasAt: (if $at == "" then "no" else "yes" end), at: (if $at == "" then "" else ("{moment:" + (($r.lastAt // "") | tostring) + "}") end), reason: (if $r.reason == "Failed" then "failed" elif $r.reason == "Interrupted" then "interrupted" else "other" end) } end; def installErrorLine: if installRetried == null or (installReady.reason // "") != "InstallFailing" then "" else ((.status.installFailures // {}) | if type == "object" then ((.lastError // "") | tostring) else "" end) as $e | if $e == "" then "" else ($e | ltrimstr("Last error: ")) end end;
def verbatimBlock: if . == "" then "" else . as $t | ([ $t | scan("`+") | length ] | max // 0) as $n | ([ $n + 1, 3 ] | max) as $k | ([ range($k) ] | map("`") | join("")) as $f | $f + "\n" + $t + "\n" + $f end;
{{- end -}}
