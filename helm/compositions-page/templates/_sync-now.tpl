{{/*
  compositions.syncNowSteps / compositions.syncNowDefs: the header's "Sync now" (canvas A1) and the state it shows beside it.

  THE CONTRACT is core-provider#965 (2.13.180). Writing the annotation `krateo.io/reconcile-requested-at` on a composition to a value it
  does not hold yet triggers a reconcile pass. The value is OPAQUE and compared for equality only. The controller echoes it to
  `status.lastReconcileRequest`, with `status.lastReconcileRequestTime` (RFC 3339, to the second), in the status write that ENDS the pass.
  A pass that fails lands Synced=False ONE write after the echo; a paused, gracefully paused or deleting composition never echoes; and a
  CRD that does not carry `status.properties.lastReconcileRequest` yet (a roll in progress) prunes the echo.

  THE STATE is worked out here and nowhere else (server-side computation), from three reads:
    - the composition itself (`found`): the annotation, the echo, the Synced and Ready conditions, the deletion timestamp;
    - `maySync` (an `access` stage, snowplow 1.12.92): whether the caller's RBAC allows `patch` on this composition's kind. No
      answer (null) leaves the button enabled and the apiserver decides; only an explicit no disables it;
    - `syncCrd`: the composition kind's CRD read AS THE CALLER, reduced to which served versions carry the echo field. A caller who may
      not read CRDs gets no answer (null), which never reads as "the controller is updating".

  state (`.sync.state`), in the order the cases are tried (the widgets map the state to their catalog keys):
    denied | deleting | paused | updating   the button is DISABLED, its tooltip says why; no text beside it
    idle        no request has been made (the annotation is absent): no text
    requested   the echo is not the annotation: "Sync requested; waiting for the controller". There is no timer and no timeout: it
                stays until the controller echoes, and the page is refreshed by the live feed when it does
    synced      the echo is the annotation and Synced is not False: "Synced <lastReconcileRequestTime>"
    failed      the echo is the annotation and Synced is False: "Sync failed: <the condition's reason>"
  A value that is not the annotation's CURRENT one is never compared: a newer request from someone else supersedes this one.

  Both stages iterate over the one composition the page shows (the same choice as the header: the link's kind, else the outermost).
*/}}
{{- define "compositions.syncNowTarget" -}}
{{ include "compositions.pickItem" . }}
def syncTarget:
.name as $n | .namespace as $ns
| (pickItem([ .found[]? | select(.metadata.name == $n and .metadata.namespace == $ns)
              | {av: (.apiVersion // ""), k: (.kind // ""), n: .metadata.name, ns: .metadata.namespace,
                 paths: [ (.status.managed // [])[]? | .path? | strings ], v: .} ];
             (.apiVersion // ""); (.kind // "")) | map(.v)[0]) as $d
| if $d == null then []
  else ([ ((.crds // []) + (.namedkind // []))[]? | select(.group == ($d.apiVersion | split("/")[0]) and .kind == $d.kind) ][0].plural // "") as $p
       | if $p == "" then [] else [ { plural: $p, namespace: $d.metadata.namespace, name: $d.metadata.name } ] end end;
syncTarget
{{- end -}}

{{- define "compositions.syncNowSteps" -}}
{{/* Whether THIS caller may patch the composition: `patch` on its kind, named. */}}
- name: maySync
  dependsOn:
    name: found
    iterator: >-
      {{- include "compositions.syncNowTarget" . | nindent 6 }}
  continueOnError: true
  errorKey: maySyncError
  access:
    verb: patch
    group: composition.krateo.io
    resource: ${ .plural }
    namespace: ${ .namespace }
    name: ${ .name }
{{/* The kind's CRD, as the caller, reduced to {<version>: carries status.lastReconcileRequest}. A CRD that cannot be read leaves no answer. */}}
- name: syncCrd
  dependsOn:
    name: found
    iterator: >-
      {{- include "compositions.syncNowTarget" . | nindent 6 }}
  path: ${ "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/" + .plural + ".composition.krateo.io" }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: syncCrdError
  filter: '{ versions: ([ .syncCrd.spec.versions[]? | { key: .name, value: ((.schema.openAPIV3Schema.properties.status.properties.lastReconcileRequest // null) != null) } ] | from_entries) }'
{{- end -}}

{{- define "compositions.syncNowDefs" -}}
def syncNow($d; $may; $crd):
  ($d.metadata.annotations // {}) as $an
  | ($an["krateo.io/reconcile-requested-at"] // "") as $req
  | ($d.status // {}) as $st
  | (($st.lastReconcileRequest // "") | tostring) as $echo
  | ([ ($st.conditions // [])[]? | select(.type == "Synced") ][0] // {}) as $synced
  | ([ ($st.conditions // [])[]? | select(.type == "Ready") ][0] // {}) as $ready
  | (((($ready.reason // "") == "ReconcilePaused") or (($ready.reason // "") == "ReconcileGracefullyPaused")) or ((($an["krateo.io/paused"] // "") | tostring) == "true")) as $paused
  | (($d.metadata.deletionTimestamp // "") != "") as $deleting
  | ((($d.apiVersion // "") | split("/")[1]) // "") as $ver
  | (($crd | if type == "array" then .[0] else . end) | if type == "object" and ((.versions // {}) | has($ver)) then (.versions[$ver] | not) else false end) as $updating
  | (if $may == false then "denied"
     elif $deleting then "deleting"
     elif $paused then "paused"
     elif $updating then "updating"
     elif $req == "" then "idle"
     elif $echo != $req then "requested"
     elif ($synced.status // "") == "False" then "failed"
     else "synced" end) as $state
  | { state: $state,
      requested: $req,
      disabled: ($state | IN("denied", "deleting", "paused", "updating")),
      textParams: (if $state == "synced" then { when: ("{moment:" + (($st.lastReconcileRequestTime // $synced.lastTransitionTime // "") | tostring) + "}") }
                   elif $state == "failed" then { reason: (($synced.reason // "ReconcileError") | tostring) } else {} end),
      time: (($st.lastReconcileRequestTime // "") | tostring) };
{{- end -}}
