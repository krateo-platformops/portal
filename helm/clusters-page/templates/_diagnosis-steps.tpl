{{/* The first step of a cluster's diagnosis, said ONCE for the two places that show it: the cluster page (the first of the
     steps under its diagnosis, restaction.cluster-detail) and the cluster's card on /clusters (the "Next:" after the
     reason, restaction.clusters-list). Chart-local on purpose: portal.targetHealthDefs is a byte-identical copy shared
     with other charts, and the step is this page's wording.

     Defs only (and `#` comment lines): it opens a jq program in a filter block.
       diagnosisCause  the cause from the Ready reason (the structured one first), else the two message prefixes an older
                       core-provider writes, else Down; VersionTooOld is Ready False on a HEALTHY connection, so only when
                       the connection is not Down; "NotProbed" when nothing at all is recorded ($unprobed).
       firstStep       the step, "" for a cause with nothing to do (NotProbed) or no cause. $sns is the Secret's namespace,
                       "" when it is not known. */}}
{{- define "clusters.diagnosisDefs" -}}
def diagnosisCause($reason; $msg; $down; $below; $unprobed): if ($reason | IN("CredentialsUnreadable", "AuthFailed", "Unreachable", "TargetIsHub")) then $reason elif $down and ($msg | startswith("cannot build target clients")) then "CredentialsUnreadable" elif $down and ($msg | startswith("target discovery failed")) then "DiscoveryFailed" elif $down then "Down" elif $below then "VersionTooOld" elif $unprobed then "NotProbed" else "" end;
def firstStep($cause; $sns): ({ "CredentialsUnreadable": ("Check the Secret exists in " + (if $sns != "" then $sns else "the namespace named on the cluster’s page" end) + "."), "AuthFailed": "The token or certificate may have expired. If an ExternalSecret renews it, check that it is Ready.", "Unreachable": "Check the API server address in the kubeconfig is still the cluster's address.", "DiscoveryFailed": "Check the API server address in the kubeconfig is still the cluster's address.", "Down": "Read the message under Details.", "TargetIsHub": "Deploy here with a local blueprint: leave the blueprint's cluster as This platform (hub).", "VersionTooOld": "Upgrade the cluster to Kubernetes 1.36 or later." }[$cause] // "");
{{- end -}}
