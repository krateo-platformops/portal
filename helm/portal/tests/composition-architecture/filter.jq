def readyFalseConverging: {"CreateOutcomeUnknown": "Pending", "Creating": "Creating", "Degraded": "Degraded", "Deleting": "Deleting", "HelmOperationInProgress": "Pending", "PendingHelmOperation": "Pending"}; def readyFalseFailed: ["CreateOutcomeUnanswerable", "CreateOutcomeUnresolved", "CreateWithheldByPolicy", "DeletionWaitsOnCreateOutcome", "HooksMayNotHaveRun", "InstallFailing", "RecoveryWithheldByPolicy", "Unavailable"]; def readyUnevaluated: ["GrantNotSettled", "ObserveFailed", "ZeroEvidence"]; def readyUnknownHealthy: ["ReconcileGracefullyPaused"]; def readyUnknownConverging: ["ChildrenNotObserved", "InventoryNotRecorded", "NotObserved"]; def readyUnknownFailed: ["ChildrenForbidden"]; def compDisplay: {"Synced/False/ReconcileGracefullyPaused": "info", "Synced/False/GracefulPausePending": "info", "Synced/Unknown/NotObserved": "info", "Synced/True/ReconcileSuccess": "none", "Synced/False/ReconcileError": "warning", "Synced/False/ReconcilePaused": "info", "Synced/False/ReconcileDeferred": "info", "Synced/False/ManagementPolicyInvalid": "warning", "Synced/False/DeletionPolicyInvalid": "warning", "ChartRenderable/True/Renderable": "none", "ChartRenderable/False/UnservedKind": "warning", "ChartRenderable/False/ValuesSchemaViolation": "warning", "ChartRenderable/False/TemplateRefused": "warning", "ChartRenderable/False/InspectorRejected": "warning", "ChartRenderable/False/InspectorUnavailable": "info", "ChartRenderable/Unknown/GrantNotSettled": "info", "RBACComplete/True/Applied": "none", "RBACComplete/False/ApplyFailed": "warning", "RBACComplete/False/NamespaceTerminating": "info", "RBACComplete/Unknown/NotEvaluated": "info", "RBACComplete/Unknown/GrantPending": "info", "RBACComplete/False/GrantRefused": "warning", "RBACComplete/Unknown/GrantorUnavailable": "warning", "ApiResolved/True/Resolved": "none", "ApiResolved/False/ApiPartiallyResolved": "warning", "ApiResolved/Unknown/StageOutcomesUnknown": "info", "ApiResolved/False/ApiEmpty": "warning", "ApiResolved/False/AuthnUnreachable": "warning", "ApiResolved/False/AuthnError": "info", "ApiResolved/False/AuthnRejected": "warning", "ApiResolved/False/ResolveFailed": "warning", "ApiResolved/False/": "warning", "FieldsDeclared/True/AllDeclared": "none", "FieldsDeclared/False/UndeclaredFields": "warning", "FieldsDeclared/Unknown/NotChecked": "info"}; def isConvergingFalse: ((. // "") as $r | readyFalseConverging | has($r));
# Input: snowplow's resolve dict — the request extras at the top level, each stage's (step-filtered)
# output under its name, and each stage's errors, accumulated as a list, under its errorKey.
def truthy: . != null and . != false and . != "" and . != 0 and . != [] and . != {};  # Helm `if`
# readyWhen has TWO forms and both have to evaluate here, because Helm's `readinessGuard` compiles both
# (see the builder's readyWhen.ts). Reading only the field form leaves a condition-form node waiting
# forever on a resource that is ready, with nothing to search for. `[capture(...)] | first` rather than
# a bare capture: on no match capture emits NOTHING, which drops the whole node from the array around it.
def condType($rw): [ $rw | capture("^\\.status\\.conditions\\[\\] \\| select\\(\\.type == \"(?<t>\\w+)\"\\) \\| \\.status == \"True\"$") ] | first | .t;
def readyBy($rw):                          # the condition's truth, or the field's Helm-truthiness
  if ($rw // "") == "" then true
  else condType($rw) as $t
  | if $t != null then any((.status.conditions // [])[]; .type == $t and .status == "True")
    else ((try getpath($rw | ltrimstr(".") | split(".")) catch null) | truthy) end
  end;
def readyValue($rw):                       # what the check READ: the condition's status, or the field
  if ($rw // "") == "" then null
  else condType($rw) as $t
  | if $t != null then ([ (.status.conditions // [])[] | select(.type == $t) | .status ] | first)
    else (try getpath($rw | ltrimstr(".") | split(".")) catch null) end
  end;
def errKind:
  if type == "object" then
    (if (.code // 0) == 403 or .reason == "Forbidden" then "forbidden"
     elif (.code // 0) == 404 or .reason == "NotFound" then "notfound" else "error" end)
  elif type == "string" then
    (if test("forbidden|not authorized"; "i") then "forbidden"
     elif test("not found"; "i") then "notfound" else "error" end)
  else "error" end;
def nameIn: [capture("\"(?<n>[^\"]+)\" (is forbidden|not found)")][0].n // null;
def errName:
  if type == "object" then (.details.name // ((.message // "") | nameIn))
  elif type == "string" then nameIn
  else null end;
def errs($k): [ ($k // []) | if type == "array" then .[] else . end ];
# K8s-native tokens, exception-only: the FlowChart CRD allows exactly NotReady and NotSynced, "only
# when something needs attention", and snowplow refuses a resolved widget that does not validate.
# So a node that is converging (a Ready=False reason core-provider marks converging: Creating,
# Deleting, HelmOperationInProgress, PendingHelmOperation; see _ready-reasons.tpl) or paused on purpose (Synced=False/ReconcilePaused or
# ReconcileGracefullyPaused) carries NO exception. This emitted "Creating" and "Paused" labels,
# which failed validation and blanked the whole architecture card.
def exception:
  (.status.conditions // []) as $c
  | ([ $c[] | select(.type == "Synced" and .status == "False"
                     and (.reason // "") != "ReconcilePaused" and (.reason // "") != "ReconcileGracefullyPaused") ][0]) as $s
  | ([ $c[] | select((.type == "Ready" or .type == "Available") and .status == "False"
                     and (.reason | isConvergingFalse | not)) ][0]) as $r
  | if $s != null then {label: "NotSynced", reason: ($s.reason // ""), message: ($s.message // "")}
    elif $r != null then {label: "NotReady", reason: ($r.reason // ""), message: ($r.message // "")}
    else null end;

(.arch.graph // null) as $g
| (errs(.archErr) | map(errKind)) as $archErrs
| if $g == null then
    { architecture: false,
      access: (if any($archErrs[]; . == "forbidden") then "forbidden"
               elif any($archErrs[]; . == "error") then "error" else null end) }
  elif (.comp[0]? // null) == null then
    { architecture: true, chart: $g.chart, composition: ($g.composition.name? // ""), readable: false, states: $g.states,
      access: (if any(errs(.compErr)[]; errKind == "forbidden") then "forbidden" else "error" end),
      level: null, state: null, allReady: null, waitingOn: [], progress: null, since: null, next: [],
      nodes: [ ($g.nodes // [])[] | select((.lifecycle // "") == "")
               | {id, kind, apiVersion, class, level, present, forEach: (.forEach // false), readyWhen: (.readyWhen // null),
                  parents: [ .dependsOn[]? | select(.active) | .ref ], expected: (.names | length),
                  phase: (if .present then "unknown" else "absent" end)} ] }
  else
  (.comp[0]? // null) as $comp
  | ($comp.managed // []) as $managed
  | ([ .objs ] | flatten | map(select(type == "object" and (.metadata.name // "") != ""))) as $got
  | (errs(.objErr) | map(select(errKind == "forbidden") | errName) | map(select(. != null))) as $denied
  | (errs(.objErr) | map(select(errKind == "notfound") | errName) | map(select(. != null))) as $missing
  | [ ($g.nodes // [])[] | select((.lifecycle // "") == "") ] as $seq
  # 1. each instance, from what was rendered (status.managed) and what the caller could read
  | [ $seq[] | . as $n
      | [ .names[]? as $nm
          | ([ $got[] | select(.metadata.name == $nm and (.apiVersion == "" or .apiVersion == $n.apiVersion)) ][0]) as $o
          | (any($managed[]; .name == $nm and .apiVersion == $n.apiVersion)) as $rendered
          | { name: $nm,
              read: (if $o != null then "ok"
                     elif ($rendered | not) then "withheld"
                     elif ($denied | index($nm)) != null then "unreadable"
                     elif ($missing | index($nm)) != null then "missing"
                     else "unavailable" end),
              satisfied: (if $o == null then null else ($o | readyBy($n.readyWhen)) end),
              value: (if $o != null then ($o | readyValue($n.readyWhen)) else null end),
              since: (if $o != null then ($o.metadata.creationTimestamp // null) else null end),
              exception: (if $o != null then ($o | exception) else null end) } ] as $inst
      | $n + { instances: $inst } ] as $nodes0
  # 2. a rendered dependent proves its ready: true dependencies held at the last render (gate parity)
  | ([ $nodes0[] | select(.present)
       | select(any(.instances[]; .read != "withheld"))
       | .dependsOn[]? | select(.active and .ready) | .ref ] | unique) as $proven
  | [ $nodes0[] | . as $n
      | (($proven | index($n.id)) != null) as $isProven
      | (($n.readyWhen // "") == "") as $existence
      | [ .instances[] | . + { ok: (if .satisfied == true then true
                                   elif .read == "ok" then false
                                   elif .read == "withheld" then false
                                   elif .read == "missing" then false
                                   elif $existence or $isProven then true
                                   else null end) } ] as $inst
      # each instance's own phase, by the node-phase rules applied to that one object: the page
      # draws one node per instance, so a sibling's state is never another sibling's
      | [ $inst[] | . + { phase: (if ($n.present | not) then "absent"
                                  elif .ok == true then "done"
                                  elif .ok == null and .read == "unreadable" then "unreadable"
                                  elif .ok == null then "unavailable"
                                  elif .read == "withheld" then "withheld"
                                  else "waiting" end) } ] as $inst
      | { id, kind, apiVersion, class, level, present, forEach: (.forEach // false), readyWhen: (.readyWhen // null),
          parents: [ .dependsOn[]? | select(.active) | .ref ],
          waits: [ .dependsOn[]? | select(.active and .ready) | {ref, all: (.all // false)} ],
          expected: ($inst | length),
          rendered: ([ $inst[] | select(.read != "withheld") ] | length),
          satisfied: ([ $inst[] | select(.ok == true) ] | length),
          unknown: ([ $inst[] | select(.ok == null) ] | length),
          unreadable: ([ $inst[] | select(.read == "unreadable") ] | length),
          inferred: any($inst[]; .ok == true and .read != "ok"),
          since: ([ $inst[] | .since | select(. != null) ] | min),
          exception: ([ $inst[] | .exception | select(. != null) ][0]),
          instances: $inst } ] as $nodes
  # 3. the level: the first level (of those this composition uses) whose nodes are not all satisfied
  | ([ $nodes[] | select(.present) | .level ] | unique) as $levels
  | ([ $levels[] as $l | select(any($nodes[]; .present and .level == $l and .satisfied < .expected)) | $l ][0]) as $cur
  | ($cur == null) as $all
  | (if $all then ($levels | max) else $cur end) as $level
  | [ $nodes[] | . + { phase: (if (.present | not) then "absent"
                               elif .satisfied == .expected then "done"
                               elif .unknown > 0 and .unreadable > 0 then "unreadable"
                               elif .unknown > 0 then "unavailable"
                               elif .rendered == 0 and .expected > 0 then "withheld"
                               else "waiting" end) } ] as $nodes2
  # 4. a withheld node whose every parent is done has an OPEN gate: the chart would render it now.
  #    It is "not created" — yet (CDC re-renders within its resync), or because the render failed
  #    (the composition's own Synced/Ready=False says why) — never "waits for" parents that are done.
  | [ $nodes2[] | . + { gateOpen: (.phase == "withheld" and (.parents | length) > 0
                                   and all(.parents[]; . as $p | any($nodes2[]; .id == $p and .phase == "done"))) } ] as $nodes2
  | { architecture: true,
      chart: $g.chart,
      composition: ($g.composition.name? // ""),
      readable: ($comp != null),
      states: $g.states,
      level: $level,
      state: (if $level == null then null else ($g.states[$level] // null) end),
      allReady: $all,
      waitingOn: (if $all then [] else [ $nodes2[] | select(.present and .level == $cur and .satisfied < .expected)
                   | {id, kind, pending: (.expected - .satisfied), phase, gateOpen,
                      instances: [ .instances[] | select(.phase != "done") | {name, phase} ]} ] end),
      progress: (if $all then null else ([ $nodes2[] | select(.present and .level == $cur) ]
                   | {satisfied: (map(.satisfied) | add), expected: (map(.expected) | add)}) end),
      since: (if $all then null else ([ $nodes2[] | select(.present and .level == $cur) | .since | select(. != null) ] | min) end),
      next: (if $all then [] else [ $nodes2[] | select(.present and .level == ($levels | map(select(. > $cur)) | min)) | .id ] end),
      # Only Synced=False: the render or apply failed. Ready=False is a composition still converging.
      compositionNotSynced: ({status: {conditions: ($comp.conditions // [])}} | exception | if . != null and .label == "NotSynced" then . else null end),
      nodes: $nodes2 }
  end
