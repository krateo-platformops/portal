{{/* A condition's state in words, with the catalog key beside it. The label an agent's conditions produce ("NotReady", "NotAccepted",
     "ReadyUnknown", "AcceptedUnknown") is a code: it must not reach the person. statusWord returns [words, key]; a condition type this does not know
     (any other type that is True) keeps its raw name and has no key, never a wrong word. */}}
{{- define "portal.agentStatusWords" -}}
def statusWord($l): ({ "NotReady": ["Not ready", "app.agents.status.not-ready"], "NotAccepted": ["Not accepted", "app.agents.status.not-accepted"],
                       "ReadyUnknown": ["Readiness unknown", "app.agents.status.ready-unknown"], "AcceptedUnknown": ["Acceptance unknown", "app.agents.status.accepted-unknown"] })[$l] // [$l, ""];
def statusWords($labels): $labels | map(statusWord(.)[0]) | join(" · ");
def statusKeyOf($labels): if ($labels | length) == 1 then statusWord($labels[0])[1] else "" end;
{{- end -}}
