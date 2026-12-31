{{/* COPIED FROM helm/portal/templates/_composition-rollout.tpl so this chart can include portal.compositionRolloutDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.compositionRolloutDefs: where a composition is in its rollout, and the reason it is not Ready, as two jq
  projections computed ONCE here and read by every page that shows them (the Compositions list's Status cell, a
  composition's own page, the Dashboard's creating / ready / failed card). Each page used to read the conditions
  itself; two pages then said different things about one object.

  compositionRollout($res): input a composition with `.status` (the object as the API serves it, or the trimmed
  `.st` the allCompositions stage keeps); $res is null, or {ready, total, lagging} from the page that has read the
  composition's resources (the detail page: healthyCount, total, and the first workload still short of its
  replicas as {kind, name, ready, desired}). Output:
    phase       submitted | accepted | installing | converging | ready | failed | paused | unknown
    state       the portal's one composition state (portal.compositionStateDefs): healthy, failed, degraded, ...
    upgrade     true when an install or upgrade is in progress, or failed, on a composition that was installed before
    syncFailed  true when the last reconcile failed (Synced=False, reason ReconcileError) and Ready is not failing, the headline is "The last change failed" (app.compositions.rollout.last-change-failed). core-provider writes a failed
                upgrade this way and does not write Ready, which keeps its last value, so Ready=True beside it is a real case. Nothing says "upgrade" from the message text; the stages stay as the conditions give them.
    stages      [{key, label, labelKey, state}] accepted, installing, installed, ready; state is done | current | pending | failed.
                An UPGRADE in progress or failed (the status.managed key is there, so it was installed before) names the second stage Upgrading and leaves
                Installed and Ready not reached (pending): the upgrade is what the person is waiting on, and Installed after a cross would read as a contradiction
    resources   {ready, total} or null: $res when given, else status.healthyChildrenCount over status.managedChildrenCount
                when core-provider writes both (core-provider#917), else null. A count is never made up.
    percent     0..100 or null: 100 once Ready, else resources.ready over resources.total, null when not known
    lagging     {kind, name, ready, desired} or null: passed through from $res
    address     null unless the composition publishes status.url, else {url, label, open}: open is true only when the
                composition is serving (Ready, or Degraded), the address is not stale, and it is https; the detail page's rule
    compactKey, compact   the same, shortened for a narrow cell ("2 of 3 ready"); the headline's own key and literal for a phase with nothing shorter
    headlineKey, headlineParams, headline
                a catalog key (app.compositions.rollout.*), its parameters, and the English literal beside it as the fallback. Never a time: "usually 1-3 minutes" is a hint a page may add, not data.

  The stages are core-provider's, read from its cdc code and not inferred:
    accepted    the composition has status.conditions.
    installing  Ready reason HelmOperationInProgress or PendingHelmOperation, and nothing else. status.helmOperation is written before
              install, upgrade AND uninstall, and an orphaned record can mean its pod died, so it is never a signal here.
    installed   the status.managed KEY is present, even as []. It is written only after a successful install or upgrade.
                Ready reason Creating is NOT a sign of it: core-provider writes it after failed attempts too.
    ready       Ready=True.
  Degraded (Ready False, reason Degraded) means it was Ready before, so it counts as installed even with no status.managed key; a Creating one with no key says "Creating" and nothing about whether installation has started (core-provider writes Creating after failed attempts too).
  A failure shows over the stage it hit: Ready=False with InstallFailing, HooksMayNotHaveRun or CreateWithheldByPolicy marks
  `installing` failed (on an upgrade `installed` stays done, `upgrade` is true); any other failed state (portal.compositionStateDefs)
  marks `ready` failed. An in-progress reason shows over Installed the same way. Paused wins over everything.

  compositionFailure: input a composition with `.status`. Output null for a composition that is Ready, or has no Ready condition, and whose last reconcile did not fail;
  else {sentence, message, reason, retries, lastError}. The condition is the Ready one when Ready is not True, else the Synced=False/ReconcileError one (a failed upgrade leaves Ready as it was):
    condition   that condition's {type, status, reason}: what the widget looks the catalog key of the next step up by (the key is in compositionReasonActions, so the widget's expression names it).
    sentence    what a person does about the Ready reason, as core-provider words it (compositionReasonAction). "" for a reason
                its table does not list: an unknown reason says its message only, never an invented cause.
    message     the Ready condition's message verbatim (portal.readyFailureDefs); "" when lastError already says it
    reason      the Ready reason
    retries     {count, line} of the automatic install retries (portal.installRecoveryDefs) or null
    lastError   the chart's own last install error, verbatim, once core-provider calls the install failing, else ""

  Requires, before it, in this order: portal.readyReasonDefs, portal.compositionStateDefs, portal.reasonActionsDefs,
  portal.installRecoveryDefs, portal.readyFailureDefs. Defs only, no single quote and no hash, so it can open a jq program
  in a folded block or inside a single-quoted YAML string.
*/}}
{{- define "portal.compositionRolloutDefs" -}}
{{/* WHY a creation or an upgrade stopped, as a word the catalog knows, read from the conditions' own reason codes and never from the wording of a message. "" when no
     condition names a cause: the headline then says only that it failed. A cause in the chart or its permissions comes first, because the install waits for it. */}}
def roStopCauses: { "ChartRenderable/ValuesSchemaViolation": "values", "ChartRenderable/TemplateRefused": "refused", "ChartRenderable/UnservedKind": "kind", "ChartRenderable/InspectorUnavailable": "check", "ChartRenderable/InspectorRejected": "check",
    "RBACComplete/GrantRefused": "rights", "RBACComplete/ApplyFailed": "grant", "RBACComplete/NamespaceTerminating": "namespace", "Ready/CreateWithheldByPolicy": "policy", "Ready/HooksMayNotHaveRun": "hooks" };
def roStopCause: . as $conds | [ "ChartRenderable", "RBACComplete", "Ready" ] | map(. as $t | $conds[]? | select(.type == $t and .status == "False") | roStopCauses[$t + "/" + (.reason // "")] | strings) | first // "";
def roInstallReasons: ["InstallFailing", "HooksMayNotHaveRun", "CreateWithheldByPolicy"];
def roAddress($ready; $v): (.status // {}) as $st | (($st.url // "") | tostring) as $url | ($ready.reason // "") as $reason
  | if $url == "" or $reason == "Creating" then null else
    ((($ready.status // "") == "True") and ($reason == "Available" or $reason == "AvailablePartialCoverage")) as $available
    | ((($ready.status // "") == "False") and $reason == "Degraded") as $degraded
    | (any((($st.conditions // []) | if type == "array" then . else [] end)[]?; .type == "ApiResolved" and .status == "False" and (.reason // "") != "ApiPartiallyResolved")) as $resolveFailed
    | ((($st.unrefreshedFields // []) | if type == "array" then any(.[]; . == "url") else false end)) as $urlUnrefreshed
    | { url: $url, label: ((($st.urlLabel // "") | tostring) | if . == "" then "Open" else . end),
        open: (($available or $degraded) and (($resolveFailed or $urlUnrefreshed) | not) and ($url | startswith("https://"))) } end;
def compositionRollout($res): . as $o | ($o.status // {}) as $st
  | (($st.conditions // []) | if type == "array" then . else [] end) as $conds
  | ($conds | length > 0) as $accepted
  | ({conditions: $conds, wh: $st.workloadHealthy} | compositionVerdict) as $v
  | ([ $conds[]? | select(.type == "Ready") ] | first // {}) as $ready
  | ($ready.reason // "") as $reason
  | ($reason == "HelmOperationInProgress" or $reason == "PendingHelmOperation") as $installing
  | (($st | type) == "object" and ($st | has("managed"))) as $managedKey
  | ($v.ready or $managedKey or $v.degraded) as $installed
  | (($v.state == "failed") and (($ready.status // "") == "False") and (roInstallReasons | any(. == $reason))) as $override
  | ($v.state == "failed") as $failed
  | ($v.paused) as $paused
  | (if $paused then "paused" elif $failed then "failed" elif $installing then "installing" elif ($accepted | not) then "submitted"
     elif $v.silent then "unknown" elif $v.ready then "ready" elif $installed then "converging" else "accepted" end) as $phase
  | ([ $conds[]? | select(.type == "Synced" and .status == "False" and .reason == "ReconcileError") ] | first) as $sync
  | ($sync != null and ($installing | not) and ($failed | not) and ($paused | not)) as $syncFailed
  | (($installing or $failed) and $managedKey) as $upgrade
  | ($managedKey and ($installing or ($failed and ($override or ($installed | not))))) as $upgrading
  | (if (($res | type) == "object") and (($res.ready | type) == "number") and (($res.total | type) == "number") then {ready: $res.ready, total: $res.total}
     elif (($st.healthyChildrenCount | type) == "number") and (($st.managedChildrenCount | type) == "number") then {ready: $st.healthyChildrenCount, total: $st.managedChildrenCount}
     else null end) as $resources
  | (if $phase == "ready" then 100 elif $resources != null and $resources.total > 0 then ([100, ($resources.ready * 100 / $resources.total | floor)] | min) else null end) as $percent
  | (if (($res | type) == "object") and (($res.lagging | type) == "object") then ($res.lagging | {kind, name, ready, desired}) else null end) as $lagging
  | (if $failed and ($override or ($installed | not)) then "installing" elif $failed then "ready" else "" end) as $failedAt
  | [ { key: "accepted", label: "Accepted", labelKey: "app.compositions.rollout.stage-accepted", state: (if $accepted then "done" else "current" end) },
      { key: "installing", label: (if $upgrading then "Upgrading" else "Installing" end), labelKey: (if $upgrading then "app.compositions.rollout.stage-upgrading" else "app.compositions.rollout.stage-installing" end),
        state: (if $installing and ($failedAt != "installing") then "current" elif $failedAt == "installing" then "failed" elif $installed then "done" else "pending" end) },
      { key: "installed", label: "Installed", labelKey: "app.compositions.rollout.stage-installed", state: (if $installed and ($upgrading | not) then "done" else "pending" end) },
      { key: "ready", label: "Ready", labelKey: "app.compositions.rollout.stage-ready",
        state: (if $v.ready and ($failedAt != "ready") then "done" elif $failedAt == "ready" then "failed"
                elif $installed and ($installing | not) and ($failed | not) and ($paused | not) then "current" else "pending" end) } ] as $stages
  | (if $phase == "paused" then ["app.compositions.rollout.paused", "Paused", {}]
     elif $phase == "failed" then (if $override and $managedKey then ["app.compositions.rollout.failed-upgrade", "Upgrade failed", {}] elif $override or ($installed | not) then ["app.compositions.rollout.failed-install", "Installation failed", {}] else ["app.compositions.rollout.not-ready", "Not ready", {}] end)
     elif $phase == "installing" then (if $managedKey then ["app.compositions.rollout.upgrading", "Upgrading", {}] else ["app.compositions.rollout.installing", "Installing", {}] end)
     elif $syncFailed then ["app.compositions.rollout.last-change-failed", "The last change failed", {}]
     elif $phase == "submitted" then ["app.compositions.rollout.submitted", "Waiting for Krateo to accept it", {}]
     elif $phase == "accepted" then (if $reason == "Creating" then ["app.shared.composition-state.creating", "Creating", {}] else ["app.compositions.rollout.accepted", "Accepted, installation has not started", {}] end)
     elif $phase == "unknown" then ["app.compositions.rollout.unknown", "Ready cannot be assessed", {}]
     elif $phase == "converging" then (if $resources != null then ["app.compositions.rollout.converging", "Installed, " + ($resources.ready | tostring) + " of " + ($resources.total | tostring) + " resources ready", {ready: $resources.ready, total: $resources.total}] else ["app.compositions.rollout.converging-unknown", "Installed, waiting for its resources to be ready", {}] end)
     elif $v.state == "degraded" then ["app.compositions.rollout.ready-degraded", "Degraded: ready, but a workload is not healthy", {}]
     elif $v.state == "drift" then ["app.compositions.rollout.ready-drift", "Ready, but out of sync", {}]
     else ["app.compositions.rollout.ready", "Ready", {}] end) as $hl
  | (if $hl[0] == "app.compositions.rollout.converging" then ["app.compositions.rollout.compact-converging", ($resources.ready | tostring) + " of " + ($resources.total | tostring) + " ready"]
     elif $hl[0] == "app.compositions.rollout.converging-unknown" then ["app.compositions.rollout.compact-converging-unknown", "Waiting for resources"]
     elif $hl[0] == "app.compositions.rollout.installing" then ["app.compositions.rollout.compact-installing", "Installing"]
     elif $hl[0] == "app.compositions.rollout.upgrading" then ["app.compositions.rollout.compact-upgrading", "Upgrading"]
     elif $hl[0] == "app.compositions.rollout.submitted" then ["app.compositions.rollout.compact-submitted", "Waiting"]
     elif $hl[0] == "app.compositions.rollout.accepted" then ["app.compositions.rollout.compact-accepted", "Accepted"]
     else [$hl[0], $hl[1]] end) as $cp
  | { phase: $phase, state: $v.state, upgrade: $upgrade, syncFailed: $syncFailed, stopCause: (if $phase == "failed" and ($override or ($installed | not)) then ($conds | roStopCause) else "" end), stages: $stages, resources: $resources, percent: $percent, lagging: $lagging,
      address: ($o | roAddress($ready; $v)),
      headlineKey: ($hl[0]), headlineParams: ($hl[2]), headline: ($hl[1]), compactKey: ($cp[0]), compact: ($cp[1]) };
def compositionFailure: . as $o | ($o | readyCondition) as $r | ($o | syncFailure) as $sf
  | (if $r != null and ($r.status // "") != "True" then $r elif $sf != null then $sf else null end) as $c
  | if $c == null then null else
    ($c | compositionReasonAction // {}) as $act
    | ($o | installRetried) as $r
    | (if ($c.type // "") == "Ready" and ($c.reason // "") == "InstallFailing"
       then {t: "Fix the error the message names, often in the composition’s values: saving the corrected value is enough. Krateo keeps retrying, and this page updates by itself.", k: "app.compositions.failed.install-next"}
       else {t: (($act.action // "") | tostring), k: (($act.actionKey // "") | tostring)} end) as $next
    | { sentence: $next.t, sentenceKey: $next.k, condition: {type: ($c.type // ""), status: ($c.status // ""), reason: ($c.reason // "")}, message: ($o | readyFailureLine), reason: ($c.reason // ""),
        retries: (if $r == null then null else {count: $r.count, line: ($o | installRetryLine), lineKey: "app.compositions.failure.retried", lineParams: ($o | installRetryParts)} end),
        lastError: (if ($o | installErrorLine) == "" then "" else (($o.status.installFailures.lastError // "") | tostring) end) } end;
{{- end -}}
