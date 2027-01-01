{{/* COPIED FROM helm/portal/templates/_cd-ready-reasons.tpl so this chart can include portal.cdReadyDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.cdReadyDefs — a blueprint's state, from its CompositionDefinition's Ready and Synced.

  THE VERDICTS ARE core-provider's, not the portal's: core-provider publishes the complete, closed
  list of a CompositionDefinition's condition reasons as JSON generated from its code
  (docs/cd-ready-reasons.json, core-provider#667), each Ready reason with how a parent composition's
  rollup reads it (`verdict`: healthy, converging, failed or unevaluated). cdReadyVerdict maps every
  Ready reason in it to that verdict, and is GENERATED: run scripts/gen-reason-defs.py, which writes it
  from the JSON at the core-provider ref it pins (CORE_PROVIDER_REF) into this file and its copy; never
  edit it by hand. cdSyncedPaused, the portal's, lists the Synced reasons that mean the definition is
  paused on purpose (krateo.io/paused), which leaves Ready as it was. The generator's --check (the
  ready-reasons workflow) fails when this file is not what it would write, and
  scripts/test-cd-ready-reasons.py checks both defs against the JSON on its own. Keyed by reason
  alone: a reason two writers both write (Creating, Deleting) is one entry in the JSON, and the
  generator refuses a Ready reason that carries two verdicts.

  cdDisplay: how the page shows a condition that is not Ready: {"Condition/Status/Reason": display}, display being
  none, info, warning or error (core-provider's `display` field in the same JSON, which names the condition's weight
  for a person: error only when something does not work for people now, warning when somebody should do something,
  info when it is good to know, none otherwise). GENERATED like cdReadyVerdict, from the rows that carry the field;
  a row without it is absent from the map and the page reads it as it did before the field existed. Ready is not in
  it: Ready is read through its verdict.

  cdState($deleting): input a CompositionDefinition's status.conditions (array or null), $deleting whether it has a
  metadata.deletionTimestamp (cdState alone is cdState(false)); output {state, reason}.
  The first state that applies:
    paused      Synced=False with a cdSyncedPaused reason, or a Ready reason in cdSyncedPaused (Ready=Unknown/
                ReconcilePaused, written with Synced=False/ReconcilePaused; core-provider 2.13.164). Never a
                failure; reason names Ready's, unless Ready's own reason is the pause.
    deleting    $deleting, or the Ready reason Deleting: it is on its way out, whatever else its conditions say, so it
                never reads as failed or as being set up. reason = "Deleting". The exception is a reason that says the
                deletion itself needs somebody (TeardownAwaitingDecision, DeletionPolicyInvalid): it reads as below.
    failed      a Ready reason whose verdict is failed (Unavailable, RemoteChartUnreachable,
                SchemaDefaultContradiction, ValuesSchemaMissing, DerivedNameTooLong). reason = Ready's
                reason and message, which say what is broken (each JSON pointer, for
                SchemaDefaultContradiction; each name and its length, for DerivedNameTooLong);
                Synced=False only repeats it as "observe failed: ...".
    drift       Ready=True and Synced=False: still serving, but the last pass failed. reason = Synced's.
    failed      otherwise Synced=False: the pass failed. reason = Synced's reason and message.
    ready       Ready=True.
    installing  a converging Ready reason (Creating), or no Ready condition yet.
    unobserved  the unevaluated verdict (NotObserved: the runtime could not observe the definition).
                Shown as pending, as a composition's ObserveFailed is (#439).
                NotObserved puts its error on Synced, so with Synced=False it is failed above.
  A Ready reason the table does not list (a cluster on a newer core-provider than this portal) is read
  by its status: False is failed, True healthy, anything else unevaluated. It never reads as converging.

  Emits defs only, on ONE line with no single quote, so it can open a jq program inside a filter block
  or a single-quoted YAML string ('${ ... }'). COPIED byte-identical into blueprints-page
  (scripts/test-copied-helpers.py), because a define lives in the chart that declares it.

  cdWaking (a definition as input, not a verdict; the generated table is untouched): true while a controller that may rest (spec.controller.scaleToZero) wakes up, i.e. Ready
  False/Creating with ControllerActive True and the kind already generated (status.apiVersion set). core-provider keeps the CRD served and accepts a create during the wake, which
  waits, so a page may offer Create then. A first installation (no apiVersion), a controller that does not start (ControllerNotRunning) and a blueprint without the field never wake.
*/}}
{{- define "portal.cdReadyDefs" -}}
def cdReadyVerdict: {"Available": "healthy", "ScaledToZero": "healthy", "Creating": "converging", "Unavailable": "failed", "ChartUnreadable": "failed", "ScaledToZeroUndeclared": "failed", "ControllerRolloutFailed": "failed", "ControllerNotRunning": "failed", "ServedVersionRefused": "failed", "CompositionCRDTooLarge": "failed", "RemoteChartUnreachable": "failed", "SchemaDefaultContradiction": "failed", "ValuesSchemaMissing": "failed", "DerivedNameTooLong": "failed", "ChartDigestMismatch": "failed", "ChartVersionMismatch": "failed", "ChartDigestNotEnforceable": "failed", "Deleting": "converging", "TeardownAwaitingDecision": "failed", "NotObserved": "converging", "CreateWithheldByPolicy": "failed", "UpdateWithheldByPolicy": "healthy", "ReconcilePaused": "healthy", "ManagementPolicyInvalid": "failed", "DeletionPolicyInvalid": "failed", "WaitingForCompositions": "converging"}; def cdDisplay: {"Synced/True/ReconcileSuccess": "none", "Synced/False/ReconcileError": "warning", "Synced/False/ReconcilePaused": "info", "Synced/False/ManagementPolicyInvalid": "warning", "Synced/False/DeletionPolicyInvalid": "warning", "ControllerActive/True/Running": "none", "ControllerActive/False/ScaledToZero": "none", "ControllerActive/False/Unavailable": "error", "ControllerActive/False/ChartDigestNotEnforceable": "error", "ControllerActive/Unknown/NotObserved": "info", "SchemaFullyEnforced/True/FullyEnforced": "none", "SchemaFullyEnforced/False/ConstraintsNotEnforced": "info", "SchemaFullyEnforced/Unknown/OwnedByAnotherDefinition": "none", "SchemaFullyEnforced/Unknown/SchemaInferred": "none", "SpecSchemaCurrent/True/Current": "none", "SpecSchemaCurrent/False/LooserSchemaPending": "info", "SpecSchemaCurrent/False/GeneratedSchemaNotLooser": "warning", "SpecSchemaCurrent/Unknown/OwnedByAnotherDefinition": "none", "ApiRefRBACComplete/True/ReadSetResolved": "none", "ApiRefRBACComplete/True/ClusterWideRows": "info", "ApiRefRBACComplete/Unknown/RolesNotDetermined": "info", "ApiRefRBACComplete/Unknown/RolesPending": "info", "ApiRefRBACComplete/False/RESTActionNotFound": "warning", "ApiRefRBACComplete/False/RESTActionForbidden": "warning", "ApiRefRBACComplete/False/StageUnresolvable": "warning", "ApiRefRBACComplete/False/InvalidApiRef": "warning", "ApiRefRBACComplete/False/Unauthorized": "warning", "ApiRefRBACComplete/False/SnowplowUnavailable": "info", "ApiRefRBACComplete/False/SnowplowError": "warning", "ApiRefRBACComplete/False/ExtrasTooLarge": "warning", "ApiRefRBACComplete/False/SnowplowNotConfigured": "warning", "AuthnDelegation/True/Rendered": "none", "AuthnDelegation/False/DelegationUnsupported": "info", "AuthnMappingApplied/True/Applied": "none", "AuthnMappingApplied/False/AuthnNotInstalled": "info", "AuthnMappingApplied/False/MappingMissing": "info", "AuthnMappingApplied/Unknown/NotObserved": "info", "ValuesSchemaAuthored/True/Authored": "none", "ValuesSchemaAuthored/False/InferredFromValues": "info", "ValuesSchemaAuthored/Unknown/OwnedByAnotherDefinition": "none", "SchemaDefaultsMatchValues/True/Aligned": "none", "SchemaDefaultsMatchValues/False/SchemaDefaultsDiffer": "info", "SchemaDefaultsMatchValues/Unknown/OwnedByAnotherDefinition": "none", "MigratedValuesValid/True/AllValid": "none", "MigratedValuesValid/False/ValuesRefusedByNewVersion": "warning", "MigratedValuesValid/Unknown/ValidationIncomplete": "info", "NumberOrStringPolicyChecked/True/Checked": "none", "NumberOrStringPolicyChecked/False/TypeCheckFailed": "info", "NumberOrStringPolicyChecked/Unknown/NotChecked": "info", "ChartImagesRecorded/True/Recorded": "none", "ChartImagesRecorded/False/TooManyImages": "warning", "ChartImagesRecorded/Unknown/NotRendered": "info", "ControllerProfileResolved/True/Resolved": "none", "ControllerProfileResolved/False/NotFound": "warning", "ControllerProfileResolved/False/Invalid": "warning", "ControllerProfileResolved/False/NotApplicableInPool": "warning", "KindFromOneChart/True/NoEarlierDefinition": "none", "KindFromOneChart/True/SameChart": "none", "KindFromOneChart/False/DifferentChart": "warning", "KindFromOneChart/Unknown/SourcesDiffer": "info", "KindFromOneChart/Unknown/ChartsNotComparable": "none"}; def cdSyncedPaused: ["ReconcilePaused"]; def cdWithMessage($x): ($x.reason // "") + (if ($x.message // "") != "" then " · " + $x.message else "" end); def cdState($deleting): (. // []) as $c | ([ $c[]? | select(.type == "Ready") ][0] // {}) as $r | ([ $c[]? | select(.type == "Synced") ][0] // {}) as $s | (cdReadyVerdict[$r.reason // ""] // (if $r.status == "False" then "failed" elif $r.status == "True" then "healthy" elif $r == {} then "converging" else "unevaluated" end)) as $v | ($deleting or ($r.reason // "") == "Deleting") as $gone | ((["TeardownAwaitingDecision", "DeletionPolicyInvalid"] | index($r.reason // "")) != null or ($s.status == "False" and $s.reason == "DeletionPolicyInvalid")) as $stuck | (if ($s.status == "False" and (cdSyncedPaused | index($s.reason // "")) != null) or (cdSyncedPaused | index($r.reason // "")) != null then "paused" elif $gone and ($stuck | not) then "deleting" elif $v == "failed" then "failed" elif $s.status == "False" and $r.status == "True" then "drift" elif $s.status == "False" then "failed" elif $r.status == "True" then "ready" elif $v == "converging" then "installing" else "unobserved" end) as $st | {state: $st, reason: (if $st == "paused" then "Paused" + (if ($r.reason // "") != "" and (cdSyncedPaused | index($r.reason)) == null then " · Ready: " + $r.reason else "" end) elif $st == "deleting" then "Deleting" elif $st == "failed" and $v == "failed" then cdWithMessage($r) elif $st == "failed" or $st == "drift" then cdWithMessage($s) else ($r.reason // "") end)}; def cdState: cdState(false); def cdWaking: (.status.conditions // []) as $c | ([ $c[]? | select(.type == "Ready") ][0] // {}) as $r | ([ $c[]? | select(.type == "ControllerActive") ][0] // {}) as $a | ((.spec.controller.scaleToZero // false) == true) and (($r.status | tostring) == "False") and (($r.reason // "") == "Creating") and (($a.status | tostring) == "True") and ((.status.apiVersion // "") != "");
{{- end -}}
