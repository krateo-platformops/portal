{{/*
  THE PAGE'S SHARED PIECES: the refusal text of a decision, and the jq of the one read.

  THE REFUSAL. A decision is a merge PATCH of spec.decision on an AccessRequest, sent with the signed-in
  person's own credential. identity-lifecycle's Kyverno policy (NamespacedValidatingPolicy
  `identity-lifecycle-access-request-decided-by`) refuses it when the person is not a decider, and its message is
  exactly:
    only a member of the decider groups or a listed decider changes spec.decision, never a ServiceAccount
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
     body). Cuts everything up to and including the prefix and the spaces after it. No single quote, so it can sit in a
     single-quoted YAML string. */}}
{{- define "accessrequests.guardRefusal" -}}
(.response.message // "") as $m | ({{ include "accessrequests.refusalPrefix" . | toJson }}) as $p | ($m | split($p)) as $parts | if ($parts | length) > 1 then ($parts[1:] | join($p) | sub("^\\s+"; "")) else $m end
{{- end -}}
{{/* The read's filter. THE WHITELIST IS THE PRIVACY BOUNDARY: each request is rebuilt from the fields the page shows, so
     spec.phone, spec.consentNewsletter, spec.consentProcessing, spec.hubspotContactId, spec.submissionUID, status.keycloakUserId and
     the whole status.hubspot block never leave the server. Nothing is copied wholesale (no `.spec`, no `. + {}`).
     `decision` is Pending when absent, as the Kyverno policy reads it. */}}
{{- define "accessrequests.filter" -}}
def s: if type == "string" then . else "" end;
def phaseTag:
  { Onboarded:   { color: "green",  tooltip: "" },
    Approved:    { color: "blue",   tooltip: "" },
    UserCreated: { color: "blue",   tooltip: "" },
    EmailQueued: { color: "blue",   tooltip: "" },
    Conflict:    { color: "orange", tooltip: "The username is already taken. The person has to ask again with another username." },
    Rejected:    { color: "gray",   tooltip: "" } };
def row:
  ((.spec.decision | s) | if . == "" then "Pending" else . end) as $decision
  | ((.status.phase | s) | if . == "" or . == "Pending" then $decision else . end) as $phase
  | { name: (.metadata.name | s),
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
      phaseTooltip: (phaseTag[$phase].tooltip // ""),
      decidedBy: (.status.decidedBy | s),
      decidedAt: (.status.decidedAt | s) };
[ (.requests.items // [])[] | row ] as $all
| ($all | map(select(.decision == "Pending")) | sort_by([.createdAt, .name])) as $waiting
| ($all | map(select(.decision != "Pending")) | sort_by([(if .decidedAt == "" then .createdAt else .decidedAt end), .name]) | reverse) as $decided
| ("Access requests: " + ($waiting | length | tostring) + " waiting for a decision, " + ($decided | length | tostring) + " decided. Which should I look at first, and what does each status mean?") as $prompt
| { waiting: $waiting, decided: $decided, waitingCount: ($waiting | length), decidedCount: ($decided | length),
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
{{/* The refusal of an agent client decision, as the sentence a person can act on. Three shapes reach it (`.response` is the whole Status body snowplow /call forwards):
       a CRD rule, 422 Invalid: `details.causes[0].message` is `Invalid value: "<value>": <sentence>`; the sentence is what follows the `Invalid value` lead.
this feature's Kyverno policy, 400, no reason, no details: `message` is `admission webhook "<name>" denied the request: Policy <release>-agent-client-request-decided-by failed: <sentence>`;
         the sentence is what follows. The match is on the policy's fixed suffix `agent-client-request-decided-by`, with any release prefix and whatever the webhook is called (both vary with the
         release and the Kyverno version). Another policy's denial (a cluster rule, the People policy) is NOT cut: its prefix says who refused.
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
  | if $phase == "Enabled" and ($reason == "Revoking" or $decision == "Revoked") then { label: "Revoking…", color: "blue", tooltip: (if $reason == "Revoking" and $msg != "" then $msg else "Keycloak has not recorded the revoke yet." end) }
    elif $phase == "Enabled" then { label: "Enabled", color: "green", tooltip: "" }
    elif $phase == "Rejected" then { label: "Rejected", color: "gray", tooltip: "" }
    elif $phase == "Revoked" then { label: "Revoked", color: "gray", tooltip: "" }
    elif $phase == "ClientGone" then { label: "Client deleted", color: "orange", tooltip: "The client was deleted in Keycloak after the decision." }
    elif $phase == "Pending" and $reason == "EnablementFailed" then { label: "Enablement failed", color: "red", tooltip: $msg }
    elif $phase == "Pending" and $reason != "" and $reason != "Enabling" then { label: "Not applied", color: "red", tooltip: $msg }
    elif $decision == "Rejected" then { label: "Rejected", color: "gray", tooltip: "" }
    elif $decision == "Pending" then { label: $phase, color: "gray", tooltip: $msg }
    else { label: "Enabling…", color: "blue", tooltip: (if $msg != "" then $msg else "Keycloak has not recorded the change yet." end) } end;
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
      statusTooltip: $st.tooltip,
      neverEnabled: (.status.cleanupCandidate == true),
      decidedBy: (.status.decidedBy | s),
      decidedAt: (.status.decidedAt | s),
      revokedBy: (.status.revokedBy | s),
      revokedAt: (.status.revokedAt | s),
      revocable: ($st.label == "Enabled") };
((.q // "") | s | sub("^\\s+"; "") | sub("\\s+$"; "")) as $qRaw
| ($qRaw | ascii_downcase) as $q
| [ (.requests.items // [])[] | row | select($q == "" or (.clientId | ascii_downcase | startswith($q))) ] as $all
| ($all | map(select(.decision == "Pending" and .phase == "Pending")) | sort_by([.registeredAt, .requestName])) as $waiting
| ($all | map(select(((.decision == "Pending" and .phase == "Pending") or .phase == "Observing") | not)) | sort_by([(if .decidedAt == "" then .registeredAt else .decidedAt end), .requestName]) | reverse) as $decided
| ($all | map(select(.phase == "Observing")) | length) as $observing
| { waiting: $waiting, decided: $decided, waitingCount: ($waiting | length), decidedCount: ($decided | length), observingCount: $observing,
    observingText: (if $observing == 0 then ""
                    elif $observing == 1 then "1 more registration is still being read from Keycloak. It appears here when its details are in, usually within seconds."
                    else ($observing | tostring) + " more registrations are still being read from Keycloak. They appear here when their details are in, usually within seconds." end),
    waitingEmptyText: (if $qRaw == "" then "Nothing is waiting for a decision." else "No waiting client starts with " + $qRaw + "." end),
    decidedEmptyText: (if $qRaw == "" then "No agent client has been decided yet." else "No decided client starts with " + $qRaw + "." end),
    searchQuery: $qRaw }
{{- end -}}
