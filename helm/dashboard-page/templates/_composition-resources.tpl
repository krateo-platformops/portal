{{/* COPIED FROM helm/portal/templates/_composition-resources.tpl so this chart can include portal.compositionResourcesSteps and portal.compositionResourcesFilter (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  COMPOSITION RESOURCES, shared: the three steps that read ONE composition's managed resources (found, apiresources, resources), and the final filter that classifies them
  (core-provider's classifyChildEval, ported) and tallies them. The compositions page's composition-resources RESTAction renders both with the request's own name and
  namespace; another RESTAction that needs the same classification of ONE focus composition (the dashboard's first-composition card) renders them with its own.

  portal.compositionResourcesSteps  args: dict { ctx: the root context (.), after: the stage the `found` step depends on (the stage that leaves the composition kinds
    in `.crds` and `.namedkind`), nameRoot / nsRoot: jq on the FULL dict (an iterator's root) for the composition's name and namespace (the compositions page: `.name`,
    `.namespace`), nameExtra / nsExtra: jq in `found`'s own filter (the compositions page: `.extras.name`, `.extras.namespace`) }.
    Renders the steps at column 0; call it with `| nindent 4`.
  portal.compositionResourcesFilter  args: dict { ctx, nameRoot, nsRoot }: the final filter's program, `defs | ... | {resources, total, healthyCount, rollout{resources{ready,total},
    lagging}, ...}`. Call it with `| nindent 4` under `filter: |`, or embed it as a sub-expression.
  FIELD CONTRACT (what a caller must provide):
    ctx        the root template context (`.`), passed as `"ctx" .`; used only to reach the other shared defines.
    kinds      the `found` step reads `.crds` and `.namedkind` from the RESTAction's dict: arrays of {plural, version} (composition kinds), left there by the stage named in `after`
               (the compositions page: its `crds` stage and `compositions.namedKindStage`). `.namedkind` may be absent.
    focus      nameRoot / nsRoot name the one composition. An EMPTY name or namespace makes `found` yield no element, so `apiresources` and `resources` (which iterate it) read nothing:
               no call is made and the filter returns an empty result, never a guess.
    focusRoot  OPTIONAL. Set it when the focus composition is a STAGE RESULT (the dashboard's newest composition), which `found`'s own filter cannot read (it sees only its step's response and the
               request extras). It is jq on the full dict yielding {plural, version, name, namespace} (or anything else for "no focus"); `found` then GETs that one object by name, as the caller
               (nameExtra / nsExtra are unused, nameRoot / nsRoot should name the same composition). Without it, `found` lists the kind under a userAccessFilter and picks by nameExtra / nsExtra.
    Focus mode reads NO request extras: the kind-naming `?apiVersion` / `?kind` of the page's route are replaced by "", so the focus is the one composition `focusRoot` names (the filter define
               takes the same `focusRoot` argument, so both leave them out).
    helpers    the defines listed below, including compositions.pickComposition (_composition-pick.tpl) and compositions.graphDefs (_graph.tpl), whose source is also helm/portal/templates.

  Both need the shared defines portal.fetchableDefs, portal.readyReasonDefs, portal.compositionStateDefs, portal.reasonActionsDefs, portal.installRecoveryDefs,
  portal.readyFailureDefs, portal.compositionRolloutDefs, portal.targetPath, and compositions.pickComposition (_composition-pick.tpl) and compositions.graphDefs (_graph.tpl).
*/}}
{{- define "portal.compositionResourcesSteps" -}}
{{- $av := "(.apiVersion // \"\")" -}}{{- $kd := "hintKind" -}}{{- if .focusRoot }}{{- $av = "\"\"" -}}{{- $kd = "\"\"" -}}{{- end -}}
{{- range $stage := (ternary (list "found" "foundShared") (list "found") (not .focusRoot)) }}
{{- with $ }}
- name: {{ $stage }}
  dependsOn:
    {{/* foundShared waits for found, so the steps that wait for foundShared (foundLast) find both: the order is stated, not left to the queue. */}}
    name: {{ if eq $stage "foundShared" }}found{{ else }}{{ .after }}{{ end }}
{{- if .focusRoot }}
    {{/* BY NAME: the focus is a stage result, which a step's own filter cannot see, so it comes in through the iterator (the only place that reads the dict). */}}
    iterator: '({{ .focusRoot }}) as $f | if ($f | type) != "object" or ($f.plural // "") == "" or ($f.version // "") == "" or ($f.name // "") == "" or ($f.namespace // "") == "" then [] else [ $f ] end'
{{- else }}
    iterator: 'if ({{ .nsRoot }} // "") == "" or ({{ .nameRoot }} // "") == "" then [] else [ ((.crds | arrays | .[] | objects), (.namedkind | arrays | .[] | objects)) ] | unique_by([.version, .plural]) end'
{{- end }}
  {{/* One CLUSTER-SCOPE list per composition kind under a userAccessFilter, as composition-detail */}}
  {{/* reads them (see its `found` for why not a per-namespace list: snowplow's cluster-list collapse */}}
  {{/* read only the first kind for an admin, so nothing resolved on portal 1.8.56). snowplow lists */}}
  {{/* as its SA and keeps the items in namespaces where the CALLER may list that kind, so a */}}
  {{/* namespace-scoped tenant still resolves its own compositions (#72/#74). */}}
  {{/* GATED ON ?extras namespace + name (the input gate, scripts/lint-ra-paths.py): without them */}}
  {{/* the step makes no call. */}}
{{- if .focusRoot }}
  {{/* One GET of the focus composition at its own path, as the caller: like the children's GETs below, the apiserver enforces the caller's RBAC (a list under userAccessFilter is only needed when snowplow lists as its own SA to collapse the cluster-wide list). */}}
  path: ${ "/apis/composition.krateo.io/" + (.version) + "/namespaces/" + (.namespace) + "/" + (.plural) + "/" + (.name) }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: foundErr
{{- else }}
  path: ${ "/apis/composition.krateo.io/" + (.version) + "/" + (.plural) }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: {{ if eq $stage "found" }}foundErr{{ else }}foundSharedErr{{ end }}
  userAccessFilter:
    verb: {{ if eq $stage "found" }}list{{ else }}get{{ end }}
    group: composition.krateo.io
    resourcesFrom: "[ ((.crds // []) + (.namedkind // []))[] | .plural ]"
    namespaceFrom: .metadata.namespace
{{- if ne $stage "found" }}
    nameFrom: .metadata.name
{{- end }}
{{- end }}
  {{/* Emit THIS composition's managed entries (the list holds every composition of */}}
  {{/* the kind the caller may list), each tagged with parent _cn/_cns + reconstructed */}}
  {{/* _getpath; the resources iterator still selects the target by _cn/_cns. */}}
  filter: >
    (["clusterroles","clusterrolebindings","namespaces","customresourcedefinitions","clusterissuers","persistentvolumes","storageclasses","nodes","priorityclasses","validatingwebhookconfigurations","mutatingwebhookconfigurations","apiservices","certificatesigningrequests","podsecuritypolicies","ingressclasses","runtimeclasses","csidrivers","csinodes","volumeattachments"]) as $clusterKinds
{{- if .focusRoot }}
    | ((.found | select(type == "object" and (.kind // "") != "Status" and (.metadata.name // "") != "")) as $one | {found: {items: (if $one == null then [] else [$one] end)}}) as $__
    | [ $__.found.items[]?
{{- else }}
    | ({{ .nameExtra }} // "") as $n | ({{ .nsExtra }} // "") as $ns
    | [ .{{ $stage }}.items[]?
        | select(.metadata.name == $n and .metadata.namespace == $ns)
{{- end }}
        | . as $comp
        | ($comp.metadata.name) as $cn
        | ($comp.metadata.namespace) as $cns
        | ( { _meta: true, _cn: $cn, _cns: $cns, _capi: ($comp.apiVersion // ""), _ckind: ($comp.kind // ""),
              _st: ({ conditions: ($comp.status.conditions // []), workloadHealthy: $comp.status.workloadHealthy, url: $comp.status.url, urlLabel: $comp.status.urlLabel,
                      unrefreshedFields: $comp.status.unrefreshedFields, installRecovery: $comp.status.installRecovery, installFailures: $comp.status.installFailures,
                      healthyChildrenCount: $comp.status.healthyChildrenCount, managedChildrenCount: $comp.status.managedChildrenCount,
                      times: { accepted: ($comp.metadata.creationTimestamp // ""), installing: ($comp.status.firstInstallStartedTime // ""), installed: ($comp.status.firstInstalledTime // ""), ready: ($comp.status.firstReadyTime // "") } }
                    + (if (($comp.status // {}) | has("managed")) then { managed: [] } else {} end)) },
            ( ($comp.status.managed // [])[]
        | . as $m
        | ($m.path | split("/")) as $p
        | ($p[-2]) as $res | ($p[-1]) as $nm | ($p[0:-2] | join("/")) as $pre
        | ($clusterKinds | index($res)) as $cluster
        # core-provider's .status.managed[].path now ALREADY carries /namespaces/<ns>/ for
        # namespaced kinds (verified live: /api/v1/namespaces/<ns>/serviceaccounts/<n>), so
        # inject it ONLY when absent — else the URL doubles the namespace segment → 404, and
        # the fetch-miss silently defaults the resource to healthy (issue #152). Idempotent
        # for both path shapes (old omitted-ns and new included-ns).
        # A path without /namespaces/ is the entry's own answer when the entry says its
        # namespace: core-provider reads namespaced-ness from discovery and records namespace ""
        # for a cluster-scoped child (managedPath, composition-dynamic-controller support.go).
        # The static $clusterKinds list is only for an entry with no namespace field at all: a
        # cluster-scoped kind missing from it (trust-manager's Bundle) had the composition's
        # namespace spliced in, 404'd, and read "Pending" forever (visual audit CMP-7).
        | (if ($m.path | contains("/namespaces/")) then $m.path
           elif ($m | has("namespace")) then
             (if (($m.namespace // "") | tostring) == "" then $m.path
              else ($pre + "/namespaces/" + ($m.namespace | tostring) + "/" + $res + "/" + $nm) end)
           elif $cluster != null then $m.path
           else ($pre + "/namespaces/" + $cns + "/" + $res + "/" + $nm) end) as $getpath
        # THE CHILD'S OWN NAMESPACE, read from the path it is fetched at: .../namespaces/<ns>/<res>/<name>,
        # or "" for a cluster-scoped child. It is NOT the composition's namespace. A page chart's
        # composition lives in krateo-system and its widgets in the page's own namespace
        # (krateo-alerts), and portal's demo-system Roles sit beside krateo-system ones. Joining the
        # fetched objects on the composition's namespace matched none of those, so every one read
        # "Pending" although it was fetched (alerts-page on the demo cluster: 44 of 45).
        | ($getpath | split("/")) as $q
        | (if ($q | length) >= 4 and $q[-4] == "namespaces" then $q[-3] else "" end) as $rns
        # The parent's workload projection rides on every row (_wh/_whMsg): the final
        # aggregate folds it in, and this step filter is the only place that sees $comp.
        # The parent's own Ready and Synced ride along too (_conds): the final filter reads the
        # composition's state from them (portal.compositionStateDefs), so the verdict says
        # Paused or Unknown of a paused or unassessable composition, never "converging".
        | { _cn: $cn, _cns: $cns, _capi: ($comp.apiVersion // ""), _ckind: ($comp.kind // ""), _rns: $rns, _kind: $res, _name: $nm,
            _wh: $comp.status.workloadHealthy, _whMsg: ($comp.status.healthMessage // ""),
            # Whether the composition ITSELF is being deleted (core-provider#678's exception).
            _cdel: (($comp.metadata.deletionTimestamp // null) != null),
            _conds: [ ($comp.status.conditions // [])[] | select(.type == "Ready" or .type == "Synced") ],
            # Real group/version for the resource-view route ($p[1] = "api" for the core group
            # → group "core", version $p[2]; "apis" → group $p[2], version $p[3]) + cluster-scope.
            _grp: (if ($p[1] // "") == "apis" then ($p[2] // "") else "core" end),
            _ver: (if ($p[1] // "") == "apis" then ($p[3] // "v1") else ($p[2] // "v1") end),
            _getpath: $getpath,
            # The group/version's discovery path (the apiresources stage), "" for the core group.
            _gvpath: (if ($p[1] // "") == "apis" then ("/apis/" + ($p[2] // "") + "/" + ($p[3] // "")) else "" end) }) ) ]
{{- end }}
{{- end }}
{{/* THE KIND EACH CHILD IS SERVED AS, from the apiserver's discovery of its group/version
     (/apis/<group>/<version>: .resources[] with .name, the plural, and .kind). status.managed
     names a child by its plural only, and a child that was not fetched (missing, refused) has no
     object to read a kind from: the row used to make one up from the plural ("restdefinitions"
     became "Restdefinition", the served kind being RestDefinition; visual audit REL-2). One call
     per group/version this composition's children use, as composition-events resolves its
     plurals; k8s binds system:discovery to system:authenticated, so it answers for any caller.
     Core-group kinds keep the static map in the final filter. Only enriches: continueOnError,
     and a group it cannot read prints the plural as recorded, never a guess. */}}
- name: apiresources
  dependsOn:
    name: {{ include "portal.foundLast" . }}
    {{/* fetchableTarget over a discovery path (no resource segment) yields its group and
         version, so the path is portal.targetPath over it like every data-driven path here. */}}
    iterator: |
      {{- include "portal.fetchableDefs" .ctx | nindent 6 }}
      {{- include "compositions.pickComposition" .ctx | nindent 6 }}
      {{ .nameRoot }} as $n | {{ .nsRoot }} as $ns | [ mineOf({{ include "portal.foundRows" . }}; $n; $ns; {{ $av }}; {{ $kd }})[] | select((._gvpath // "") != "") ] | unique_by(._gvpath) | [ .[] | (._gvpath | fetchableTarget) ]
  path: ${ {{ include "portal.targetPath" .ctx }} }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: discoveryErr
  filter: '[ .apiresources as $r | $r.resources[]? | select(((.name // "") | test("/")) | not) | {group: (($r.groupVersion // "") | split("/")[0]), kind: (.kind // ""), plural: (.name // "")} | select(.group != "" and .kind != "" and .plural != "") ]'
- name: resources
  dependsOn:
    name: {{ include "portal.foundLast" . }}
    {{/* full-dict context: bind extras then select this composition's entries — only those */}}
    {{/* fetchablePath accepts (_fetchable.tpl): a managed Secret is listed from status.managed */}}
    {{/* but never GET, since snowplow would serve that from a cluster-wide Secrets informer. */}}
    iterator: |
      {{- include "portal.fetchableDefs" .ctx | nindent 6 }}
      {{- include "compositions.pickComposition" .ctx | nindent 6 }}
      {{ .nameRoot }} as $n | {{ .nsRoot }} as $ns | [ mineOf({{ include "portal.foundRows" . }}; $n; $ns; {{ $av }}; {{ $kd }})[] | (._getpath | fetchableTarget) ]
  path: ${ {{ include "portal.targetPath" .ctx }} }
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: resErr
  {{/* Shape each fetched live object to {rkind,rname,rns,conditions} (1-elem */}}
  {{/* array; 404s/Status drop to []). (.resources // .) tolerates either */}}
  {{/* dict-keyed or root-bound response shapes across dispatch paths. */}}
  {{/* gen/ogen and counts are what core-provider's classifyChildEval reads besides conditions and */}}
  {{/* phase: the generations for staleCondition, the replica counts for workloadReady, the Job */}}
  {{/* counts for jobReady. Each `?` keeps a kind whose spec/status is not an object from erroring. */}}
  {{/* The graph (compositions.graphDefs, _graph.tpl): each object also says what it names (refs: the generic walker's candidates, bounded), whether it is the
       declared topology ConfigMap (istopo, and topo: its topology.json text) and which topology node it belongs to (tnode). */}}
  filter: >
    {{- include "compositions.graphDefs" .ctx | nindent 4 }}
    [ (.resources // .)
      | select(type == "object" and (.kind // "") != "Status" and (.metadata.name // "") != "")
      | { rkind: (.kind // ""), rapi: (.apiVersion // ""), rname: .metadata.name, rns: (.metadata.namespace // ""), conditions: (.status.conditions // []), phase: ((.status.phase // "") | tostring),
          wbname: (((.status? // {}) | .writtenBy? // {}) | if type == "object" then ((.name // "") | tostring) else "" end),
          refs: refCandidates, sels: labelSelectors, tlabels: templateLabels,
          istopo: (((.metadata.labels? // {})["krateo.io/topology"] // "") == "true"),
          topo: (if (((.metadata.labels? // {})["krateo.io/topology"] // "") == "true") then (((.data? // {})["topology.json"] // "") | tostring) else null end),
          tnode: ((.metadata.annotations? // {})["krateo.io/topology-node"] // null),
          gen: (.metadata.generation? // 0), ogen: (.status.observedGeneration? // null),
          deletionTimestamp: (.metadata.deletionTimestamp? // null),
          counts: { replicas: (.spec.replicas? // null), readyReplicas: (.status.readyReplicas? // null),
                    unavailableReplicas: (.status.unavailableReplicas? // null),
                    desiredNumberScheduled: (.status.desiredNumberScheduled? // null),
                    numberReady: (.status.numberReady? // null), numberUnavailable: (.status.numberUnavailable? // null),
                    succeeded: (.status.succeeded? // null), failed: (.status.failed? // null),
                    backoffLimit: (.spec.backoffLimit? // null) } } ]
{{- end -}}

{{- define "portal.compositionResourcesFilter" -}}
{{- $av := "(.apiVersion // \"\")" -}}{{- $kd := "hintKind" -}}{{- if .focusRoot }}{{- $av = "\"\"" -}}{{- $kd = "\"\"" -}}{{- end -}}
{{ include "portal.fetchableDefs" .ctx }}
{{- include "portal.readyReasonDefs" .ctx | nindent 0 }}
{{/* core-provider's staleCondition (childhealth.go:964-976), over a fetched object: a condition
     written for an older generation says nothing about the current spec. Its own
     observedGeneration first, else status.observedGeneration, else (neither published, or a kind
     with no generation) never stale. */}}
def staleCondition($cond): (.gen // 0) as $gen
  | if $gen == 0 then false
    elif ($cond.observedGeneration | type) == "number" then $cond.observedGeneration != $gen
    elif (.ogen | type) == "number" then .ogen != $gen
    else false end;
{{- include "portal.compositionStateDefs" .ctx | nindent 0 }}
{{- include "portal.reasonActionsDefs" .ctx | nindent 0 }}
{{- include "portal.installRecoveryDefs" .ctx | nindent 0 }}
{{- include "portal.readyFailureDefs" .ctx | nindent 0 }}
{{- include "portal.compositionRolloutDefs" .ctx | nindent 0 }}
{{- include "compositions.pickComposition" .ctx | nindent 0 }}
{{- include "compositions.graphDefs" .ctx | nindent 0 }}
{{/* The group of an apiVersion: "v1" is the core group. */}}
def groupOf($av): if ($av // "") == "" then "" elif ($av | contains("/")) then ($av | split("/")[0]) else "core" end;
({{ .nameRoot }}) as $n | ({{ .nsRoot }}) as $ns
| ({"serviceaccounts":"ServiceAccount","configmaps":"ConfigMap","secrets":"Secret","services":"Service","endpoints":"Endpoints","persistentvolumeclaims":"PersistentVolumeClaim","deployments":"Deployment","replicasets":"ReplicaSet","statefulsets":"StatefulSet","daemonsets":"DaemonSet","pods":"Pod","jobs":"Job","cronjobs":"CronJob","clusterroles":"ClusterRole","clusterrolebindings":"ClusterRoleBinding","roles":"Role","rolebindings":"RoleBinding","ingresses":"Ingress","networkpolicies":"NetworkPolicy","namespaces":"Namespace"}) as $kindMap
| ( mineOf({{ include "portal.foundRows" . }}; $n; $ns; {{ $av }}; {{ $kd }}) ) as $managed
# The kind each group's plural is served as (the apiresources stage): "group|plural" -> Kind.
| ( [ (.apiresources // empty) | .. | objects | select(has("group") and has("kind") and has("plural")) | { key: (.group + "|" + .plural), value: .kind } ] | from_entries ) as $served
# A child that is NOT THERE: the apiserver's own NotFound for it, among the resources stage's
# errors (resErr, a list: snowplow records a definite NotFound as a Status with code 404 and the
# apiserver's message, any other failure as its text). The message names the object exactly,
# `<plural>[.<group>] "<name>" not found`, so a row is NotFound only on that answer; a fetch
# that failed any other way (not served, a timeout) stays Pending, as before. A 403 is read below ($forbiddenMsgs).
| ( [ (.resErr // []) | (if type == "array" then .[] else . end)
      | if type == "object" then (select((.code // 0) == 404) | (.message // "") | tostring) elif type == "string" then . else empty end ] ) as $notFoundMsgs
# A child the CALLER may not read: the apiserver's own 403 for it, among the resources stage's errors. Its
# message names the object, `<plural>[.<group>] "<name>" is forbidden: User ... cannot get resource ...`, so a row is
# forbidden on a Status whose code/reason say Forbidden (never on message text alone: a plain-string entry is a generic
# error, not "not readable"); the message only says WHICH child it was refused, exactly as NotFound is told above. It is not
# pending: the child is not converging, it is unknowable to this caller, and it stays out of the checked counts.
# INTERIM ATTRIBUTION. Snowplow's recorded Status carries no `details` (plumbing's response.Status has code, reason and
# message only), so the refused child is named by the object in the message, and a message that does not name it (a
# redacted one) leaves the child Pending: never a wrong "not readable". Once snowplow preserves the apiserver's
# `details: {name, group, kind}` on the Status it records, SWITCH to matching the entry on (group, plural, name) exactly
# as the join does, and drop the message match ($fbMsg / startswith below).
| ( [ (.resErr // []) | (if type == "array" then .[] else . end)
      | if type == "object" then (select((.code // 0) == 403 or (.reason // "") == "Forbidden") | (.message // "") | tostring) else empty end ] ) as $forbiddenMsgs
| ( [ .resources ] | flatten | map(select(type == "object" and (.rname // "") != "")) ) as $fetched
| ( $managed | map(
      . as $m
      {{/* A fetched object is this row's when its name, the CHILD's namespace AND its kind match.
           The join once took the COMPOSITION's namespace, then (still) name and namespace alone: a
           child in another namespace never matched, and two children with one name in one namespace and
           different kinds (a ServiceAccount, a RoleBinding and a CronJob named alike; a StatefulSet and
           its Service) took the first fetched object's kind AND state. The kind is the one the row is
           served as (discovery's, else the core map) and the fetched object carries its own kind and
           apiVersion, whose group must be the row's. An object that carries none (an informer-served one
           may not: dispatchViaInformer marshals the object without TypeMeta) cannot be told apart by kind:
           it is this row's only when it is the ONLY object of that name in that namespace, else the row
           reads Pending rather than another kind's state. */}}
      | ($served[$m._grp + "|" + $m._kind] // $kindMap[$m._kind] // "") as $ek
      | ( [ $fetched[] | select(.rname == $m._name and .rns == $m._rns) ] ) as $cands
      | ( ( [ $cands[] | select((.rkind // "") != "" and ($ek == "" or .rkind == $ek) and ((.rapi // "") == "" or groupOf(.rapi) == $m._grp)) ][0] )
          // ( if ($cands | length) == 1 and (($cands[0].rkind // "") == "") then $cands[0] else null end ) ) as $obj
      | ($obj != null) as $found
      | ($m._kind + (if $m._grp == "core" then "" else "." + $m._grp end) + " \"" + $m._name + "\" not found") as $nfMsg
      | (($found | not) and any($notFoundMsgs[]; . == $nfMsg or endswith(" " + $nfMsg))) as $missing
      | ($m._kind + (if $m._grp == "core" then "" else "." + $m._grp end) + " \"" + $m._name + "\" is forbidden") as $fbMsg
      | (($found | not) and any($forbiddenMsgs[]; startswith($fbMsg))) as $forbidden
      | (($obj.conditions) // []) as $c
      | (($obj.phase) // "") as $phase
      | (($obj.counts) // {}) as $n
      | ($m._grp) as $g | ($m._kind) as $k
      | ($m._getpath | fetchablePath) as $readable
      {{/* THE SOURCE OF TRUTH IS core-provider's classifyChildEval (core-provider
           go/composition-dynamic-controller/internal/composition/childhealth.go:832-879, at
           f2e0ab1), and this chain is a port of it, so the page's "N of M healthy" is the count the
           composition's own Ready verdict was made from. Change it there first, then here. (The page
           will read core-provider's counts directly later — and this port goes.)

           It is a GROUP rule, not a list of kinds, and it dispatches on group AND kind:
             *krateo.io                      → krateoEval (:1064-1410): the Ready condition only.
             apps Deployment/StatefulSet/
                  DaemonSet/ReplicaSet       → workloadReady (:1425-1456): replica counts.
             batch CronJob                   → cronJobReady (:1492): healthy by existence.
             batch Job                       → jobReady (:1498-1507): succeeded / failed > backoffLimit.
             core Pod                        → podReady (:999-1016): phase, then Ready when Running.
             core PersistentVolumeClaim      → pvcReady (:1041-1053): phase.
             apiextensions.k8s.io CRD        → crdReady (:1577-1592): NamesAccepted / Established.
             any other NATIVE group          → healthy by existence: isNativeGroup (:151-157) is
                                               "" (core), apps, batch, autoscaling, policy,
                                               extensions and every *.k8s.io. Its conditions are
                                               not read: a Namespace Terminating, an HPA, a PDB,
                                               a Lease, an APIService are healthy because they exist.
             anything else (a custom resource) → thirdPartyEval (:904-949): a current Ready
                                               condition, or a kagent ModelConfig's Accepted; any
                                               other shape is unevaluated = "noReadiness" here.
           Plurals stand in for kinds: an informer-served object carries no kind (see the join
           above), and a built-in group's plural names exactly one kind.

           A COUNT CLASS AND A DISPLAY STATE. Each verdict is {s, l, c}: `s` is the state the row
           shows, `l` its label, and `c` the class the counts are made of — core-provider's
           verdict — when it differs from `s`. They differ in one place: a Ready=True child with
           Synced=False SHOWS "drift" (Synced is a separate fact and still an exception) and is
           COUNTED healthy, as core-provider counts it (decided 2026-11-25).
           The page's other finer states stay inside core-provider's buckets and never cross the
           healthy or noReadiness boundary (the test asserts it): Ready=Unknown split into
           notObserved / readyNotSet / unknown, and DriftNotConverging / AuthorizationDenied
           "terminal" (core-provider: failed). An unfetched child is "pending" and a Secret
           "unread" (core-provider reads both; portal#557 replaces this computation with
           core-provider's own counts). */}}
      | ($g | endswith("krateo.io")) as $isKrateo
      | ($g == "core" or (["apps", "batch", "autoscaling", "policy", "extensions"] | any(. == $g)) or ($g | endswith(".k8s.io"))) as $native
      | ([ $c[]? | select(.type == "Ready") ][0]) as $rd
      | (($rd.status) // "") as $rs
      | (($rd.reason) // "") as $rr
      {{/* WHICH REASON TABLE READS THIS CHILD is named by who wrote its status, status.writtenBy.name, the routing key core-provider's reason JSON defines: composition-dynamic-controller's
           table is the composition table (docs/ready-reasons.json), whatever the child's API group. A child with no writtenBy (an older core-provider writes none) keeps the group rule, so a
           composition written before it keeps its reading; that fallback can go once every supported core-provider writes writtenBy. */}}
      | ((($obj.wbname) // "") as $wb | if $wb == "" then $g == "composition.krateo.io" else $wb == "composition-dynamic-controller" end) as $compTable
      | (any($c[]?; .type == "Synced" and .status == "False")) as $unsynced
      | (($c | length) == 0) as $noconds
      {{/* No readiness to read: labelled with the child's own status.phase when it has one
           ("Failed" on a MongoDBCommunity), verbatim, else NoReadyCondition. */}}
      | {s: "noReadiness", l: (if $noconds and $phase != "" then $phase else "NoReadyCondition" end), code: (($noconds and $phase != "") | not)} as $noReadiness
      | {s: "healthy", l: "Healthy"} as $healthy
      {{/* crdReady's order: NamesAccepted=False first (a name conflict is terminal, even while
           Established or terminating), then Established=True while not Terminating. Anything else
           converges: no conditions yet, Established False/Unknown, or Terminating=True. */}}
      | ([ $c[]? | select(.type == "Established") ][0]) as $established
      | ([ $c[]? | select(.type == "NamesAccepted") ][0]) as $namesAccepted
      | ([ $c[]? | select(.type == "Terminating") ][0]) as $terminating
      | ( if ($readable | not) then {s: "unread", l: "Not readable"}
          # A managed child we could NOT fetch is not healthy. The apiserver's own NotFound for it
          # (resErr) is "notFound": it is not there, a problem. Any other miss (refused, not served)
          # is "pending" (issue #152): neither a green tag nor counted toward convergence.
          elif $forbidden then {s: "unread", l: "Not readable"}
          elif $missing then {s: "notFound", l: "NotFound"}
          elif ($found | not) then {s: "pending", l: "Pending"}
          {{/* A CHILD BEING DELETED IS CONVERGING, for every class, labelled with Kubernetes' own
               word: metadata.deletionTimestamp is set and the object is on its way out, whatever
               its kind would otherwise say (a Terminating Namespace, a ConfigMap held by a
               finalizer, a Deployment). Not when the composition ITSELF is being deleted: its
               children are meant to be going, and the rows keep today's reading.
               THIS ARM IS AHEAD OF THE CONTROLLER. core-provider's classifyChildEval does not yet
               read deletionTimestamp — a Terminating Namespace is healthy by existence there —
               and core-provider#678 files that gap and this rule. Until it lands, the two writers
               disagree on a deleting child: this page counts it converging, the composition's
               Ready counts it by its class. */}}
          elif ($obj.deletionTimestamp != null) and (($m._cdel // false) | not) then {s: "converging", l: "Terminating"}
          elif $isKrateo then
            {{/* krateoEval: the FIRST Ready condition, by status and reason, in its order. A
                 reason this list does not name is CONVERGING when False (core-provider's
                 default), and its label is the reason verbatim, as `kubectl get -o yaml` reads. */}}
            ( if $rd == null then $noReadiness
              elif $rs == "True" and $rr == "AssumedUpToDate" then {s: "noReadiness", l: $rr, code: true}
              elif $rs == "True" then (if $unsynced then {s: "drift", l: "Drift", c: "healthy"} else $healthy end)
              elif $rs == "False" and $rr == "TerminalByDesign" then {s: "healthy", l: $rr}
              {{/* REQUIRES YOUR ACTION (oasgen-provider 1.8.1). A spec edit that is never sent to the
                   vendor leaves Synced successful, so this Ready=False is the only sign; it persists
                   until the user acts. It reads as the terminal state (red, a human must act), labelled with the reason
                   verbatim like every Kubernetes state (the words live in detail and action), with
                   the condition's message VERBATIM as the detail (never parsed) and a one-line action
                   ordered by who can act: the editing user can usually only revert, the other remedy
                   is the kind author's. LIMIT: the provider raises this only for some kinds (not on the
                   default compareScope), so the absence of this state says nothing; no row
                   anywhere reads "applied". */}}
              elif $rs == "False" and $rr == "SpecChangeNoUpdateVerb" then
                {s: "terminal", l: $rr, d: (($rd.message // "") | tostring),
                 a: "Revert the edit, or ask the kind's author to add an update verb to its RestDefinition."}
              elif $rs == "False" and $rr == "SpecChangeOutsideCompareScope" then
                {s: "terminal", l: $rr, d: (($rd.message // "") | tostring),
                 a: "Revert the edit, or ask the kind's author to widen compareScope."}
              elif $rr == "DriftNotConverging" or $rr == "AuthorizationDenied" then {s: "terminal", l: $rr}
              {{/* Failed: core-provider's own failed Ready=False reasons are generated into
                   readyFalseFailed (portal.readyReasonDefs, from its reason JSON), so a reason it adds
                   cannot read as converging here. The names below are not in that table: another
                   runtime's reasons, and the ones the chart reports from its own checks. */}}
              elif (["Unavailable", "CreateFailed", "UpdateFailed", "CreateUnreachable",
                     "NoCreateVerbDeclared", "NoIdentifierRecorded"] | any(. == $rr))
                or ($rs == "False" and (readyFalseFailed | any(. == $rr)))
                or ($rs == "False" and (["SchemaDefaultContradiction", "RemoteChartUnreachable",
                     "ValuesSchemaMissing", "DerivedNameTooLong", "CreateRefusedPersistently"] | any(. == $rr)))
                then {s: "failed", l: "NotReady"}
              {{/* NotObserved and ObserveFailed ARE THE SAME FACT FROM TWO RUNTIMES (provider-runtime
                   markNotObserved, pkg/reconciler/ready.go:60; unstructured-runtime ObserveFailed,
                   pkg/tools/unstructured/condition/condition.go:50), so both get the same state; the
                   label stays verbatim per reason, because an operator can grep that string.
                   With Synced=TRUE it is a contract breach — the provider finished Observe and never
                   set Ready — which the runtime records as a Warning event whose reason is verbatim
                   `ReadyNotSetAfterObserve` (reconciler.ReasonReadyNotSetAfterObserve, v1.8.1). That
                   is not a condition reason: it is synthesised from the pair, so the pill matches the
                   event an operator will find. */}}
              {{/* A child COMPOSITION's (written by composition-dynamic-controller) Ready=Unknown reads as core-provider's table classes it (portal.readyReasonDefs, generated
                   from docs/ready-reasons.json): healthy, converging or failed. The table is a composition's, and lists no group
                   column, so it is applied to the children composition-dynamic-controller wrote ($compTable); every other krateo kind keeps the runtimes' readings below
                   (NotObserved and ObserveFailed are theirs, unevaluated). */}}
              elif $compTable and $rs == "Unknown" and (readyUnknownFailed | any(. == $rr)) then {s: "failed", l: "NotReady"}
              elif $compTable and $rs == "Unknown" and (readyUnknownHealthy | any(. == $rr)) then {s: "healthy", l: $rr}
              elif $compTable and $rs == "Unknown" and (readyUnknownConverging | any(. == $rr)) then {s: "converging", l: $rr}
              elif $rr == "NotObserved" or $rr == "ObserveFailed" then
                (if $unsynced or $rs == "False" then {s: "notObserved", l: $rr, code: true} else {s: "readyNotSet", l: "ReadyNotSetAfterObserve", code: true} end)
              {{/* Every other Ready reason core-provider's verdict calls unevaluated (ZeroEvidence, GrantNotSettled, ...) is
                   generated into readyUnevaluated (portal.readyReasonDefs): nothing could be assessed, so the row
                   reads the reason verbatim and counts as no evidence. After the arm above, which keeps ObserveFailed's own
                   reading, and after the failed arms, which keep their precedence. */}}
              elif (readyUnevaluated | any(. == $rr)) then {s: "noReadiness", l: $rr, code: true}
              {{/* The label of a converging Ready=False is the reason verbatim, except where the
                   portal's one definition of a composition's converging reasons names another
                   (portal.readyReasonDefs: a timer-bounded helm operation reads Pending). */}}
              elif $rs == "False" then {s: "converging", l: (readyFalseConverging[$rr] // (if $rr != "" then $rr else "NotReady" end))}
              {{/* Ready=Unknown for any other reason: a third state, never progress (core-provider
                   counts it converging; both leave it out of the healthy count). */}}
              else {s: "unknown", l: "Unknown", code: true, t: "Ready=Unknown"} end )
          elif $g == "apps" and (["deployments", "statefulsets", "daemonsets", "replicasets"] | any(. == $k)) then
            {{/* workloadReady: a DaemonSet is told by status.desiredNumberScheduled; the others are
                 Deployment-shaped, spec.replicas defaulting to 1. Never failed: unready replicas,
                 a CrashLoopBackOff among them, self-progress. */}}
            ( if $n.desiredNumberScheduled != null
              then (($n.numberReady // 0) >= $n.desiredNumberScheduled and ($n.numberUnavailable // 0) == 0)
              else (($n.readyReplicas // 0) >= ($n.replicas // 1) and ($n.unavailableReplicas // 0) == 0) end
              | if . then $healthy else {s: "converging", l: "NotReady"} end )
          {{/* cronJobReady: a CronJob is a schedule, with nothing to complete; suspended included. */}}
          elif $g == "batch" and $k == "cronjobs" then $healthy
          elif $g == "batch" and $k == "jobs" then
            ( if ($n.succeeded // 0) > 0 then $healthy
              elif $n.backoffLimit != null and ($n.failed // 0) > $n.backoffLimit then {s: "failed", l: "BackoffLimitExceeded"}
              else {s: "converging", l: "Running"} end )
          elif $g == "core" and $k == "pods" then
            ( if $phase == "Succeeded" or $phase == "" then $healthy
              elif $phase == "Failed" then {s: "failed", l: "Failed"}
              elif $phase == "Running" then (if $rd == null or $rs == "True" then $healthy else {s: "converging", l: "NotReady"} end)
              else {s: "converging", l: $phase} end )
          {{/* pvcReady: Pending converges (WaitForFirstConsumer binds only once a Pod is
               scheduled); Lost is terminal; a phase not yet written is healthy, fail-safe. */}}
          elif $g == "core" and $k == "persistentvolumeclaims" then
            ( if $phase == "Bound" then {s: "healthy", l: "Bound"}
              elif $phase == "Lost" then {s: "failed", l: "Lost"}
              elif $phase == "" then $healthy
              else {s: "converging", l: $phase} end )
          elif $k == "customresourcedefinitions" then
            ( if $namesAccepted.status == "False" then {s: "failed", l: ($namesAccepted.reason // "NamesNotAccepted")}
              elif $established.status == "True" and $terminating.status != "True" then $healthy
              else {s: "converging", l: (if $terminating.status == "True" then "Terminating" else "Creating" end)} end )
          elif $native then $healthy
          elif $rd != null then
            {{/* thirdPartyEval: a Ready condition, current. Not-True is converging, never failed:
                 a third party's reasons are its own vocabulary, and nothing here can tell a
                 transient one from a permanent one. A True written for an older generation is
                 converging too ("Updating": the controller has not yet seen the current spec). */}}
            ( if ($obj | staleCondition($rd)) then {s: "converging", l: "Updating"}
              elif $rs == "True" then (if $unsynced then {s: "drift", l: "Drift", c: "healthy"} else $healthy end)
              else {s: "converging", l: (if $rr != "" then $rr elif $rs == "False" then "NotReady" else "Unknown" end)} end )
          elif $g == "kagent.dev" and $k == "modelconfigs" then
            {{/* thirdPartyKindEval: a kagent ModelConfig has no Ready; it is Accepted, and its
                 ResolvedRefs, where present, True — both current. */}}
            ( ([ $c[]? | select(.type == "Accepted") ][0]) as $acc
              | ([ $c[]? | select(.type == "ResolvedRefs") ][0]) as $refs
              | if $acc == null then $noReadiness
                elif ($obj | staleCondition($acc)) then {s: "converging", l: "Updating"}
                elif $acc.status != "True" then {s: "converging", l: (($acc.reason // "") | if . != "" then . else "NotReady" end)}
                elif $refs != null and ($obj | staleCondition($refs)) then {s: "converging", l: "Updating"}
                elif $refs != null and $refs.status != "True" then {s: "converging", l: (($refs.reason // "") | if . != "" then . else "NotReady" end)}
                else $healthy end )
          else $noReadiness end ) as $v
      | {
          {{/* The kind as served: the fetched object's own, else discovery's for its group and
               plural, else the core map; a group discovery could not read prints the plural as
               status.managed records it, never a kind made up from it (REL-2). */}}
          kind: (if (($obj.rkind) // "") != "" then $obj.rkind else ($served[$m._grp + "|" + $m._kind] // $kindMap[$m._kind] // $m._kind) end),
          name: $m._name,
          ns: $m._rns,
          {{/* A workload's replicas, for the rollout's lagging line (portal.compositionRollout): the ready and desired counts of a
               fetched Deployment, StatefulSet or DaemonSet, as workloadReady below reads them. null for any other row. */}}
          workload: (if $found and $g == "apps" and (["deployments", "statefulsets", "daemonsets"] | any(. == $k))
                     then (if $n.desiredNumberScheduled != null then {ready: ($n.numberReady // 0), desired: $n.desiredNumberScheduled} else {ready: ($n.readyReplicas // 0), desired: ($n.replicas // 1)} end)
                     else null end),
          state: $v.s,
          {{/* The class this row is COUNTED in (core-provider's verdict); `state` is what it shows. */}}
          countedAs: ($v.c // $v.s),
          {{/* LABEL AND COLOUR ARE COMPUTED HERE, not derived from `state` by the widget.
               The list used to bind `color: value: '{state}'` through a `map:` of five entries
               and build the label by upper-casing the state's first letter. Both work only for
               a state the map happens to list: a state with no entry falls through to the raw
               string as a colour NAME, and getColorCode returns near-black for a name it does
               not know — so a new state renders as dark ink and nothing reports it.

               clusters-page's `cluster-detail` already computes readyLabel/readyColor server-side for
               exactly this reason. Doing the same here makes the vocabulary and the palette one
               decision in one place, and the label verbatim rather than re-cased: the status
               pill rule is a single PascalCase K8s-native token, taken from the object where
               possible. */}}
          stateLabel: $v.l,
          {{/* The label of a row with no health signal is a CODE (NoReadyCondition, or the reason the controllers record: ZeroEvidence,
               GrantNotSettled, AssumedUpToDate, NotObserved, ObserveFailed, ReadyNotSetAfterObserve), not a word for a person: the table says
               "No health signal", as the card above it does, and keeps the code for the tooltip. A Ready=Unknown with a reason no list names is
               the same: no signal, with "Ready=Unknown" for the tooltip (the label stays "Unknown", Kubernetes' own word, for the rollout and the filters). A child's own status.phase ("Failed" on a MongoDBCommunity) is a word the object
               carries and stays. */}}
          noSignalCode: (if ($v.code // false) then ($v.t // $v.l) else "" end),
          label: $v.l,
          {{/* A requires-action row's own words: the condition's message verbatim, and what to do. "" otherwise. */}}
          detail: ($v.d // ""),
          action: ($v.a // ""),
          {{/* A function of the state alone. notObserved is scored BELOW drift, per
               provider-runtime: a child we cannot observe is a weaker claim than one we can see
               has drifted. Terminal scores BELOW an unrecognised failure: the controller has
               stopped and nothing will change it without a human. */}}
          healthPercent: ({healthy: 100, drift: 70, readyNotSet: 60, converging: 50, pending: 50, unknown: 50,
                           noReadiness: 50, notObserved: 40, failed: 20, terminal: 15, unread: 0, notFound: 0}[$v.s] // 50),
          # IA F5 + F5-full: composition.krateo.io children drill into the first-class
          # /compositions detail; EVERY other kind drills into the generic /resources view
          # (namespaced → its ns; cluster-scoped → the "cluster" filler; core group → "core").
          # The last-mile is now closed for every managed child, whatever its kind.
          navHref: (if ($readable | not) or $forbidden then ""
                    elif ($m._grp == "composition.krateo.io")
                    then ("/compositions/" + $m._cns + "/" + $m._name
                          {{/* THE LINK NAMES THE KIND. A child composition may share its parent's name and namespace
                               (the Vcluster `redi` a SelfserviceKrateo `redi` creates), and the route carries neither
                               group nor kind, so the link carries them as ?apiVersion and ?kind: the page then loads
                               exactly this composition. The kind is the object's own, else the one discovery serves
                               the plural as; with neither, no query, and the page picks the outermost as before. */}}
                          + (((($obj.rkind // "") | if . == "" then $ek else . end)) as $ck
                             | if $ck == "" then "" else ("?apiVersion=" + (($m._grp + "/" + $m._ver) | @uri) + "&kind=" + ($ck | @uri)) end))
                    else ("/resources/" + (if $m._rns == "" then "cluster" else $m._rns end) + "/" + $m._grp + "/" + $m._ver + "/" + $m._kind + "/" + $m._name) end)
        }
        {{/* "Not readable" is this chart's own word (a Secret, or a child this caller may not read): it names its catalog key
             beside the literal, which the frontend resolves in the person's language. Every other label is a Kubernetes
             token taken from the object, verbatim, and carries no key. */}}
        + (if $v.s == "unread" then {labelKey: "app.compositions.resources.state-unread"} elif $v.l == "Healthy" then {labelKey: "app.compositions.resources.state-healthy"} elif $v.l == "NotReady" then {labelKey: "app.compositions.rollout.not-ready"} else {} end) )
  ) as $rows
| ($rows | map(select(.state != "unread"))) as $checked
| ($checked | length) as $total
| ($checked | map(select(.countedAs == "healthy")) | length) as $healthy
# Workload projection of the COMPOSITION itself (ridden in on _wh/_whMsg): resources can
# all match declared-vs-actual while the pods behind them crashloop — `converged` must not
# claim full convergence then, and the rail widget caps/annotates from these two keys.
# ($managed[0] on an empty list is null → null._wh == false → false: safe when the comp
# declares no managed resources.)
| ($managed[0]._wh == false) as $whBad
| (if $whBad then ($managed[0]._whMsg // "") else "" end) as $whMsg
# THE COMPOSITION'S OWN STATE, the one every page prints (portal.compositionStateDefs), from the
# Ready and Synced that ride on every row: the verdict says Paused or Unknown from it. Paused
# since: when a condition took the ReconcilePaused reason (the annotation carries no time).
| ({ conditions: ($managed[0]._conds // []), wh: $managed[0]._wh } | compositionVerdict) as $cv
| ([ ($managed[0]._conds // [])[] | select(.reason == "ReconcilePaused" or .reason == "ReconcileGracefullyPaused") | .lastTransitionTime // empty ] | min) as $pausedAt
| ([ ($managed[0]._conds // [])[] | select(.type == "Ready") ][0] // {}) as $cready
{{/* THE ROLLOUT, resource-aware (portal.compositionRollout, portal.compositionFailure): the composition's own trimmed status rides on
     the _meta row `found` emits (so a composition with no managed entries yet is still read), and this page's own figures are
     the resources: how many of the checked ones are healthy, and the first workload still short of its replicas. No count when
     nothing was checked. */}}
| (metaOf({{ include "portal.foundRows" . }}; $n; $ns; {{ $av }}; {{ $kd }})) as $meta
| ((first($rows[] | select(.workload != null and .workload.ready < .workload.desired) | {kind, name, ready: .workload.ready, desired: .workload.desired})) // null) as $lagging
| (if $meta == null then null else ({status: $meta._st} | compositionRollout(if $total > 0 then {ready: $healthy, total: $total, lagging: $lagging} else null end)) end) as $rollout
{{/* WHEN EACH STAGE FIRST HAPPENED, from the composition's own fields (core-provider): Accepted is its creation time, Installing, Installed and Ready are
     status.firstInstallStartedTime, firstInstalledTime and firstReadyTime. The first two are absent on a composition older than core-provider's tracking: the
     stage then has no time and the page says so ("before tracking"), never an invented one. */}}
| (if $rollout == null then null else ($rollout | .stages |= map(. as $s | . + { at: (($meta._st.times // {})[$s.key] // "") })) end) as $rollout
| {
    {{/* WHY THERE IS NO ROLLOUT when the composition's own read failed (the list read, or the by-name read of the twin that reaches it for a person who only holds it by name; the twin answering only 404 is a kind not served): "denied" (a 403) or "failed" (anything else), null when the read worked (or nothing was asked
         for). errorKey is a list of strings and Status objects (snowplow accumulates every failure of the step); only the class is emitted, never the backend's words. */}}
    readFailed: (if $meta != null then null else ([ (.foundErr // empty){{ if not .focusRoot }}, ((.foundSharedErr // empty) | if type == "array" then (if length > 0 and all(.[]; type == "object" and .code == 404) then empty else . end) else . end){{ end }} ] | flatten | map(select(. != null and . != "")) ) as $e
      | if ($e | length) == 0 then null
        elif ($e | any(if type == "object" then (((.code // 0) | tonumber? // 0) == 403 or (.reason // "") == "Forbidden") else (tostring | test("forbidden|403"; "i")) end)) then "denied"
        else "failed" end end),
    rollout: $rollout,
    {{/* WHICH RESOURCES HAVE NO HEALTH SIGNAL, and how to get to them. the page's ?show= is NOT read here (that would make every widget on this query declare it): the list and its two lines read it themselves. noSignal.href is the one resource's own page when
         exactly one has no signal, else this composition's page narrowed to them. The buckets are the evidence line's (no readiness, Ready Unknown, not observed, no Ready set), and the same four the graph draws as unknown. */}}
    noSignal: (($rows | map(select(.state == "noReadiness" or .state == "unknown" or .state == "notObserved" or .state == "readyNotSet"))) as $ns2
      | { count: ($ns2 | length),
          kinds: ($ns2 | map((.kind // "") | tostring) | map(select(. != "")) | unique),
          allHref: (if $meta == null then "" else ("/compositions/" + $meta._cns + "/" + $meta._cn + "?apiVersion=" + (($meta._capi // "") | @uri) + "&kind=" + (($meta._ckind // "") | @uri)) end),
          href: (if ($ns2 | length) == 1 and (($ns2[0].navHref // "") != "") then $ns2[0].navHref
                 elif $meta == null then ""
                 else ("/compositions/" + $meta._cns + "/" + $meta._cn + "?apiVersion=" + (($meta._capi // "") | @uri) + "&kind=" + (($meta._ckind // "") | @uri) + "&show=no-signal") end) }),
    failure: (if $meta == null then null else ({status: $meta._st} | compositionFailure) end),
    {{/* Each row says whether it has no health signal (the four states the evidence line and the graph count as unjudged), so a widget that narrows the list reads a flag, not a list of states. */}}
    resources: ($rows | map(. + {unjudged: (.state == "noReadiness" or .state == "unknown" or .state == "notObserved" or .state == "readyNotSet")})),
    {{/* The graph, or null (nothing true to draw): see _graph.tpl. Reads only what this page already read, as the caller. */}}
    graph: graphOf($fetched; $rows),
    total: $total,
    healthyCount: $healthy,
    unreadCount: (($rows | length) - $total),
    driftCount: ($rows | map(select(.state == "drift")) | length),
    failedCount: ($rows | map(select(.state == "failed")) | length),
    pendingCount: ($rows | map(select(.state == "pending")) | length),
    notFoundCount: ($rows | map(select(.state == "notFound")) | length),
    {{/* Each state counted by its OWN predicate rather than by subtraction, so a state added
         later cannot land in an existing bucket silently — which is how Ready=Unknown ended up
         reported as pending in the first place. The test asserts the counts PARTITION the
         checked rows, which is the only assertion that catches a state counted twice or not at
         all. */}}
    {{/* A state maps to exactly ONE count, and the test asserts the counts sum to total. The
         two new Ready=False states fold into the buckets that match what they MEAN —
         `converging` is progress, `terminal` is a failure — rather than earning chips of their
         own, because the chip row answers "how much of this is wrong", not "how". */}}
    notObservedCount: ($rows | map(select(.state == "notObserved")) | length),
    terminalCount: ($rows | map(select(.state == "terminal")) | length),
    convergingCount: ($rows | map(select(.state == "converging")) | length),
    readyNotSetCount: ($rows | map(select(.state == "readyNotSet")) | length),
    unknownCount: ($rows | map(select(.state == "unknown")) | length),
    noReadinessCount: ($rows | map(select(.state == "noReadiness")) | length),
    convergencePercent: (if $total > 0 then (($healthy * 100 / $total) | floor) else 0 end),
    {{/* Converged is "every resource matches the desired state", which a drifted one does not:
         it is counted healthy, and still keeps this false. */}}
    converged: (($rows | length) > 0 and $healthy == $total and ($rows | all(.state != "drift")) and ($whBad | not)),
    workloadUnhealthy: $whBad,
    workloadMessage: $whMsg,
    composition: {
      state: (if ($managed | length) == 0 then "" else $cv.state end),
      stateLabel: (if ($managed | length) == 0 then "" else ($cv.state | compositionStateName) end),
      pausedAt: (if $pausedAt == null then "" else ($pausedAt | tostring) end),
      pausedSince: (if $pausedAt == null then "" else (try ($pausedAt | fromdateiso8601 | ((strftime("%d") | tonumber | tostring) + " " + strftime("%b %H:%M") + " UTC")) catch "") end),
      {{/* When Ready last became True (the condition's own transition time), for the headline's "Running since": empty unless Ready is True. */}}
      readySince: (if ($cv.ready and ($cv.paused | not) and ($cready.status // "") == "True") then (($cready.lastTransitionTime // "") | tostring) else "" end),
      readyReason: (($cready.reason // "") | tostring),
      readyMessage: (($cready.message // "") | tostring | ltrimstr("Composition health is unknown: "))
    }
  }
{{- end -}}

{{/* SHARING A SINGLE COMPOSITION: outside the by-GET focus path, the composition is found by a `list` read and by a twin read under `get` by
     name (stage foundShared). Both take the dict of the steps and the filter.
       portal.foundRows   the expression the later steps read the found rows from; `.found` on the by-GET focus path
       portal.foundLast   the stage a later step waits on */}}
{{- define "portal.foundRows" -}}
{{- if not .focusRoot -}}
([ (.found // empty), (.foundShared // empty) ] | map(if type == "array" then .[] else empty end) | reduce .[] as $r ({seen: {}, out: []}; ($r | tojson) as $k | if .seen[$k] then . else (.seen[$k] = true | .out += [$r]) end) | .out)
{{- else -}}
.found
{{- end -}}
{{- end -}}
{{- define "portal.foundLast" -}}
{{- if not .focusRoot -}}foundShared{{- else -}}found{{- end -}}
{{- end -}}
