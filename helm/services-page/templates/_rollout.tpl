{{/*
  THE ONE PLACE A STAGE IS CHANGED (S10 step 4).

  Every write of the rollout, from every control on the step-4 page, is a merge PATCH of the ConfigMap
  `service-rollout` in `serviceNamespace`, setting flat keys `<svc>.stage` (platform | selected | all) and, for
  Stage 2, `<svc>.tenants` (a comma list of krateo.io/tenant-user values). The portal writes those two; Kyverno
  writes `<svc>.last-test` and `<svc>.tested-rv` (acmp, A2).

  ROLLOUT IS RAISE-ONLY today: platform -> selected -> all. Lowering a stage, or taking a tenant off the Stage 2
  list, is a WITHDRAW, and acmp denies it because withdrawing a service can prune the child's CompositionDefinition,
  CRD and instances. So nothing here writes a lower stage: the Stage 2 form can only ADD tenants (the tenants already
  on the list are re-sent with the new ones), and the page says "Withdrawing a service is not supported yet".

  WHERE A WITHDRAW GOES, when acmp has designed a safe one: next to `services.rolloutRef`, one more control that
  writes through the same ref, and its three states (refused with N instances, pending, done) are answers of
  `service-rollout-state`, which already carries the stage and the lists they would read. The raise controls
  (services-rollout-stage2, services-rollout-enable-all) keep their own confirm words; a withdraw adds its own.
*/}}
{{/* The ref every stage change writes through: a PATCH of service-rollout (as the caller, the admin). */}}
{{- define "services.rolloutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.service // "") != "") ] }'
  template:
    id: rollout-cm
    apiVersion: v1
    resource: configmaps
    namespace: {{ .Values.serviceNamespace }}
    name: service-rollout
    verb: PATCH
{{- end -}}

{{/*
  THE TENANTS A SERVICE CAN BE OFFERED TO: one definition, used by the Stage 2 pick-list and by the tenant count of the
  Stage 3 confirm, so the two never disagree.

  PRODUCT RULE (not a demo filter): a service reaches a tenant through the tenant's CHILD PLATFORM, so a tenant namespace
  that holds no SelfserviceKrateo cannot receive one, and is not offered. Older installs also have tenant-labelled
  namespaces made for service identities; they hold no SelfserviceKrateo, so the same rule leaves them out.
    - a tenant namespace is one labelled krateo.io/tenant=true;
    - the NAME a tenant is stored under in `<svc>.tenants` is its krateo.io/tenant-user label, the owner's username, because
      that is what acmp's guard checks a tenant by (a namespace named like a username it does not carry is not a tenant). A
      tenant namespace without that label is not offered;
    - the served version of SelfserviceKrateo is RESOLVED, never pinned: GET /apis/<group>, then /apis/<group>/<version>, then
      the cluster-wide LIST at the version that serves the resource.
  The reads are made as the caller (an admin: the page is admin-only by RBAC, see rbac.rollout-readers.yaml); every path is under
  /apis/ or the namespaces list the page is allowed (lint-caller-cluster-reads), and none reads a Secret.
*/}}
{{- define "services.tenantStages" -}}
- name: tenantNamespaces
  path: /api/v1/namespaces?labelSelector=krateo.io%2Ftenant%3Dtrue
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: tenantNamespacesError
  filter: >
    [ .tenantNamespaces.items[]?
      | { namespace: .metadata.name, user: ((.metadata.labels["krateo.io/tenant-user"] // "") | if type == "string" then . else "" end) } ]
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
{{- define "services.tenantDefs" -}}
def eligibleTenants: ([ (.selfservices // empty) | [ . ] | flatten | .[] | strings ] | unique) as $with
  | [ (.tenantNamespaces // [])[] | select(.user != "" and (.namespace as $n | $with | index($n)) != null) ] | sort_by(.namespace);
{{- end -}}

{{/*
  THE GUARD'S REFUSAL, as the action's error. acmp's raise-only guard (A2) refuses a lowering, a removed tenant, a raise without
  a passing test of the current record, an unknown tenant, an empty Stage 2 and a write of the platform's own keys; every one of
  its messages starts with the stable prefix `service-rollout:`. The apiserver's admission error wraps that with the policy's
  name, so the error shows the text from the prefix on; any other failure is shown as it came. The input is the action's jq
  input: the response is `.response`. No single quote, so it can sit in a single-quoted YAML string.
*/}}
{{- define "services.guardRefusal" -}}
(.response.message // "") as $m | ($m | split("service-rollout:")) as $p | if ($p | length) > 1 then "service-rollout:" + ($p[1:] | join("service-rollout:")) else $m end
{{- end -}}
