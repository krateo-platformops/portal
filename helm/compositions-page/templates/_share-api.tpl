{{/* COPIED FROM helm/settings-page/templates/_share-api.tpl so this chart can include the share defines (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* SHARE ONE COMPOSITION (the Access page's "Share a composition" form and "Shared compositions" list). Read as the
     signed-in person, so what is offered, what is greyed and what is listed is what that person may do.
     Emits:
     .options   the compositions the caller may list, as `{label, description, value}`, without the ones this persona
                already holds a Role for. `value` is `<apiVersion>|<Kind>|<plural>|<namespace>|<name>|<uid>`: all the
                form needs to name the composition in a Role (its plural, under resourceNames) and to tie the Role to it
                (an ownerReference needs the apiVersion, kind, name and uid). Kinds come from the CompositionDefinitions
                the caller may list UNIONED with the API server's own discovery of the composition group, so a customer's
                administrator, who holds rights on their compositions but none on the blueprints, is offered them.
     .groups    {mode, options}: `set` (the ConfigMap krateo-system/krateo-access-groups is readable and names groups: each
                `{id, label, names}`, ALL its names written as subjects and shown once), `free` (the ConfigMap does not exist and the caller is a
                cluster administrator: a group's name is typed, not checked) or `person` (everything else: sharing is with a person only).
     .shared    one row per Role labelled krateo.io/shared-composition the caller may list, with `state` shared (a
                RoleBinding exists) or unfinished (the Role is there, the binding is not: a share that stopped half way, or a binding somebody deleted on purpose; the page says "Not in effect").
     .deniedCreateRole, .shared[].cannotRemove   what the caller may not do, from the caller's own RBAC (access stages). */}}
{{/* THE STATE OF A SHARE is computed in one place: a Role is "shared" when a RoleBinding of the same namespace names it, otherwise "unfinished". The Access page list (share.api) and the
     list in a composition's page (share.who) both call these jq definitions.
     EACH LIST IS SEARCHED ONCE. A filter that searches a list for every row of another list grows with the product of the two: with about 6,900 shares the form took 82 s of jq and
     snowplow answered "context deadline exceeded". The lists are read into ONE object each, by `from_entries` (native, linear; a `reduce` that sets one key at a time copies the
     whole object at every key in snowplow's gojq and is square again), and the rows read the object. A KEY IS THE JSON TEXT OF AN ARRAY ([namespace, name]), so two names cannot
     collide whatever characters they hold. test-share-scale.py turns red when a program grows faster than about linearly. */}}
{{/* WHOM A GROUP'S SHARE IS REALLY FOR: the subjects of its RoleBinding (without one, the names its Role carries), compared with the names the platform's list has NOW for the group of that id.
     When they are not the same set the row says so, names them and can't be finished (`otherNames`); a list that could not be read compares nothing, and the row shows the names (`groupNames`).
     `namesUnsure`: nothing is written from these names. Both lookups are objects, as above. */}}
{{- define "share.stateDef" -}}
def shareBoundRole($bindings): [ $bindings[] | {key: ([.namespace, .roleName] | tojson), value: true} ] | from_entries;
def shareBoundName($bindings): [ $bindings | group_by([.namespace, .name] | tojson)[] | {key: (.[0] | [.namespace, .name] | tojson), value: map(.roleName)} ] | from_entries;
def shareState($boundRole; $r): (if $boundRole[([$r.namespace, $r.name] | tojson)] == true then "shared" else "unfinished" end);
def shareElsewhere($boundName; $r): (([ ($boundName[([$r.namespace, $r.name] | tojson)] // [])[] | select(. != $r.name) ] | length) > 0);
def shareDenied($deniedNs): [ $deniedNs[] | {key: tojson, value: true} ] | from_entries;
def shareSubjects($bindings): [ $bindings | group_by([.namespace, .roleName] | tojson)[] | {key: (.[0] | [.namespace, .roleName] | tojson), value: ([ .[] | (.names // [])[] ] | unique)} ] | from_entries;
def shareGroups($cm): (try (($cm.groups // "") | fromjson | select(type == "array")) catch null) as $list
  | if $list == null then null else ([ $list[] | objects | {key: ((.id // "") | tostring), value: ([ (.names // []) | (if type == "array" then .[] else . end) | tostring ] | unique)} ] | from_entries) end;
def shareCheck($groups; $named; $r): ($r.subjectName // "") as $id
  | ($named[([$r.namespace, $r.name] | tojson)] // [] | if length > 0 then . else accessNamesOf($r.subjectNames; $id) end) as $names
  | (if $r.subjectKind != "Group" or $names == null then false
     elif $groups != null and $groups[$id] != null then ($names | unique) != $groups[$id]
     elif $groups != null then $names != [$id] else false end) as $other
  | ($names // [] | map("“" + . + "”") | join(", ")) as $text
  | { otherNames: (if $other then $text else "" end),
      groupNames: (if $r.subjectKind == "Group" and $groups == null and $names != null and $names != [$id] then $text else "" end),
      namesUnsure: ($names == null or $other or ($r.subjectKind == "Group" and ($groups == null or $groups[$id] == null) and $names != [$id] and (($r.subjectNames // "") | startswith("[") | not))) };
def shareKinds($k): $k | reverse | map(objects | {key: ([.kind, .version] | tojson), value: .}) | from_entries;
def shareKind($kBy; $c): $kBy[([$c.kind, ($c.av | split("/")[1])] | tojson)];
{{- end -}}
{{/* THE SHARE RESTACTION, ONE DEFINITION (dict: ctx, name, fixed). The Access page renders it as "access-share" (every composition the caller may list, the labelled
     Roles and RoleBindings, the removal rights); the copy in the compositions page (COPIED FROM, byte-identical) renders it as "composition-share" with `fixed`: the
     ONE composition the page names (extras name, namespace, apiVersion, kind), listed by a field selector as the caller, the same answers for the same form, and
     none of the stages that read the whole list of shares. */}}
{{- define "share.api" -}}
{{- $ctx := .ctx -}}{{- $fixed := .fixed -}}{{- $name := .name -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ $name }}
  namespace: {{ $ctx.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  api:
  - name: crds
    path: /apis/core.krateo.io/v1alpha1/compositiondefinitions
    verb: GET
    headers:
      - 'Accept: application/json'
    userAccessFilter:
      verb: list
      group: core.krateo.io
      resource: compositiondefinitions
      namespaceFrom: .metadata.namespace
    filter: '[.crds.items[]? | select(.status.resource != null and .status.apiVersion != null) | {plural: .status.resource, version: (.status.apiVersion | split("/")[1])}] | unique'
    continueOnError: true
    errorKey: crdsError
  - name: versions
    dependsOn:
      name: crds
    path: /apis/composition.krateo.io
    verb: GET
    headers:
      - 'Accept: application/json'
    filter: '[.versions.versions[]? | {version: .version}]'
    continueOnError: true
    errorKey: versionsError
  - name: kinds
    dependsOn:
      name: versions
      iterator: ".versions"
    path: ${ "/apis/composition.krateo.io/" + .version }
    verb: GET
    headers:
      - 'Accept: application/json'
    filter: '(.kinds // .) as $r | [ $r.resources[]? | select((.name | test("/")) | not) | {kind: .kind, plural: .name, version: ($r.groupVersion | split("/")[1])} ]'
    continueOnError: true
    errorKey: kindsError
{{- if $fixed }}
  - name: allCompositions
    dependsOn:
      name: kinds
      iterator: '(.kind // "") as $k | (((.apiVersion // "") | split("/") | .[1]) // "") as $v | (.name // "") as $n | (.namespace // "") as $ns | [ ((.kinds // []) | flatten)[] | select(.kind == $k and .version == $v) | {plural, version, n: $n, ns: $ns} ] | unique'
    path: ${ "/apis/composition.krateo.io/" + .version + "/" + .plural + "?fieldSelector=metadata.name%3D" + .n + "%2Cmetadata.namespace%3D" + .ns }
    verb: GET
    headers:
      - 'Accept: application/json'
    userAccessFilter:
      verb: list
      group: composition.krateo.io
      resourcesFrom: '(.kind // "") as $k | (((.apiVersion // "") | split("/") | .[1]) // "") as $v | [ ((.kinds // []) | flatten)[] | select(.kind == $k and .version == $v) | .plural ] | unique'
      namespaceFrom: .metadata.namespace
    filter: '[(.allCompositions // .).items[]? | {uid: .metadata.uid, name: .metadata.name, ns: .metadata.namespace, kind: .kind, av: .apiVersion}]'
    continueOnError: true
    errorKey: allCompositionsError
{{- else }}
  - name: allCompositions
    dependsOn:
      name: kinds
      {{/* ONE LIST PER KIND, not one per served version: a kind served at several versions answers a list at every one of them with every stored object (conversion None), so
           a read per version offered each composition once per version. The kind is read at its highest SERVED version by numbers (v0-2-170 after v0-2-99), as the other composition lists do: the version comes from discovery whenever it lists the kind, and from a definition's status only when it does not (a definition that is ahead of what is served, during an update, would be read at a version that answers 404). */}}
      iterator: 'def hi: sort_by(((.version // "") | ltrimstr("v") | split("-") | map(tonumber? // 0))) | last; (.crds // []) as $c | ((.kinds // []) | flatten | map({plural, version})) as $k | ([ ($c + $k)[] | .plural ] | unique) | map(. as $p | ([ $k[] | select(.plural == $p) ]) as $kp | (if ($kp | length) > 0 then $kp else [ $c[] | select(.plural == $p) ] end) | hi)'
    path: ${ "/apis/composition.krateo.io/" + .version + "/" + .plural }
    verb: GET
    headers:
      - 'Accept: application/json'
    userAccessFilter:
      verb: list
      group: composition.krateo.io
      resourcesFrom: '[ ((.crds // []) + ((.kinds // []) | flatten | map({plural, version})))[] | .plural ] | unique'
      namespaceFrom: .metadata.namespace
    filter: '[(.allCompositions // .).items[]? | {uid: .metadata.uid, name: .metadata.name, ns: .metadata.namespace, kind: .kind, av: .apiVersion}]'
    continueOnError: true
    errorKey: allCompositionsError
{{- end }}
{{- if not $fixed }}
{{ include "share.sharedStages" $ctx }}
{{- end }}
{{ include "share.groupsStage" $ctx }}
  {{/* May the caller create roles in the active namespace, and delete them in each namespace a shared pair lives in? Both are
       `access` stages (snowplow 1.12.92): answered from the caller's own RBAC, no POST, so the RESTAction stays stored and
       pushed. A stage that failed is an errorKey and no answer; the apiserver still refuses a write the caller may not make. */}}
  {{/* Whether the caller may read the groups list, and whether they are a cluster administrator (create on clusterrolebindings:
       through an access check, never through a group's name). With the list in hand the form offers its groups; with none, a
       cluster administrator may type a group's name (not checked), and everybody else shares with a person only. */}}
  - name: mayReadGroups
    continueOnError: true
    errorKey: mayReadGroupsError
    access:
      verb: get
      group: ""
      resource: configmaps
      namespace: krateo-system
      name: krateo-access-groups
  - name: isClusterAdmin
    continueOnError: true
    errorKey: isClusterAdminError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: clusterrolebindings
      namespace: ""
  - name: mayCreateRole
    dependsOn:
      name: ""
{{- if $fixed }}
      iterator: '[ { namespace: (.namespace // "") } ]'
{{- else }}
      iterator: '[ { namespace: (.ns // "") } ]'
{{- end }}
    continueOnError: true
    errorKey: mayCreateRoleError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: roles
      namespace: ${ .namespace }
  - name: mayCreateRoleBinding
    dependsOn:
      name: ""
{{- if $fixed }}
      iterator: '[ { namespace: (.namespace // "") } ]'
{{- else }}
      iterator: '[ { namespace: (.ns // "") } ]'
{{- end }}
    continueOnError: true
    errorKey: mayCreateRoleBindingError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
  {{/* Which level of rights the caller may GIVE on each composition: what they hold on it by name (access stages, their own RBAC;
       `name` is honoured for get, patch and delete). The apiserver's escalation check allows a Role only for verbs the grantor holds,
       so the form offers a level only where one of the listed compositions allows it. A failed or missing answer is "not held". */}}
  - name: mayGet
    dependsOn:
      name: allCompositions
      iterator: &compIter '. as $d | ((($d.kinds // []) | flatten) | reverse | map(objects | {key: ([.kind, .version] | tojson), value: .}) | from_entries) as $kBy | [ (($d.allCompositions // []) | flatten)[] | . as $c | $kBy[([$c.kind, ($c.av | split("/")[1])] | tojson)] as $m | select($m != null) | {resource: $m.plural, namespace: $c.ns, name: $c.name} ] | .[0:500]'
    continueOnError: true
    errorKey: mayGetError
    access:
      verb: get
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
      name: ${ .name }
  - name: mayPatch
    dependsOn:
      name: allCompositions
      iterator: *compIter
    continueOnError: true
    errorKey: mayPatchError
    access:
      verb: patch
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
      name: ${ .name }
  - name: mayDelete
    dependsOn:
      name: allCompositions
      iterator: *compIter
    continueOnError: true
    errorKey: mayDeleteError
    access:
      verb: delete
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
      name: ${ .name }
  {{/* The same question for a WHOLE kind in one namespace (the second scope: every composition of one blueprint there, no names): what the caller
       holds on the kind. The grant gives get, list and watch, so a caller holding no list on it is offered nothing; patch and delete
       decide the levels. No `name`: the kind is asked as a whole. */}}
  - name: mayKindList
    dependsOn:
      name: allCompositions
      iterator: &kindIter '. as $d | ((($d.kinds // []) | flatten) | reverse | map(objects | {key: ([.kind, .version] | tojson), value: .}) | from_entries) as $kBy | [ (($d.allCompositions // []) | flatten)[] | . as $c | $kBy[([$c.kind, ($c.av | split("/")[1])] | tojson)] as $m | select($m != null) | {resource: $m.plural, namespace: $c.ns} ] | unique | .[0:200]'
    continueOnError: true
    errorKey: mayKindListError
    access:
      verb: list
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
  - name: mayKindPatch
    dependsOn:
      name: allCompositions
      iterator: *kindIter
    continueOnError: true
    errorKey: mayKindPatchError
    access:
      verb: patch
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
  - name: mayKindDelete
    dependsOn:
      name: allCompositions
      iterator: *kindIter
    continueOnError: true
    errorKey: mayKindDeleteError
    access:
      verb: delete
      group: composition.krateo.io
      resource: ${ .resource }
      namespace: ${ .namespace }
{{- if not $fixed }}
  - name: mayRemove
    dependsOn:
      name: sharedRoles
      iterator: '[ (.sharedRoles // [])[] | {namespace: .namespace} ] | unique'
    continueOnError: true
    errorKey: mayRemoveError
    access:
      verb: delete
      group: rbac.authorization.k8s.io
      resource: roles
      namespace: ${ .namespace }
  - name: mayRemoveBinding
    dependsOn:
      name: sharedRoles
      iterator: '[ (.sharedRoles // [])[] | {namespace: .namespace} ] | unique'
    continueOnError: true
    errorKey: mayRemoveBindingError
    access:
      verb: delete
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
  {{/* Finishing a share writes its RoleBinding: asked in each namespace a shared pair lives in, not in the one the page is scoped to. */}}
  - name: mayFinish
    dependsOn:
      name: sharedRoles
      iterator: '[ (.sharedRoles // [])[] | {namespace: .namespace} ] | unique'
    continueOnError: true
    errorKey: mayFinishError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
{{- end }}
  filter: >
    {{- include "portal.readFailureDefs" $ctx | nindent 4 }}
    {{- include "access.subjectDefs" $ctx | nindent 4 }}
    {{- include "share.stateDef" $ctx | nindent 4 }}
{{- if $fixed }}
    (if (.namespace // "") != "" then .namespace else {{ $ctx.Release.Namespace | quote }} end) as $ns
{{- else }}
    (if (.ns // "") != "" then .ns else {{ $ctx.Release.Namespace | quote }} end) as $ns
{{- end }}
    | ((.kinds // []) | flatten) as $k
{{- if $fixed }}
    {{/* The composition's page lists no shared pairs (the who-table has its own RESTAction), so this RESTAction has no sharedRoles, sharedBindings,
         mayRemove or mayRemoveBinding stage: nothing is read here that no stage answers. */}}
    | ([]) as $roles
    | ([]) as $bindings
    | ([]) as $deniedNs
    | ([]) as $unfinishableNs
    | ([]) as $errs
    | (false) as $unread
{{- else }}
    {{/* A LIST THAT COULD NOT BE READ IS NOT "NOTHING SHARED". The Roles and the RoleBindings are two reads; the state of a share needs both (a failed RoleBinding read would make every share read "Not in effect"), so
         either failing leaves no rows and says so (`sharedUnread`, with the class of the failure). A 404 on a list (the kind is not served) is a real empty list. */}}
    | ([ .sharedRolesError, .sharedBindingsError ] | map(select(. != null and . != [] and . != ""))) as $errs
    | (($errs | length) > 0 and (notServed($errs | flatten) | not)) as $unread
    | ([ ((.sharedRoles // []) | if type == "array" then . else [.] end)[] | objects ]) as $roles
    | ([ ((.sharedBindings // []) | if type == "array" then . else [.] end)[] | objects ]) as $bindings
    | ([ ((.mayRemove // []), (.mayRemoveBinding // [])) | [ . ] | flatten | .[] | objects | select(has("allowed") and .allowed != true) | .namespace ]) as $deniedNs
    | ([ (.mayFinish // []) | [ . ] | flatten | .[] | objects | select(has("allowed") and .allowed != true) | .namespace ]) as $unfinishableNs
{{- end }}
    | (shareBoundRole($bindings)) as $boundRole
    | (shareBoundName($bindings)) as $boundName
    | (shareSubjects($bindings)) as $named
    | (shareGroups(.groupsCm)) as $groups
    | (shareDenied($deniedNs)) as $deniedBy
    | (shareDenied($unfinishableNs)) as $unfinishableBy
    | (shareKinds($k)) as $kBy
    | def held($v): reduce ([ ($v // []) | [ . ] | flatten | .[] | objects | select(has("allowed")) ][]) as $a ({}; .[$a.namespace + "/" + $a.resource + "/" + $a.name] = ($a.allowed == true));
      held(.mayGet) as $hGet | held(.mayPatch) as $hPatch | held(.mayDelete) as $hDelete
    | def heldKind($v): reduce ([ ($v // []) | [ . ] | flatten | .[] | objects | select(has("allowed")) ][]) as $a ({}; .[$a.namespace + "/" + $a.resource] = ($a.allowed == true));
      heldKind(.mayKindList) as $kList | heldKind(.mayKindPatch) as $kPatch | heldKind(.mayKindDelete) as $kDelete
    | (try ((.groupsCm.groups // "") | fromjson) catch null) as $map
{{- if $fixed }}
    | ({{ include "share.ops" (dict "ctx" $ctx "fixed" true "live" true "inert" false) | fromYamlArray | toJson }}) as $ops
    | ({{ include "share.readFirst" (dict "ctx" $ctx "name" "composition-fresh-read" "live" true "picks" "@@C@@" "held" "composition-share-held") | fromYaml | toJson }}) as $rf
{{- end }}
    | {
{{- if not $fixed }}
      username: (.username // ""),
{{- end }}
      ns: $ns,
      deniedCreateRole: (([ ((.mayCreateRole // []), (.mayCreateRoleBinding // [])) | [ . ] | flatten | .[] | objects | select(has("allowed")) | select(.allowed != true) ] | length) > 0),
      groups: (def yes($p): ([ ($p // []) | [ . ] | flatten | .[] | objects | select(has("allowed")) ] | .[0]) as $r | ($r != null and $r.allowed == true);
               ([ ($map | if type == "array" then . else [] end)[] | select((.names // []) | length > 0) ]) as $listed
               | if (.groupsCm.found // false) and ($listed | length) > 0
                   then {mode: "set", options: [ $listed[] | {id: (.id | tostring), label: ((.label // .id) | tostring), names: (.names | if type == "array" then . else [.] end)} ]}
                 elif (.groupsCm.found // false) then {mode: "person", options: []}
                 elif yes(.mayReadGroups) and yes(.isClusterAdmin) then {mode: "free", options: []}
                 else {mode: "person", options: []} end),
      options: ([ ((.allCompositions // []) | flatten)[] | . as $c
                  | shareKind($kBy; $c) as $m
                  | select($m != null)
                  | ($c.ns + "/" + $m.plural + "/" + $c.name) as $key
                  | { label: $c.name, description: ($c.kind + " · " + $c.ns), value: ($c.av + "|" + $c.kind + "|" + $m.plural + "|" + $c.ns + "|" + $c.name + "|" + $c.uid),
                      level: (if ($hGet[$key] == false) then "none" elif ($hPatch[$key] == true and $hDelete[$key] == true) then "delete" elif ($hPatch[$key] == true) then "change" else "open" end) } ]
                | sort_by(.label) | .[0:500]),
      levels: (([ ((.allCompositions // []) | flatten)[] | . as $c | shareKind($kBy; $c) as $m | select($m != null) | ($c.ns + "/" + $m.plural + "/" + $c.name) as $key | select($hGet[$key] != false) | {p: ($hPatch[$key] == true), d: ($hPatch[$key] == true and $hDelete[$key] == true)} ]) as $h | ["open"] + (if ($h | map(.p) | any) then ["change"] else [] end) + (if ($h | map(.d) | any) then ["delete"] else [] end)),
      kindOptions: ([ ((.allCompositions // []) | flatten)[] | . as $c
                      | shareKind($kBy; $c) as $m
                      | select($m != null)
                      | ($c.ns + "/" + $m.plural) as $key
                      | select($kList[$key] != false)
                      | { label: $c.kind, description: $c.ns, value: ($c.av + "|" + $c.kind + "|" + $m.plural + "|" + $c.ns),
                          level: (if ($kPatch[$key] == true and $kDelete[$key] == true) then "delete" elif ($kPatch[$key] == true) then "change" else "open" end) } ]
                    | unique_by(.value) | sort_by(.label, .description) | .[0:200]),
      kindLevels: (([ ((.allCompositions // []) | flatten)[] | . as $c | shareKind($kBy; $c) as $m | select($m != null) | ($c.ns + "/" + $m.plural) as $key | select($kList[$key] != false) | {p: ($kPatch[$key] == true), d: ($kPatch[$key] == true and $kDelete[$key] == true)} ]) as $h | ["open"] + (if ($h | map(.p) | any) then ["change"] else [] end) + (if ($h | map(.d) | any) then ["delete"] else [] end)),
      sharedUnread: $unread,
      sharedUnreadCause: (if $unread then ($errs | readCauseSlug) else "" end),
      shared: ([ $roles[] | select($unread | not) | . as $r
                 | { name: $r.name, namespace: $r.namespace, created: $r.created, scope: $r.scope, kind: (if $r.scope == "kind" then $r.scopeKind else ($r.owner.kind // "") end), composition: ($r.owner.name // ""),
                     ownerApiVersion: ($r.owner.apiVersion // ""), ownerUid: ($r.owner.uid // ""), ownerPlural: ($r.plural // ""),
                     subjectKind: $r.subjectKind, subjectName: $r.subjectName,
                     subjectLabel: (if $r.subjectKind == "Group" then ((($map | if type == "array" then . else [] end) | map(select((.id | tostring) == $r.subjectName)) | first | .label) // $r.subjectName) else $r.subjectName end), subjectNames: $r.subjectNames, subject: $r.subject,
                     rights: (if ($r.verbs | index("delete")) != null then "delete" elif ($r.verbs | index("patch")) != null then "change" else "open" end),
                     state: shareState($boundRole; $r),
                     bindingElsewhere: shareElsewhere($boundName; $r),
                     cannotRemove: ($deniedBy[($r.namespace | tojson)] == true),
                     cannotCreate: ($unfinishableBy[($r.namespace | tojson)] == true) } + shareCheck($groups; $named; $r) ]
               | sort_by(.namespace, .composition))
    }
{{- if $fixed }}
    | . as $o | (($o.options // []) | .[0]) as $one
    | $o + { compositionName: ($one.label // ""),
             ops: (if $one == null then [] else ($ops | walk(if type == "string" then gsub("@@C@@"; ($one.value | tojson)) else . end)) end),
             readFirst: ($rf | walk(if type == "string" then gsub("@@C@@"; (if $one == null then "[]" else "[" + ($one.value | tojson) + "]" end)) else . end)) }
{{- end }}
{{- end -}}

{{/* WHO ALREADY HAS ACCESS TO ONE COMPOSITION (the drawer on a composition's page; dict: ctx, name). The labelled Roles and RoleBindings the caller may list, narrowed to this
     composition: the Roles that name it, and the whole-kind Roles of its kind in its namespace. `readable` is false unless the caller may list BOTH Roles and RoleBindings in
     that namespace (access stages, their own RBAC): the page then says so in one sentence and draws no list, never "nobody". A Role without its RoleBinding is `unfinished`
     ("Not in effect"). */}}
{{- define "share.who" -}}
{{- $ctx := .ctx -}}{{- $name := .name -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ $name }}
  namespace: {{ $ctx.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  api:
{{ include "share.sharedStages" $ctx }}
{{ include "share.groupsStage" $ctx }}
  - name: mayListRoles
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayListRolesError
    access:
      verb: list
      group: rbac.authorization.k8s.io
      resource: roles
      namespace: ${ .namespace }
  - name: mayListBindings
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayListBindingsError
    access:
      verb: list
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
  {{/* What the row actions ask, as the caller (their own rights): stopping or removing a share deletes a RoleBinding and a Role, finishing one creates the binding (and
       giving one creates both). A clear no greys the action with its reason; no answer leaves it usable and the apiserver decides. The same questions as the Access page's. */}}
  - name: mayRemove
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayRemoveError
    access:
      verb: delete
      group: rbac.authorization.k8s.io
      resource: roles
      namespace: ${ .namespace }
  - name: mayRemoveBinding
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayRemoveBindingError
    access:
      verb: delete
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
  - name: mayCreateRole
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayCreateRoleError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: roles
      namespace: ${ .namespace }
  - name: mayCreateRoleBinding
    dependsOn:
      name: ""
      iterator: '[ { namespace: (.namespace // "") } ]'
    continueOnError: true
    errorKey: mayCreateRoleBindingError
    access:
      verb: create
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespace: ${ .namespace }
  filter: >
    {{- include "access.subjectDefs" $ctx | nindent 4 }}
    {{- include "share.stateDef" $ctx | nindent 4 }}
    (.namespace // "") as $ns | (.kind // "") as $kind | (.name // "") as $n
    | ([ ((.sharedRoles // []) | if type == "array" then . else [.] end)[] | objects ]) as $roles
    | ([ ((.sharedBindings // []) | if type == "array" then . else [.] end)[] | objects ]) as $bindings
    | (shareBoundRole($bindings)) as $boundRole
    | (shareBoundName($bindings)) as $boundName
    | (shareSubjects($bindings)) as $named
    | (shareGroups(.groupsCm)) as $groups
    | def yes($p): ([ ($p // []) | [ . ] | flatten | .[] | objects | select(has("allowed")) ] | .[0]) as $r | ($r != null and $r.allowed == true);
      ([ ((.mayRemove // []), (.mayRemoveBinding // [])) | [ . ] | flatten | .[] | objects | select(has("allowed")) | select(.allowed != true) ] | length > 0) as $cannotRemove
      | ([ ((.mayCreateRole // []), (.mayCreateRoleBinding // [])) | [ . ] | flatten | .[] | objects | select(has("allowed")) | select(.allowed != true) ] | length > 0) as $deniedCreate
      | { readable: (yes(.mayListRoles) and yes(.mayListBindings) and $kind != ""),
        deniedCreateRole: $deniedCreate,
        rows: ([ $roles[] | select(.namespace == $ns)
                 | select((.scope == "kind" and .scopeKind == $kind) or (.scope != "kind" and (.owner.kind // "") == $kind and (.owner.name // "") == $n))
                 | . as $r
                 | { subject: (if .subjectKind == "Group" then .subjectName else .subjectName end), subjectKind: .subjectKind, scope: .scope, created: .created,
                     name: .name, namespace: .namespace, composition: (.owner.name // ""), kind: (if .scope == "kind" then .scopeKind else (.owner.kind // "") end),
                     ownerApiVersion: (.owner.apiVersion // ""), ownerUid: (.owner.uid // ""), ownerPlural: (.plural // ""), slug: .subject, subjectName: .subjectName, subjectNames: .subjectNames,
                     bindingElsewhere: shareElsewhere($boundName; $r),
                     cannotRemove: $cannotRemove,
                     rights: (if (.verbs | index("delete")) != null then "delete" elif (.verbs | index("patch")) != null then "change" else "open" end),
                     state: shareState($boundRole; $r) } + shareCheck($groups; $named; $r) ]
               | sort_by(.subject)) }
{{- end -}}

{{/* The groups the platform names for sharing (the ConfigMap krateo-access-groups), written once, used by share.api and share.who. */}}
{{- define "share.groupsStage" -}}
  {{/* The groups the platform names for sharing. Read as the caller; a refusal or a missing ConfigMap leaves `free`. */}}
  - name: groupsCm
    path: /api/v1/namespaces/krateo-system/configmaps/krateo-access-groups
    verb: GET
    headers:
      - 'Accept: application/json'
    continueOnError: true
    errorKey: groupsCmError
    filter: '{found: ((.groupsCm.data // null) != null), groups: (.groupsCm.data.groups // "")}'
{{- end -}}

{{/* The reads of the labelled Roles and RoleBindings, as the caller: written once, used by share.api and share.who. */}}
{{- define "share.sharedStages" -}}
  {{/* The shared pairs, through snowplow's userAccessFilter: a namespace administrator who may list roles only in their
       own namespace sees the pairs there, a cluster administrator every one. */}}
  - name: sharedRoles
    path: /apis/rbac.authorization.k8s.io/v1/roles?labelSelector=krateo.io%2Fshared-composition%3Dtrue
    verb: GET
    headers:
      - 'Accept: application/json'
    userAccessFilter:
      verb: list
      group: rbac.authorization.k8s.io
      resource: roles
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: sharedRolesError
    filter: >
      [ .sharedRoles.items[]?
        | { name: (.metadata.name // ""),
            namespace: (.metadata.namespace // ""),
            created: (.metadata.creationTimestamp // ""),
            subject: (((.metadata.labels // {})["krateo.io/subject"]) // ""),
            subjectKind: (((.metadata.annotations // {})["krateo.io/subject-kind"]) // "User"),
            subjectName: (((.metadata.annotations // {})["krateo.io/subject-name"]) // ""),
            subjectNames: (((.metadata.annotations // {})["krateo.io/subject-names"]) // ""),
            owner: (((.metadata.ownerReferences // [])[0]) // {}),
            scope: (((.metadata.annotations // {})["krateo.io/shared-scope"]) // "composition"),
            scopeKind: (((.metadata.annotations // {})["krateo.io/shared-kind"]) // ""),
            plural: ((((.rules // [])[0].resources // [])[0]) // ""),
            verbs: ([ (.rules // [])[] | (.verbs // [])[] ] | unique) } ]
  - name: sharedBindings
    path: /apis/rbac.authorization.k8s.io/v1/rolebindings?labelSelector=krateo.io%2Fshared-composition%3Dtrue
    verb: GET
    headers:
      - 'Accept: application/json'
    userAccessFilter:
      verb: list
      group: rbac.authorization.k8s.io
      resource: rolebindings
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: sharedBindingsError
    filter: '[ .sharedBindings.items[]? | {name: (.metadata.name // ""), namespace: (.metadata.namespace // ""), roleName: (.roleRef.name // ""), names: [ (.subjects // [])[] | .name ]} ]'
{{- end -}}
