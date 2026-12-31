{{/* The jq that says where the nightly review stands: the banner under the header, whether a run is in
     progress, and what "Run review now" instantiates. ONE COPY for the two RESTActions that need it:
     review-run-state (what the banner and the Run review now button bind to) and platform-reviews (the
     page's own read). Include it after portal.reviewDefs (it calls rv_when, rv_dur and rv_not_read). */}}
{{- define "reviews.runStateDefs" -}}
def rs_cron($c): ($c // {}) | if type == "object" and (.kind // "") == "CronJob" and ((.metadata.name // "") != "") and (.spec.jobTemplate.spec != null) then . else null end;
def rs_last($items): ([ ($items // [])[] ] | sort_by(.status.startedAt // .metadata.creationTimestamp // "") | reverse | .[0] // null);
def rs_running($last): ($last != null and (($last.status.phase // "Pending") == "Running" or ($last.status.phase // "Pending") == "Pending"));
def rs_cronjob($cron): (if $cron == null then null else
  { name: $cron.metadata.name, namespace: ($cron.metadata.namespace // "{{ $.Release.Namespace }}"), uid: ($cron.metadata.uid // ""),
    jobTemplate: { metadata: ($cron.spec.jobTemplate.metadata // {}), spec: $cron.spec.jobTemplate.spec } } end);
def rs_banner($perr; $last; $cron; $rerr):
          if ($perr | test("404|not found|could not find"; "i")) then
            { kind: "notinstalled", type: "info", title: "The nightly review is not installed on this cluster",
              description: "Each night the review reads the last 24 hours of telemetry and agent sessions and proposes changes; nothing is applied until someone approves it. It is an optional component. Ask a platform administrator to install it; its proposals appear here after the first run." }
          elif ($perr | test("403|forbidden"; "i")) then
            { kind: "denied", type: "warning", title: "Your role cannot read review proposals",
              description: "Listing review.krateo.io proposals in this namespace was refused for your account. Ask a platform administrator to grant read access to proposals and reviewruns." }
          elif $perr != "" then
            { kind: "unread", type: "warning", title: "The review proposals could not be read",
              description: "Whether the nightly review is installed on this cluster is not known: the read was refused and the platform does not say why. Reload the page; if it stays, ask a platform administrator." }
          elif $rerr != "" then
            { kind: "runs-unread", type: "warning", title: "The review runs could not be read",
              description: "Whether a review has run, or is running now, is not known, so Run review now is off. Reload the page to read it again." }
          elif $last == null then
            { kind: (if $cron == null then "norun-ask" else "norun" end), type: "info", title: "No review has run yet",
              description: ("The nightly review reads the last 24 hours of this platform's telemetry and agent sessions. Its proposals appear here, and nothing is applied. "
                            + (if $cron == null then "Ask a platform administrator to run it, or wait for the nightly schedule." else "Run it now with Run review now above, or wait for the nightly schedule." end)) }
          elif (($last.status.phase // "Pending") == "Running" or ($last.status.phase // "Pending") == "Pending") then
            ([ ($last.status.steps // [])[] | select(.phase == "Running") | .name ][0] // "") as $step
            | { kind: (if $step == "" then "running" else "running-step" end), type: "info", title: ("A review is running: " + $last.metadata.name),
                params: { name: $last.metadata.name, started: ($last.status.startedAt | rv_when), step: $step, hasStep: (if $step == "" then "no" else "yes" end), how: (if ($last.metadata.name | test("-manual-")) then "manual" else "other" end) },
                description: ("Started " + ($last.status.startedAt | rv_when)
                              + (if $step == "" then "" else " · current step: " + $step end)
                              + ". The proposals below come from runs that finished. This page updates on its own.") }
          elif ($last.status.phase // "") == "Failed" then
            { kind: "failed", type: "error", title: ("The last review failed: " + $last.metadata.name),
              params: { name: $last.metadata.name, took: rv_dur($last.status.startedAt; $last.status.finishedAt) },
              details: ($last.status.error // "no error recorded"),
              description: ("It stopped after " + rv_dur($last.status.startedAt; $last.status.finishedAt) + ". The proposals below come from earlier runs."
                            + (if $cron == null then "" else " Run it again with Run review now above." end)) }
          elif ($last.status.phase // "") == "PartiallyCompleted" then
            { kind: "partial", type: "warning", title: ("The last review saw part of the platform: " + $last.metadata.name),
              params: { name: $last.metadata.name },
              details: ($last | rv_not_read | if . == "" then "Some evidence sources were not read." else . end),
              description: "Anything it proposed rests on incomplete evidence." }
          else null end;
{{- end }}
