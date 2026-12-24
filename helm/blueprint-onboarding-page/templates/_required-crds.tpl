{{/* COPIED FROM helm/marketplace-page/templates/_required-crds.tpl into the blueprint onboarding page, which reads the same prerequisites before the sandbox Run as the Marketplace entry page does (the same declarations, the same reads, the same words). Copied rather than referenced: a define lives in the chart that declares it. */}}
{{/*
  portal.marketplaceRequiredCrds — the CRDs a Marketplace chart declares it needs: its newest index entry's
  krateo.io/requires-crd annotation, a comma list of CRD names (group-qualified plural, as
  `kubectl get crd` names them), each an iterator element {crd: <name>}. Empty when there is no name, no entry
  or no declaration. A name is kept only when it is a valid CRD name, because it is spliced into a path
  (scripts/lint-ra-secrets.py reads one field per path segment). Defs only, no single quote and no `#`.

  The vocabulary of krateo.io/requires-*:
    requires-<component>: <version range>   the installer component and the range the chart needs. Listed as
                                            declared; not checked from here (no read maps a component to an object).
    requires-<component>-reason: <text>     why, shown beside it.
    requires-crd: <crd>[,<crd>...]         each CRD must exist and be Established. CHECKED as the caller.
    requires-namespace: <ns>[,<ns>...]     each namespace must exist. CHECKED as the caller (_required-kinds.tpl): met; "not found
                                            here" only when the caller may get it and it is absent; otherwise "can not be
                                            checked with your access" (a refused read and an absent namespace read alike).
    requires-provider: <plural>.<group>[,...]
                                            at least one object of that kind must be Ready (condition Ready=True), listed as
                                            the caller. met, not met (none Ready), not found (no server serves the kind), or
                                            "can not be checked with your access" when the caller's own list is refused: never
                                            reported as missing. No Secret is named or read.
    requires-<x>-reason                     for every form above: why, shown beside the requirement.
    requires-<anything else>                a component name, as above; one this does not know reads "not found here" and
                                            changes nothing else. requires-namespace and requires-provider are NOT components.
    NOT UNDERSTOOD (charts PUBLISHING.md rule 21): an invalid name in crd, namespace or provider, a near miss of a reserved word
                                            (requires-crds, -namespaces, -providers, a case or separator variant) and requires-target (reserved, no checker)
                                            are SHOWN with the word as written, counted as could-not-be-checked, never as met. The near miss
                                            names the word it likely meant. A chart named like a reserved word or its plural cannot be required.
*/}}
{{- define "portal.marketplaceRequiredCrds" -}}
def requiredCrds:
  withLiveOne
  | ((.name // "") | tostring) as $id
  | (($id | split("~")[0]) // "") as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$id]) // ((.operators // {}).entries[$id]) // [] | [ .[] | objects ]) end) as $vers
  | ($vers | sort_by(.version // "" | withLiveVer) | reverse | .[0] // {}) as $latest
  | [ ((($latest.annotations // {})["krateo.io/requires-crd"] // "") | tostring | split(",") | .[] | gsub("^\\s+|\\s+$"; "")
       | select(test("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")) | { crd: . }) ];
{{- end -}}
