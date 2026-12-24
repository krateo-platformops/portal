{{/*
  THE PAGE'S SHARED PIECES: the refusal text of a decision, and the jq of the one read.

  THE REFUSAL. A decision is a merge PATCH of spec.decision on an AccessRequest, sent with the signed-in
  person's own credential. identity-lifecycle's Kyverno policy (NamespacedValidatingPolicy
  `identity-lifecycle-access-request-decided-by`) refuses it when the person is not a decider, and its message is
  exactly:
    only a member of the decider groups or a listed decider changes spec.decision or spec.priorTrialChoice, never a ServiceAccount
  The apiserver wraps that with the policy's name; the toast shows the sentence alone.

  CAPTURED: the refusal was measured on a live apiserver with identity-lifecycle 0.6.4 on kind (by the keycloak
  session): HTTP 400, no `reason`, and a message of the form
    admission webhook "<webhook name>" denied the request: <the prefix defined below> <sentence>
  The wrapper is Kyverno's `Policy <name> failed: <message>`, after the webhook's own words. The prefix below is the
  ONE constant (the test pins that it is written once) and matches that capture; the webhook name before it is not matched, so it can change without breaking the page. Both actions, the
  test and the test's sample message read it from this define, and the test carries the captured body verbatim. A
  message that does not carry it (an RBAC 403, for one) is shown as it came.
*/}}
{{- define "accessrequests.refusalPrefix" -}}
Policy identity-lifecycle-access-request-decided-by failed:
{{- end -}}
{{/* The refusal as the action's errorMessage: a jq expression over the action's input (`.response` is the refused write's
     body). Cuts everything up to and including the prefix and the spaces after it. A refusal of the CRD's own rules (identity-lifecycle
     #82: "spec.priorTrialChoice is part of an approval: it needs a decision", "spec.priorTrialChoice cannot be changed or removed once
     set") reaches the person as the apiserver's `<Kind>.<group> "<name>" is invalid: <field>: Invalid value: "<type>": <sentence>`: that
     wrapper is cut too and the sentence stays (it is the CRD's text, data, so no catalog key can name it). No single quote, so it can sit in a
     single-quoted YAML string. */}}
{{- define "accessrequests.guardRefusal" -}}
(.response.message // "") as $m | ({{ include "accessrequests.refusalPrefix" . | toJson }}) as $p | ($m | split($p)) as $parts | if ($parts | length) > 1 then ($parts[1:] | join($p) | sub("^\\s+"; "")) elif ($m | test("^[^ ]+ \"[^\"]*\" is invalid: .*Invalid value: \"[^\"]*\": ")) then ($m | sub("^[^ ]+ \"[^\"]*\" is invalid: .*?Invalid value: \"[^\"]*\": "; "")) else $m end
{{- end -}}
{{/* The read's filter. THE WHITELIST IS THE PRIVACY BOUNDARY: each request is rebuilt from the fields the page shows, so
     spec.phone, spec.consentNewsletter, spec.consentProcessing, spec.hubspotContactId, spec.submissionUID, status.keycloakUserId and
     the whole status.hubspot block never leave the server. Nothing is copied wholesale (no `.spec`, no `. + {}`).
     `decision` is Pending when absent, as the Kyverno policy reads it. */}}
{{/* The jq definitions both reads share: `s` and `row`, the whitelisted shape of ONE request. The review read (restaction.access-request-review) and the list read
     (accessrequests.filter) rebuild a request the same way, so a request is never shown in the panel with a field the list was not allowed to carry. */}}
{{- define "accessrequests.rowDefs" -}}
def s: if type == "string" then . else "" end;
def phaseTag:
  { Onboarded:   { color: "green",  tooltip: "" },
    Approved:    { color: "blue",   tooltip: "" },
    UserCreated: { color: "blue",   tooltip: "" },
    EmailQueued: { color: "blue",   tooltip: "" },
    Conflict:    { color: "orange", tooltip: "The username is already taken. The person has to ask again with another username." },
    AwaitingPriorTrialChoice: { color: "orange", tooltip: "" },
    Rejected:    { color: "gray",   tooltip: "" } };
def display: ([ (.spec.firstName | s), (.spec.lastName | s) ] | map(select(. != "")) | join(" ")) as $n | if $n != "" then $n elif (.spec.username | s) != "" then (.spec.username | s) else (.spec.email | s) end;
def row:
  ((.spec.decision | s) | if . == "" then "Pending" else . end) as $decision
  | ((.status.phase | s) | if . == "" or . == "Pending" then $decision else . end) as $phase
  | ([ (.status.conditions // [])[] | select(.type == "Ready") | (.message | s) ][0] // "") as $readyMsg
  | { name: (.metadata.name | s),
      display: display,
      username: (.spec.username | s),
      firstName: (.spec.firstName | s),
      lastName: (.spec.lastName | s),
      email: (.spec.email | s),
      company: (.spec.company | s),
      country: (.spec.country | s),
      useCase: (.spec.useCase | s),
      source: (.spec.source | s),
      createdAt: (.metadata.creationTimestamp | s),
      decision: $decision,
      phase: $phase,
      phaseColor: (phaseTag[$phase].color // "gray"),
      phaseTooltip: (if $phase == "AwaitingPriorTrialChoice" then $readyMsg else (phaseTag[$phase].tooltip // "") end),
      phaseTooltipKey: (if $phase == "Conflict" then "app.access-requests.decided.conflict-tooltip" else "" end),
      awaitingChoice: ($phase == "AwaitingPriorTrialChoice"),
      priorExpiredAt: (.status.priorTrial.expiredAt | s),
      priorResolution: (.status.priorTrial.resolution | s),
      decidedBy: (.status.decidedBy | s),
      decidedAt: (.status.decidedAt | s),
      rejectReason: ((.status.rejectReason | s) | .[0:500]),
      conflictAttempts: ((.status.conflict.attempts // 0) | if type == "number" then . else 0 end),
      conflictMax: ((.status.conflict.maxAttempts // 0) | if type == "number" then . else 0 end),
      conflictExhausted: ((.status.conflict.exhaustedAt | s) != "") };
{{- end -}}
{{- define "accessrequests.filter" -}}
{{ include "accessrequests.rowDefs" . }}
def needle: [ .display, .username, .email, .company ] | map(ascii_downcase) | join(" ");
def inConflict: .phase == "Conflict";
((.q // "") | s | sub("^\\s+"; "") | sub("\\s+$"; "")) as $pqRaw
| ($pqRaw | ascii_downcase) as $pq
| ((.status // "") | s | if . == "approved" or . == "rejected" or . == "attention" then . else "all" end) as $status
| [ (.requests.items // [])[] | row ] as $every
| ($every | map(select($pq == "" or (needle | contains($pq))))) as $all
| ($all | map(select(.decision == "Pending" or .awaitingChoice)) | sort_by([.createdAt, .name])) as $waiting
| ($all | map(select(.decision != "Pending" and (.awaitingChoice | not))) | sort_by([(if .decidedAt == "" then .createdAt else .decidedAt end), .name]) | reverse) as $decidedAll
| ($decidedAll | map(select($status == "all" or ($status == "approved" and .decision == "Approved") or ($status == "rejected" and .decision == "Rejected") or ($status == "attention" and inConflict)))) as $decided
| ("Account requests: " + ($every | map(select(.decision == "Pending" or .awaitingChoice)) | length | tostring) + " waiting for a decision, " + ($every | map(select(.decision != "Pending" and (.awaitingChoice | not))) | length | tostring) + " decided. Which should I look at first, and what does each status mean?") as $prompt
| { waiting: $waiting, decided: $decided, waitingCount: ($waiting | length), decidedCount: ($decided | length),
    filtered: ($pq != "" or $status != "all"),
    searching: ($pq != ""),
    searchQuery: $pqRaw,
    statusFilter: $status,
    statusCounts: { all: ($decidedAll | length), approved: ($decidedAll | map(select(.decision == "Approved")) | length),
                    rejected: ($decidedAll | map(select(.decision == "Rejected")) | length), attention: ($decidedAll | map(select(inConflict)) | length) },
    askHref: ("/access-requests?ask=" + ($prompt | @uri)) }
{{- end -}}
{{/*
  THE AGENT CLIENTS TAB (identity-lifecycle 0.7.0, AgentClientRequest). Everything below renders only when the chart value
  `agentClients.enabled` is true; absent or false, no object of the tab exists and the People page renders as before.
*/}}
{{/* "true" when the Agent clients tab is on, empty otherwise. The one place the flag is read: `agentClients` may be absent
     (an older values file, a componentValues that never names it), so it is read with `dig`, never as `.Values.agentClients.enabled`. */}}
{{- define "accessrequests.agentClients" -}}
{{- if (dig "agentClients" "enabled" false $.Values.AsMap) -}}true{{- end -}}
{{- end -}}
{{/* The URL params this page's widgets receive, as a keyExtras list body (and the page root's krateo.io/filter-keys, comma-joined by the caller): `q` is the one search
     both tabs share (each applies it to its own fields), `status` the Decided filter. Every widget reachable from the page declares all of them: snowplow
     declines to cache a widget that receives an extra it does not declare. */}}
{{- define "accessrequests.keyExtras" -}}
q, status
{{- end -}}
{{/* The refusal of an agent client decision, as the sentence a person can act on (`.response` is the whole Status body snowplow /call forwards). Three shapes reach it:
       a CRD rule, 422 Invalid: `details.causes[0].message` is `Invalid value: "<value>": <sentence>`; the sentence is what follows the `Invalid value` lead;
       this feature's Kyverno policy, 400, no reason: `message` is `admission webhook "<name>" denied the request: Policy <release>-agent-client-request-decided-by failed: <sentence>`; the sentence follows.
         The match is on the policy's fixed suffix, with any release prefix and whatever the webhook is called. Another policy's denial is NOT cut: its prefix says who refused;
       anything else (an RBAC refusal, a 5xx, an empty body): `message`, unchanged, or empty. No single quote may appear below: the expression sits in a YAML single-quoted scalar. */}}
{{- define "accessrequests.agentClientGuardRefusal" -}}
(.response // {}) as $r | ($r.details.causes[0].message? // null) as $c | ($r.message? // "") as $m | if ($c | type) == "string" and ($c | length) > 0 then ($c | sub("^Invalid value: \"[^\"]*\": "; "")) elif ($m | type) == "string" and ($m | test("Policy \\S*agent-client-request-decided-by failed: ")) then ($m | capture("Policy \\S*agent-client-request-decided-by failed: (?<s>[\\s\\S]*)$") | .s) else $m end
{{- end -}}
{{/* The Agent clients read's filter. THE WHITELIST IS THE BOUNDARY: each request is rebuilt from the fields the tables show; of `.status.conditions` only the Ready condition's
     message leaves, as the Status hover text. The rest of the conditions, the metadata and every other field never leave the server. The client name is the client's own free text: it is cut to the 200
     characters identity-lifecycle admits, and goes out as a string, never as markup.
       waiting          decision Pending AND phase Pending (the one phase a decision is accepted in), oldest registration first
       observingCount   requests whose phase is Observing (or not yet set): their details are still being read; counted, never listed
       decided          EVERYTHING else, newest decision first (a request is in exactly one of waiting, observing or decided), including one whose
                        client was deleted before anyone decided: decision "—", status "Client deleted"
     ?q= (the search box) is a prefix of the client ID, case-insensitive, applied to all three. */}}
{{- define "accessrequests.agentClientFilter" -}}
def s: if type == "string" then . else "" end;
def ready: ((.status.conditions // []) | if type == "array" then map(select(type == "object" and .type == "Ready")) else [] end | .[0] // {});
def statusOf($decision; $phase; $ready):
  ($ready.reason | s) as $reason
  | (($ready.message | s) | .[0:500]) as $msg
  | if $phase == "Enabled" and ($reason == "Revoking" or $decision == "Revoked") then { label: "Revoking…", labelKey: "revoking", color: "blue", tooltip: (if $reason == "Revoking" and $msg != "" then $msg else "Your identity provider has not recorded the revoke yet." end), tipKey: (if $reason == "Revoking" and $msg != "" then "" else "app.access-requests.clients.revoking-tooltip" end) }
    elif $phase == "Enabled" then { label: "Enabled", color: "green", tooltip: "", labelKey: "enabled" }
    elif $phase == "Revoked" then { label: "Revoked", color: "gray", tooltip: "", labelKey: "revoked" }
    elif $phase == "Rejected" then { label: "Rejected", color: "gray", tooltip: "", labelKey: "rejected" }
    elif $phase == "ClientGone" then { label: "Client deleted", labelKey: "client-deleted", color: "orange", tooltip: "The client was deleted in Keycloak after the decision.", tipKey: "app.access-requests.clients.client-gone-tooltip" }
    elif $phase == "Pending" and $reason == "EnablementFailed" then { label: "Enablement failed", labelKey: "enablement-failed", color: "red", tooltip: $msg }
    elif $phase == "Pending" and $reason != "" and $reason != "Enabling" then { label: "Not applied", labelKey: "not-applied", color: "red", tooltip: $msg }
    elif $decision == "Rejected" then { label: "Rejected", color: "gray", tooltip: "", labelKey: "rejected" }
    elif $decision == "Pending" then { label: $phase, color: "gray", tooltip: $msg }
    else { label: "Enabling…", labelKey: "enabling", color: "blue", tooltip: (if $msg != "" then $msg else "Keycloak has not recorded the change yet." end), tipKey: (if $msg != "" then "" else "app.access-requests.clients.enabling-tooltip" end) } end;
def callback:
  ((.status.redirectUris // []) | if type == "array" then . else [] end
   | [ .[] | s | capture("^http://127\\.0\\.0\\.1:(?<port>[0-9]+)/oauth/(mcp/)?callback$")? | "127.0.0.1:" + .port ] | unique | join(", "));
def scopes:
  (((.status.defaultClientScopes // []) + (.status.optionalClientScopes // [])) | map(select(type == "string"))
   | reduce .[] as $x ([]; if any(.[]; . == $x) then . else . + [$x] end) | join(", "));
def row:
  ((.spec.decision | s) | if . == "" then "Pending" else . end) as $decision
  | ((.status.phase | s) | if . == "" then "Observing" else . end) as $phase
  | statusOf($decision; $phase; ready) as $st
  | { requestName: (.metadata.name | s),
      clientId: (.spec.clientId | s),
      name: ((.status.clientName | s) | .[0:200]),
      callback: callback,
      scopes: scopes,
      registeredAt: (.spec.registeredAt | s),
      decision: $decision,
      phase: $phase,
      status: $st.label,
      statusColor: $st.color,
      statusKey: ({ "client-deleted": "app.access-requests.clients.status-client-deleted", "enabled": "app.access-requests.clients.status-enabled", "enablement-failed": "app.access-requests.clients.status-enablement-failed", "enabling": "app.access-requests.clients.status-enabling", "not-applied": "app.access-requests.clients.status-not-applied", "rejected": "app.access-requests.clients.status-rejected", "revoked": "app.access-requests.clients.status-revoked", "revoking": "app.access-requests.clients.status-revoking" }[$st.labelKey // ""] // ""),
      statusTooltip: $st.tooltip,
      statusTooltipKey: ($st.tipKey // ""),
      neverEnabled: (.status.cleanupCandidate == true),
      decidedBy: (.status.decidedBy | s),
      decidedAt: (.status.decidedAt | s),
      revokedBy: (.status.revokedBy | s),
      revokedAt: (.status.revokedAt | s),
      revocable: ($st.label == "Enabled") };
. as $root
| ((.q // "") | s | sub("^\\s+"; "") | sub("\\s+$"; "")) as $qRaw
| ($qRaw | ascii_downcase) as $q
| [ (.requests.items // [])[] | row | select($q == "" or (.clientId | ascii_downcase | startswith($q))) ] as $all
| ($all | map(select(.decision == "Pending" and .phase == "Pending")) | sort_by([.registeredAt, .requestName])) as $waiting
| ($all | map(select(((.decision == "Pending" and .phase == "Pending") or .phase == "Observing") | not)) | sort_by([(if .decidedAt == "" then .registeredAt else .decidedAt end), .requestName]) | reverse) as $decided
| ((.status // "") | s | if . == "approved" or . == "rejected" or . == "attention" then . else "all" end) as $status
| def isFlagged: .statusColor == "red" or .statusColor == "orange";
  def isApproved: .decision == "Approved";
  def isRejected: .decision == "Rejected" or .phase == "Rejected";
  ($decided | map(select($status == "all" or ($status == "approved" and isApproved) or ($status == "rejected" and isRejected) or ($status == "attention" and isFlagged)))) as $shown
| ($all | map(select(.phase == "Observing")) | length) as $observing
| { waiting: $waiting, decided: $shown, waitingCount: ($waiting | length), decidedCount: ($shown | length), observingCount: $observing,
    decideDenied: ((($root.mayDecide | if type == "array" then .[0] else null end) | if type == "object" then .allowed else null end) == false),
    statusFilter: $status,
    statusCounts: { all: ($decided | length), approved: ($decided | map(select(isApproved)) | length), rejected: ($decided | map(select(isRejected)) | length), attention: ($decided | map(select(isFlagged)) | length) },
    observingText: (if $observing == 0 then ""
                    elif $observing == 1 then "1 more registration is still being read from Keycloak. It appears here when its details are in, usually within seconds."
                    else ($observing | tostring) + " more registrations are still being read from Keycloak. They appear here when their details are in, usually within seconds." end),
    waitingEmptyText: (if $qRaw == "" then "Nothing is waiting for a decision." else "No waiting client starts with " + $qRaw + "." end),
    decidedEmptyText: (if $status != "all" then "No decided client has this status." elif $qRaw == "" then "No agent client has been decided yet." else "No decided client starts with " + $qRaw + "." end),
    searchQuery: $qRaw }
{{- end -}}
