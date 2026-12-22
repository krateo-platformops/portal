{{/*
  portal.agentsStateDefs — which part of the agent plane this platform does not serve, as ONE fact every Agents page reads.

  The assistant (the kagent.dev kinds: agents, model configs, tool servers) and its gateway (gateway.networking.k8s.io routes and
  agentgateway.dev policies) are separate installs, and a platform can have either, both or none. A kind that is not served is told apart
  from an empty list, a refusal and a failed read by the same rule the other pages use (dashboard-inbox, portal.readFailureDefs): EVERY entry
  of the stage's errorKey is a 404. Anything else (403, 5xx, a timeout, a mix) is a failed read and says nothing about installation, and an
  empty list with no errorKey is the caller's refilter or a platform with no agents, which no page may call "not installed".

    notServed($e)                                   true when every entry of the errorKey $e is a 404 Status;
    agentsMissing($agents; $routes; $policies)      { assistantMissing, gatewayMissing, missing }, missing one of
                                                    "assistant" | "gateway" | "both" | "" (the part that is not there);
                                                    the gateway is missing when its routes OR its policies are not served.

  Free of single quotes, so it can sit in a single-quoted `${ ... }` expression; include with `{{- include "portal.agentsStateDefs" . | nindent N }}`.
*/}}
{{- define "portal.agentsStateDefs" -}}
def notServed($e): if $e == null then false else ([ ($e | if type == "array" then .[] else . end) ]) as $l | (($l | length) > 0) and all($l[]; type == "object" and .code == 404) end;
def agentsMissing($agents; $routes; $policies): notServed($agents) as $a | (notServed($routes) or notServed($policies)) as $g | { assistantMissing: $a, gatewayMissing: $g, missing: (if $a and $g then "both" elif $a then "assistant" elif $g then "gateway" else "" end) };
{{- end }}
