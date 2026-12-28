{{/*
  THE ONE PLACE A STAGE IS CHANGED (step 5, Expose to tenants).

  Every write of the rollout, from every control on step 5, is a merge PATCH of the ConfigMap `blueprint-rollout` in krateo-system (the rollout guard
  chart creates and guards it), setting flat keys `<name>.stage` (platform | selected | all) and, for Stage 2, `<name>.tenants` (a comma list of
  krateo.io/tenant-user values). The portal writes those two; Kyverno writes `<name>.last-test` and `<name>.tested-digest` (the platform).

  ROLLOUT IS RAISE-ONLY today: platform -> selected -> all. Lowering a stage, or taking a tenant off the Stage 2 list, is a WITHDRAW, and the rollout
  guard refuses it, because withdrawing a blueprint can prune the child's CompositionDefinition, CRD and instances. So nothing here writes a lower stage:
  the Stage 2 form can only ADD tenants (the tenants already on the list are re-sent with the new ones), and the page says "Withdrawing a blueprint is
  not supported yet".

  WHERE A WITHDRAW GOES, when the platform has designed a safe one: next to `blueprint.rolloutRef`, one more control that writes through the same ref; its three
  states (refused with N instances / pending / done) would be answers of `blueprint-expose-state`, which already carries the stage and the lists.
*/}}
{{/* The ref every stage change writes through: a PATCH of blueprint-rollout (as the caller, an admin). */}}
{{- define "blueprint.rolloutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.name // "") != "") ] }'
  template:
    id: rollout-cm
    apiVersion: v1
    resource: configmaps
    namespace: krateo-system
    name: blueprint-rollout
    verb: PATCH
{{- end -}}

{{/*
  THE TENANTS A BLUEPRINT CAN BE OFFERED TO: one definition, used by the Stage 2 pick-list and by the tenant count of the
  Stage 3 confirm, so the two never disagree.

  PRODUCT RULE (not a demo filter): a blueprint reaches a tenant through the tenant's CHILD PLATFORM, so a tenant namespace
  that holds no SelfserviceKrateo cannot receive one, and is not offered. Older installs also have tenant-labelled
  namespaces made for service identities; they hold no SelfserviceKrateo, so the same rule leaves them out.
    - a tenant namespace is one labelled krateo.io/tenant=true (or the label `tenancy.label` names: `key` or `key=value`; the guard still
      needs the krateo.io/tenant-user label below, so a customer's own label alone offers nobody);
    - the NAME a tenant is stored under in `<name>.tenants` is its krateo.io/tenant-user label, the owner's username, because
      that is what the rollout guard checks a tenant by (a namespace named like a username it does not carry is not a tenant). A
      tenant namespace without that label is not offered;
    - the served version of SelfserviceKrateo is RESOLVED, never pinned: GET /apis/<group>, then /apis/<group>/<version>, then
      the cluster-wide LIST at the version that serves the resource.
  The reads are made as the caller (an admin: the page is admin-only by RBAC, see rbac.page-readers.yaml); every path is under
  /apis/ or the namespaces list the page is allowed (lint-caller-cluster-reads), and none reads a Secret.
*/}}
{{- define "blueprint.tenantStages" -}}
- name: tenantNamespaces
  path: /api/v1/namespaces?labelSelector={{ include "tenancy.labelSelector" (dict "ctx" . "default" "krateo.io/tenant=true") }}
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: tenantNamespacesError
  filter: >
    {{ include "tenancy.ownerNamesDef" . }}
    (ownerNames(.tenantNamespaces.items // []) | map({ (.ns): .name }) | add // {}) as $named
    | [ .tenantNamespaces.items[]?
      | { namespace: .metadata.name, user: ((.metadata.labels["krateo.io/tenant-user"] // "") | if type == "string" then . else "" end), name: ($named[.metadata.name] // ""),
          also: ([ .metadata.name, ((.metadata.annotations // {})["krateo.io/tenant-user"] // "") ] | map(select(type == "string" and . != ""))) } ]
- name: groups
  dependsOn:
    name: ""
    iterator: '[ { group: "composition.krateo.io" } ]'
  path: ${ "/apis/" + .group }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: groupsError
- name: versions
  dependsOn:
    name: groups
    iterator: >-
      [ (.groups // empty) | [ . ] | flatten | .[] | objects | select(.kind == "APIGroup")
        | .name as $g | (.versions // [])[] | { group: $g, version: .version } ]
      | unique_by([.group, .version])
  path: ${ "/apis/" + .group + "/" + .version }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: versionsError
- name: selfservices
  dependsOn:
    name: versions
    iterator: >-
      ([ (.groups // empty) | [ . ] | flatten | .[] | objects | select(.kind == "APIGroup") | { key: .name, value: (.preferredVersion.version // "") } ] | from_entries) as $pref
      | [ (.versions // empty) | [ . ] | flatten | .[] | objects | select(.kind == "APIResourceList")
          | (.groupVersion | split("/")) as $gv
          | select($gv[0] == "composition.krateo.io" and ([ (.resources // [])[] | .name ] | index("selfservicekrateoes")) != null)
          | { group: $gv[0], version: ($gv[1] // "") } ]
      | . as $l | [ (([ $l[] | select(.version == ($pref["composition.krateo.io"] // "")) ] + $l) | last // empty) ]
  path: ${ "/apis/" + .group + "/" + .version + "/selfservicekrateoes" }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: selfservicesError
  filter: '[ .selfservices.items[]? | .metadata.namespace ] | unique'
{{- end -}}
{{/* The eligible tenants from the stages above: [{namespace, user}], sorted by namespace. Defs only, no single quote. */}}
{{- define "blueprint.tenantDefs" -}}
def eligibleTenants: ([ (.selfservices // empty) | [ . ] | flatten | .[] | strings ] | unique) as $with
  | [ (.tenantNamespaces // [])[] | select(.user != "" and (.namespace as $n | $with | index($n)) != null) ] | sort_by(.namespace);
{{- end -}}

{{/*
  THE GUARD'S REFUSAL, as the action's error. the raise-only guard refuses (verbatim, each starting `blueprint-rollout:`):
    <name>: unknown stage <new>; use platform, selected or all.
    <name>: lowering the stage from <old> to <new> is not allowed. Withdrawing a blueprint is not supported yet.
    <name>: removing the stage is not allowed. Withdrawing a blueprint is not supported yet.
    <name>: the stage can be raised only after a second admin approved a version that passed the sandbox test (last-test Passed and tested-digest equal to the approved digest).
    <name>: stage selected needs at least one tenant.
    <name>: these tenants do not exist: <names>.
    <name>: removing tenants from a rollout is not allowed: <names>. Withdrawing a blueprint is not supported yet.
    <name>: last-test and tested-digest are written by the platform only.
    only rollout approvers can change a blueprint's stage or tenants.
  The apiserver's admission error wraps that with the policy's name (`krateo-blueprint-rollout:`, which contains the prefix, so the match must not start inside a longer name: it needs a character that cannot be part of one before it), so the error shows the text from the prefix on; any other failure is shown as it
  came. The input is the action's jq input: the response is `.response`. No single quote, so it can sit in a single-quoted YAML string.
*/}}
{{- define "blueprint.guardRefusal" -}}
(.response.message // "") as $m | ([ $m | match("(^|[^-A-Za-z0-9_])blueprint-rollout:"; "g") ] | first) as $at | if $at == null then $m else $m[($at.offset + ($at.captures[0].length)):] end
{{- end -}}
