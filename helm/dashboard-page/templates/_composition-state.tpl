{{/* COPIED FROM helm/portal/templates/_composition-state.tpl so this chart can include portal.compositionStateDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.compositionStateDefs — ONE state for a composition, whatever page shows it (visual audit
  STATE-1, 2026-11-25: one paused composition read Paused on /compositions, Ready on its blueprint
  and "need attention" beside the list; a composition nothing can assess read Pending in one place and
  Unknown in the next). Every page that names a composition's state reads it from here, so two pages
  can no longer disagree about one object.

  The rule is the Compositions list's (portal 1.8.172), in this order, the first that holds:
    paused      Ready's reason is ReconcilePaused or ReconcileGracefullyPaused. Paused wins: a paused
                composition reports the Ready it had before the pause, so it is never Ready, never
                NotReady and never converging.
    failed      NotReady: Ready=False with a reason that is not converging (portal.readyReasonDefs),
                or Ready=Unknown with a reason core-provider's table classes failed (readyUnknownFailed,
                generated: today ChildrenForbidden, portal#719, core-provider#851/#853), whatever Synced
                says, or any other Ready=Unknown whose reconcile fails (Synced=False) except a reason the
                table classes healthy (readyUnknownHealthy) and ZeroEvidence, which the portal keeps
                apart (nothing could be judged: Unknown, never failed). No Unknown reason is named here
                for its class: the table is the one writer.
    degraded    ONE state, two causes, one colour (orange, never red): Ready=True but the workload projection says unhealthy
                (status.workloadHealthy false), or Ready=False with reason Degraded (core-provider#828: the chart projects some of its
                parts not ready, on a composition that was Ready before; converging, so never failed and never pending).
    healthy     Ready=True and not Synced=False.
    drift       Ready=True and Synced=False.
    unknown     Ready=Unknown, ZeroEvidence: nothing can assess it. Unknown, never Pending.
    pending     anything else: converging, or no verdict yet.

  NEEDS ATTENTION is failed, degraded and drift: the states a person should look at.
  A paused composition is never one of them (decided 2026-11-25; portal #530: paused is never Ready,
  attention or overdue): Krateo is not reconciling it on purpose, and it keeps its own Paused chip.
  compositionNeedsAttention reads a state (`.railState | compositionNeedsAttention`); it is the only
  place the set is written, and scripts/test-compositions-overview.py fails on a second one.

  Input of compositionVerdict: an object with `conditions` (status.conditions) and `wh`
  (status.workloadHealthy, null when the engine does not project it). Output: the facts the rule
  reads, and `state`. compositionStateName maps a state to the word every page prints. compositionStateWord($state; $ready) is the word the header pill and the Compositions list's Status cell lead with: the state's word, finer only for a converging reason (Creating, Deleting, Pending) and Unknown when Ready is absent or Unknown and nothing failed; it needs readyFalseConverging (portal.readyReasonDefs) before it.
  Needs portal.readyReasonDefs before it (isConvergingFalse). Defs only, no single quote and no `#`,
  so it can open a jq program in a folded or literal block.
*/}}
{{- define "portal.compositionStateDefs" -}}
def compositionVerdict: ((.conditions // []) | if type == "array" then . else [] end) as $c | (.wh) as $wh
  | (any($c[]?; .type == "Ready" and .status == "True")) as $ready
  | (any($c[]?; .type == "Ready" and .status == "False" and (.reason | isConvergingFalse | not))
     or any($c[]?; .type == "Ready" and .status == "Unknown" and (.reason as $r | readyUnknownFailed | any(. == $r)))
     or (any($c[]?; .type == "Ready" and .status == "Unknown" and .reason != "ZeroEvidence" and (.reason as $r | readyUnknownHealthy | any(. == $r) | not))
         and any($c[]?; .type == "Synced" and .status == "False"))) as $notready
  | (any($c[]?; .type == "Ready" and (.reason == "ReconcilePaused" or .reason == "ReconcileGracefullyPaused"))) as $paused
  | (any($c[]?; .type == "Synced" and .status == "False")) as $unsynced
  | (($ready and ($wh == false)) or any($c[]?; .type == "Ready" and .status == "False" and .reason == "Degraded")) as $degraded
  | (any($c[]?; .type == "Ready" and .status == "Unknown" and .reason == "ZeroEvidence")) as $silent
  | { ready: $ready, notready: $notready, paused: $paused, unsynced: $unsynced, degraded: $degraded, silent: $silent,
      state: (if $paused then "paused" elif $notready then "failed" elif $degraded then "degraded"
              elif $ready and ($unsynced | not) then "healthy" elif $ready and $unsynced then "drift"
              elif $silent then "unknown" else "pending" end) };
def compositionStateWord($state; $ready): if $state == "paused" then "Paused" elif $state == "failed" then "NotReady" elif $state == "degraded" then "Degraded" elif $state == "healthy" or $state == "drift" then "Ready" elif $state == "unknown" then "Unknown" elif ($ready == null or ($ready.status // "") == "Unknown") then "Unknown" else (readyFalseConverging[($ready.reason // "")] // "Pending") end;
def compositionNeedsAttention: IN("failed", "degraded", "drift");
def compositionStateName: {healthy: "Ready", paused: "Paused", degraded: "Degraded", drift: "Drift", failed: "Not ready", unknown: "Unknown", pending: "Pending"}[.] // .;
def compositionStateKey: ({healthy: "app.shared.composition-state.healthy", paused: "app.shared.composition-state.paused", degraded: "app.shared.composition-state.degraded", drift: "app.shared.composition-state.drift", failed: "app.shared.composition-state.failed", unknown: "app.shared.composition-state.unknown", pending: "app.shared.composition-state.pending"}[.] // "");
{{- end -}}
