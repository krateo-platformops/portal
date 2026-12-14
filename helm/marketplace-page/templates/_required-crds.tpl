{{/*
  portal.marketplaceRequiredCrds — the CRDs a Marketplace chart declares it needs: its newest index entry's
  krateo.io/requires-crds annotation, a comma list of CRD names (group-qualified plural, as
  `kubectl get crd` names them), each an iterator element {crd: <name>}. Empty when there is no name, no entry
  or no declaration. A name is kept only when it is a valid CRD name, because it is spliced into a path
  (scripts/lint-ra-secrets.py reads one field per path segment). Defs only, no single quote and no `#`.

  The vocabulary of krateo.io/requires-*:
    requires-<component>: <version range>   the installer component and the range the chart needs. Listed as
                                            declared; not checked from here (no read maps a component to an object).
    requires-<component>-reason: <text>     why, shown beside it.
    requires-crds: <crd>[,<crd>...]         each CRD must exist and be Established. CHECKED as the caller.
*/}}
{{- define "portal.marketplaceRequiredCrds" -}}
def requiredCrds:
  withLive
  | ((.name // "") | tostring) as $n
  | (if $n == "" then [] else (((.catalog // {}).entries[$n]) // ((.operators // {}).entries[$n]) // [] | [ .[] | objects ]) end) as $vers
  | ($vers | sort_by(.version // "" | withLiveVer) | reverse | .[0] // {}) as $latest
  | [ ((($latest.annotations // {})["krateo.io/requires-crds"] // "") | tostring | split(",") | .[] | gsub("^\\s+|\\s+$"; "")
       | select(test("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")) | { crd: . }) ];
{{- end -}}
