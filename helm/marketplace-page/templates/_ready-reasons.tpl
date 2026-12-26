{{/* COPIED FROM helm/portal/templates/_ready-reasons.tpl so this chart can include portal.readyReasonDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.readyReasonDefs — the Ready=False reasons that mean CONVERGING, not failed, and the pill
  label each one reads as. Every other Ready=False reason is a failure (NotReady).

  The set is core-provider's, not the portal's: core-provider publishes the complete, closed list of
  a composition's condition reasons as JSON generated from its code (docs/ready-reasons.json,
  core-provider#667), each with how a parent's rollup reads it (`verdict`). The keys below are its
  Ready entries with status False and verdict `converging`, and the map is GENERATED: run
  scripts/gen-reason-defs.py, which writes it from the JSON at the core-provider ref it pins
  (CORE_PROVIDER_REF) into this file and every copy; never edit it by hand. Its --check (the
  ready-reasons workflow) fails when this file is not what it would write, and
  scripts/test-ready-reasons.py checks the keys against the JSON on its own.

  Labels (decided 2026-11-15) are the portal's, kept in the generator (PILL_LABELS), which refuses a
  converging reason without one: Creating and Deleting print their own reason;
  HelmOperationInProgress and PendingHelmOperation, both timer-bounded helm operations, read Pending.
  Each is orange (blue in the cluster view's palette), never red. The condition's message, with its
  own duration, is shown verbatim elsewhere; nothing here times anything.

  The Ready=Unknown reasons are generated the same way, by class: readyUnknownHealthy,
  readyUnknownConverging and readyUnknownFailed (and readyUnevaluated above). A page reads an
  Unknown reason's class from these lists and names none; the table has no kind column, so the pages
  that apply them say which kind they apply to.

  compDisplay is core-provider's `display` (none, info, warning, error) for every composition condition that is not Ready, keyed "Condition/Status/Reason" (a row with no reason
  has an empty one), GENERATED from the same JSON: how heavily a person should read the condition, which the conditions card draws as green (none, when True), gray
  (info), orange (warning) or red (error). A condition with no row is read by the page as info when False. Ready is not in it: Ready is read through its verdict.

  Emits defs only, on ONE line with no single quote, so it can open a jq program inside a
  single-quoted YAML string ('${ ... }') as well as a filter block. Input of isConvergingFalse: a
  reason (string or null).
*/}}
{{- define "portal.readyReasonDefs" -}}
def readyFalseConverging: {"CreateOutcomeUnknown": "Pending", "Creating": "Creating", "Degraded": "Degraded", "Deleting": "Deleting", "HelmOperationInProgress": "Pending", "PendingHelmOperation": "Pending"}; def readyFalseFailed: ["CreateOutcomeUnanswerable", "CreateOutcomeUnresolved", "CreateWithheldByPolicy", "DeletionWaitsOnCreateOutcome", "HooksMayNotHaveRun", "InstallFailing", "RecoveryWithheldByPolicy", "Unavailable"]; def readyUnevaluated: ["GrantNotSettled", "ObserveFailed", "ZeroEvidence"]; def readyUnknownHealthy: ["ReconcileGracefullyPaused"]; def readyUnknownConverging: ["ChildrenNotObserved", "InventoryNotRecorded", "NotObserved"]; def readyUnknownFailed: ["ChildrenForbidden"]; def compDisplay: {"Synced/False/ReconcileGracefullyPaused": "info", "Synced/False/GracefulPausePending": "info", "Synced/Unknown/NotObserved": "info", "Synced/True/ReconcileSuccess": "none", "Synced/False/ReconcileError": "warning", "Synced/False/ReconcilePaused": "info", "Synced/False/ReconcileDeferred": "info", "Synced/False/ManagementPolicyInvalid": "warning", "Synced/False/DeletionPolicyInvalid": "warning", "ChartRenderable/True/Renderable": "none", "ChartRenderable/False/UnservedKind": "warning", "ChartRenderable/False/ValuesSchemaViolation": "warning", "ChartRenderable/False/TemplateRefused": "warning", "ChartRenderable/False/InspectorRejected": "warning", "ChartRenderable/False/InspectorUnavailable": "info", "ChartRenderable/Unknown/GrantNotSettled": "info", "RBACComplete/True/Applied": "none", "RBACComplete/False/ApplyFailed": "warning", "RBACComplete/False/NamespaceTerminating": "info", "RBACComplete/Unknown/NotEvaluated": "info", "RBACComplete/Unknown/GrantPending": "info", "RBACComplete/False/GrantRefused": "warning", "RBACComplete/Unknown/GrantorUnavailable": "warning", "ApiResolved/True/Resolved": "none", "ApiResolved/False/ApiPartiallyResolved": "warning", "ApiResolved/Unknown/StageOutcomesUnknown": "info", "ApiResolved/False/ApiEmpty": "warning", "ApiResolved/False/AuthnUnreachable": "warning", "ApiResolved/False/AuthnError": "info", "ApiResolved/False/AuthnRejected": "warning", "ApiResolved/False/ResolveFailed": "warning", "ApiResolved/False/": "warning", "FieldsDeclared/True/AllDeclared": "none", "FieldsDeclared/False/UndeclaredFields": "warning", "FieldsDeclared/Unknown/NotChecked": "info"}; def isConvergingFalse: ((. // "") as $r | readyFalseConverging | has($r));
{{- end -}}
