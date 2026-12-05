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
