{{/* Shared by restaction.registry-probe and restaction.registry-credentials (the Add page's Form reads the probe it started): the read steps of one
     RegistryProbe, and the jq that turns them into its view. Pass the root context ($). */}}
{{- define "portal.registryProbeSteps" -}}
{{- $ns := .Release.Namespace -}}
{{/* GATED ON the extras probeName (the Add page) or name (the result address) (the input gate, scripts/lint-ra-paths.py): without one the step makes no call. The name is */}}
{{/* reduced to the characters a registry name may hold, so it is one path segment. */}}
- name: probe
  dependsOn:
    name: ""
    iterator: '[ { name: ((.probeName // .name // "") | gsub("[^a-z0-9-]"; "")) } | select(.name != "") ]'
  path: ${ "/apis/marketplace.krateo.io/v1alpha1/namespaces/{{ $ns }}/registryprobes/" + .name }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: probeError
- name: portalDef
  path: /apis/core.krateo.io/v1alpha1/namespaces/{{ $ns }}/compositiondefinitions/portal
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: portalDefError
  filter: >
    { apiVersion: (.portalDef.status.apiVersion // ""), resource: (.portalDef.status.resource // "") }
- name: portal
  dependsOn:
    name: portalDef
    iterator: '[ .portalDef | objects | select((.apiVersion // "") | test("^[^/]+/[^/]+$")) | select((.resource // "") != "") | { resource: .resource } + ((.apiVersion | split("/")) as $p | { group: $p[0], version: $p[1] }) ]'
  path: ${ "/apis/" + .group + "/" + .version + "/namespaces/{{ $ns }}/" + .resource + "/portal" }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: portalError
  filter: >
    { fetchTrigger: ((.portal.spec.marketplace.registries.kyverno.enabled) == true) }
{{- end -}}

{{/* The view of one probe: def registryProbeView, over { probe, portal, probeName|name }. state is untested (no probe named), waiting, succeeded, failed or unavailable. */}}
{{- define "portal.registryProbeDefs" -}}
def registryProbeView:
  ((.probe | if type == "array" then .[0] else . end | objects) // null) as $o
  | (($o != null) and ($o.kind == "RegistryProbe")) as $found
  | ([ (.portal | if type == "array" then .[0] else . end) | objects ] | first // {}) as $p
  | ($p.fetchTrigger // false) as $trigger
  | (if $found then ($o.status // {}) else {} end) as $s
  | ($found and (($s.observedGeneration // -1) == ($o.metadata.generation // 0))) as $current
  | { found: $found,
      name: (if $found then $o.metadata.name else (.probeName // .name // "") end),
      registryName: (if $found then ($o.spec.registryName // $o.metadata.name) else "" end),
      url: (if $found then ($o.spec.url // "") else "" end),
      credentials: (if $found then ($o.spec.credentialsRef.name // "") else "" end),
      attempt: (if $found then ($o.spec.attempt // 1) else 1 end),
      state: (if ((.probeName // .name // "") == "") then "untested"
                  elif ($found | not) or ($trigger | not) then "unavailable"
              elif ($current | not) then "waiting"
              elif $s.phase == "Succeeded" then "succeeded"
              else "failed" end),
      message: ($s.message // ""),
      changeAddress: ($found and ($current) and ($s.phase == "Failed")),
      # The registry's or curl's OWN answer (401, HTTP 302 to ..., a connection error) is shown under the title; the script's own sentences
      # (not an index, bad address, credentials) only repeat it, so the title is enough.
      detail: (($s.phase == "Failed") and ((($s.reason // "HTTPError") | IN("Unauthorized", "Forbidden", "NotFound", "Unreachable", "Redirected", "HTTPError")))),
      # What was typed, for the Add page to show again after a failed test.
      typed: (if $found then ({ registryName: ($o.spec.registryName // ""), registryUrl: ($o.spec.url // ""), registryCredentials: ($o.spec.credentialsRef.name // "") } | with_entries(select(.value != ""))) else {} end),
      reason: (if $s.phase == "Failed" then (($s.reason // "HTTPError") | if (type == "string") and test("^[A-Za-z]{1,40}$") then . else "HTTPError" end) else "" end),
      savedKey: (if ($found | not) or ($trigger | not) then "app.settings.registries.saved-scheduled" else "app.settings.registries.saved" end),
      chartsFound: ($s.chartsFound // 0),
      chartsSkipped: ($s.chartsSkipped // 0),
      indexGenerated: ($s.indexGenerated // ""),
      fetchMilliseconds: ($s.fetchMilliseconds | if type == "number" and . > 0 then (. | floor) else null end),
      listedCount: ($s.listedCount // 0),
      notListedCount: ($s.notListedCount // 0),
      clashes: ($s.clashes // []),
      listed: ($s.listed // []) }
  | . + { fetchedKey: (if .state == "succeeded" and .fetchMilliseconds != null then "app.settings.registries.test-fetched" else "" end) }
  | . + { listedKey: (if .state != "succeeded" or (.listed | length) == 0 then "" elif (.listedCount - (.listed | length)) > 0 then "app.settings.registries.test-listed-names-more" else "app.settings.registries.test-listed-names" end) }
  | . + { messageKey: (if .state == "failed"
                       then ({ Unauthorized: "app.settings.registries.fail-refused", Forbidden: "app.settings.registries.fail-refused",
                               NotFound: "app.settings.registries.fail-no-index", NotAnIndex: "app.settings.registries.fail-no-index",
                               Unreachable: "app.settings.registries.fail-unreachable", CredentialsMissing: "app.settings.registries.fail-credentials-missing",
                               CredentialsNotForThisAddress: "app.settings.registries.fail-credentials-address",
                               Redirected: "app.settings.registries.fail-redirect", InvalidAddress: "app.settings.registries.fail-address" }[.reason] // "app.settings.registries.fail-generic")
                       else ({ succeeded: "app.settings.registries.test-ok", unavailable: "app.settings.registries.test-unavailable", waiting: "app.settings.registries.test-running", untested: "app.settings.registries.test-untested-hint" }[.state] // "") end) };
{{- end -}}
