{{/* COPIED FROM helm/settings-page/templates/_share-form.tpl so this chart can include the share defines (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* SHARE ONE COMPOSITION — a Form of its own, so that every field is always shown and every submitted array exists.
     One Role and one RoleBinding PER composition, in the composition's namespace (RBAC names an object inside a
     namespace), named from the composition and the person. Two ops, each fanned out over the picked compositions with
     the op's own `fanOutPath` (frontend ui/src/hooks/runRestOps.ts): an op with nothing picked is not sent, and the
     Role is written for every composition before any binding, so a refusal leaves Roles nobody is bound to, never a
     binding without its Role.
     Rights, three levels, each a list of verbs on THIS composition by name (resourceNames):
       open                       get
       open and change            get, patch
       open, change and delete    get, patch, delete
     NEVER list or create (a resourceNames rule cannot give either), and NEVER update: the portal edits a composition
     with PATCH and deletes it with DELETE, never with PUT; and the administrator roles of a platform hold
     create/patch/delete on the composition kinds but not update (rbac.admins-write), so a Role naming update could not be written
     by an administrator (the apiserver refuses a grant of a verb the grantor does not hold). A person holding patch but not
     update therefore cannot `kubectl replace` it: the documented limit of these levels.
     A level the signed-in person holds on NO composition they may list is not offered, and the field's own description says why (never a notice at the top: it could not follow the scope) (restaction
     access-share: `levels`, from `access` stages on get/patch/delete of each composition by name). When one pick mixes compositions,
     the apiserver refuses a level the person does not hold on one of them (403), said as such below.
     Two scopes, chosen by the first field (`scope`); the fields of the other scope are not shown, so not required and not submitted, and each
     op carries a `when` on the answer (frontend 1.8.237):
       chosen   one Role and one RoleBinding per picked composition, as above.
       kind     ONE Role and ONE RoleBinding for a whole kind in one namespace: resources [plural], verbs get, list, watch, plus patch and
                delete by level; NO resourceNames, NO ownerReference (there is no single owner), never create, never `*`. A composition of that kind
                created later is covered, by design (the form says so). The Role is annotated krateo.io/shared-scope=kind and krateo.io/shared-kind,
                and carries the same shared-composition label so the list below shows it; its list row has no "Finish" (no owner to point at).
     The ownerReference ties both objects to the composition: deleting it removes
     them, so a composition re-created under the same name inherits nothing. blockOwnerDeletion is left out on purpose
     (it needs update on the composition's finalizers, which a namespace administrator does not hold).
     Sharing again with the same person is answered 409 by the apiserver and said as such ("somebody has just shared it, please look again"), never swallowed: an existing Role may carry other rights, and reporting success then would be wrong.
     The whole schema is computed, because its choices are data: the compositions the signed-in person may list, and the
     groups the platform names (ConfigMap krateo-system/krateo-access-groups). */}}
{{/* THE SHARE FORM, ONE DEFINITION. Rendered by form.access-share.yaml (the Access page, name "access-share") and, through the copy in the compositions page
     (a COPIED FROM header; scripts/test-copied-helpers.py keeps it byte-identical), by form.composition-share.yaml (the drawer on a composition's own page, name
     "composition-share", `fixed`: the composition comes from the page address, so the blueprint scope and its picker are not drawn). The writes are the same
     bytes in both; scripts/test-share-drawer.py renders both and compares the Role and RoleBinding they would write, object by object.
     dict: ctx (the chart's root), name (the widget's and its RESTAction's name), fixed (bool). */}}
{{- define "share.form" -}}
{{- $ctx := .ctx -}}{{- $fixed := .fixed -}}{{- $name := .name -}}
{{- $fresh := ternary "composition-fresh-read" "access-fresh-read" $fixed -}}
{{/* The composition itself is read right before the write (_share-fresh-read.tpl), in the window and on the Access page: the window has one, the Access page's form one per pick (`each`).
     Where a whole blueprint is shared the picker is not drawn and there is nothing to read: a frontend before 1.8.250 refuses `each` there, so settings-page requires that one. */}}
{{- $live := true -}}
kind: Form
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ $name }}
  namespace: {{ $ctx.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: {{ if $fixed }}[name, namespace, apiVersion, kind]{{ else }}[username, ns]{{ end }}
  apiRef:
    name: {{ $name }}
    namespace: {{ $ctx.Values.namespace }}
  widgetData:
    layout: vertical
    submitActionId: share
    stringSchema: '{"type":"object","properties":{}}'
    {{/* Two to a row instead of one short word per full-width row. A row sits where its first field stands; the fields a scope or a kind of subject does not show are not there. */}}
{{- if $fixed }}
    {{/* The composition comes from the page and is not a field: neither it, nor the blueprint scope and its picker, are drawn; the submit sends only the person (or group) and the level. */}}
    propertiesToHide: [scope, kind, kindRights, compositions]
    fieldLayout:
      - fields: [subjectKind]
      - fields: [subjectName, group]
      - fields: [rights]
{{- else }}
    fieldLayout:
      - fields: [subjectKind, subjectName, group]
      - fields: [scope, kind]
      - fields: [compositions]
      - fields: [rights, kindRights]
{{- end }}
    {{/* Under the level choice, in the form on the Access page and in the Share window: what the rights are on, so that the giver knows that a person without access to the blueprint and to what the composition created cannot see all of it. Said in general: the portal does not ask for another person's rights. */}}
    {{/* Beside the name: a person's first sign-in is refused when their username already stands in a role binding, and the form cannot read who has signed in. The sentence is the one of the grant form (form.access-grant.yaml). */}}
    fieldHelp:
      - name: subjectName
        text: "Only for people who have signed in at least once. Otherwise their first sign-in will be refused. A group works at any time."
        textKey: app.settings.access-grant-fields.subject-name-signin-help
      - name: rights
        text: "These rights cover the composition itself. Someone without access to its blueprint and its resources can’t see all of its values, or what it created."
        textKey: app.settings.access-share.rights-scope-note
{{- if not $fixed }}
      - name: kindRights
        text: "These rights cover the composition itself. Someone without access to its blueprint and its resources can’t see all of its values, or what it created."
        textKey: app.settings.access-share.rights-scope-note
{{- end }}
    buttonConfig:
      primary:
        label: Share
        labelKey: app.settings.access-share.submit
        icon: fa-share-nodes
    actions:
      rest:
        - id: share
          type: rest
          resourceRefId: create-role
          headers:
            - 'Content-Type: application/json'
          successMessage: "Shared. It takes effect within a few seconds."
          successMessageKey: app.settings.access-share.success
          errorMessage: "Sharing did not finish. Part of it may be written: open the list below, it shows what is left to finish."
          errorMessageKey: app.settings.access-share.error
          {{/* The words of the one write confirmation that opens anyway: written in widgetDataTemplate below (`actions.rest[0].confirmation`), because its
               fields depend on what the groups service answered. */}}
          loading:
            display: true
{{- if not $fixed }}
          {{/* The compositions are read again as the button is pressed; the references the write carries come from that read (share.readFirst, _share-fresh-read.tpl). */}}
          readFirst:
{{- include "share.readFirst" (dict "ctx" $ctx "name" $fresh "live" $live "each" "compositions" "picks" "(.json.compositions // [])") | nindent 12 }}
{{- end }}
          ops:
{{- include "share.ops" (dict "ctx" $ctx "fixed" $fixed "live" $live "inert" $fixed) | nindent 12 }}
  widgetDataTemplate:
    {{/* THE WRITE CONFIRMATION says who gets what: its sentence is a catalog message whose placeholders the Form fills from the answers (`confirmation.fields`, frontend 1.8.245),
         "Share with maria.rossi?" / "maria.rossi can open, change and delete shop, orders-db, billing-api and 2 more". Which fields exist depends on the groups service: a form that offers a person
         only has no kind of subject and no group; where a group is typed (`free`) the group's name is the same field as the person's. The kind of subject, the scope and the rights are asked
         as their constants (`as: value`) because the sentence chooses its words by them in the catalog message (ICU select). The compositions are named by their option titles, the first
         three and "and N more". The notice about compositions created later is part of the sentence, said only when a whole blueprint is chosen. The literal title and message are what an
         older frontend, or a field that cannot be read, shows: never a placeholder on screen. */}}
    - forPath: actions.rest[0].confirmation
      expression: >-
        ${ (.groups.mode // "person") as $m
           | ($m != "person") as $sub
           | { title: {{ if $fixed }}("Share " + (.compositionName // "") + "?"){{ else }}"Share access?"{{ end }},
               titleKey: (if $sub then "app.settings.access-share.confirm-with-subject-title" else "app.settings.access-share.confirm-with-person-title" end),
{{- if $fixed }}
               message: ("This gives the " + (if $sub then "person or group" else "person" end) + " you named the level you chose on " + (.compositionName // "") + ", and nothing else in the namespace. It creates a role and a role binding. It stays shared until someone stops it, even if you no longer have access yourself."),
               messageKey: (if $sub then "app.settings.access-share.confirm-with-subject-message-fixed" else "app.settings.access-share.confirm-with-person-message-fixed" end),
               messageParams: { composition: (.compositionName // "") },
{{- else }}
               message: "This gives the person or group you named the level you chose on what you picked, and nothing else in the namespace. It creates a role and a role binding for each composition, or one pair for a whole blueprint. It stays shared until someone stops it, even if you no longer have access yourself.",
               messageKey: (if $sub then "app.settings.access-share.confirm-with-subject-message" else "app.settings.access-share.confirm-with-person-message" end),
{{- end }}
               okLabel: "Share", okLabelKey: "app.settings.access-share.submit",
               fields: ( [ {param: "name", field: "subjectName"} ]
                         + (if $m == "set" then [ {param: "subjectKind", field: "subjectKind", as: "value"}, {param: "group", field: "group"} ]
                            elif $m == "free" then [ {param: "subjectKind", field: "subjectKind", as: "value"}, {param: "group", field: "subjectName"} ]
                            else [] end)
{{- if $fixed }}
                         + [ {param: "rights", field: "rights", as: "value"} ] ) } }
{{- else }}
                         + [ {param: "scope", field: "scope", as: "value"}, {param: "compositions", field: "compositions", maxItems: 3, moreKey: "app.settings.access-share.confirm-more"},
                             {param: "kind", field: "kind"}, {param: "rights", field: "rights", as: "value"}, {param: "kindRights", field: "kindRights", as: "value"} ] ) } }
{{- end }}
    - forPath: stringSchema
      expression: >-
        ${ (.groups // {mode: "person", options: []}) as $g
           | ((.levels // ["open"]) | if type == "array" and length > 0 then . else ["open"] end) as $lv
           | ((.kindLevels // ["open"]) | if type == "array" and length > 0 then . else ["open"] end) as $klv
           | (.kindOptions // []) as $kinds
           | { required: ((if $g.mode == "set" or $g.mode == "free" then ["subjectKind"] else [] end) + ["subjectName", "scope", "rights", "compositions", "kind", "kindRights"] + (if $g.mode == "set" then ["group"] else [] end)) } as $sch
           | ("\u007b\"type\":\"object\",\"required\":" + ($sch.required | tojson) + ",\"properties\":" + {{ include "share.orderedObject" (dict "pairs" (include "share.formProps" (dict "fixed" $fixed) | indent 11)) }} + "\u007d") }
    {{/* A group is picked from the platform's list, a person is typed: each shows only for its kind. */}}
    - forPath: displayingDependencies
      expression: >-
        ${ ( if ((.groups.mode // "free") == "set") then
               [ { name: "group", dependsOn: { name: "subjectKind", conditionType: "value", value: { type: "string", stringValue: "Group" } } },
                 { name: "subjectName", dependsOn: { name: "subjectKind", conditionType: "value", value: { type: "string", stringValue: "User" } } } ]
             else [] end )
{{- if $fixed }}
           }
{{- else }}
           + [ { name: "compositions", dependsOn: { name: "scope", conditionType: "value", value: { type: "string", stringValue: "chosen" } } },
               { name: "rights", dependsOn: { name: "scope", conditionType: "value", value: { type: "string", stringValue: "chosen" } } },
               { name: "kind", dependsOn: { name: "scope", conditionType: "value", value: { type: "string", stringValue: "kind" } } },
               { name: "kindRights", dependsOn: { name: "scope", conditionType: "value", value: { type: "string", stringValue: "kind" } } } ] }
{{- end }}
{{- if $fixed }}
    {{/* THE COMPOSITION IS NOT A FIELD. The read (restaction composition-share) writes, server side, the same ops as the Access page's with the composition's value from the page's own
         address in them; the form submits only the person or group and the level. The values are names: the write runs with the person's own right and the apiserver decides. */}}
    - forPath: actions.rest[0].ops
      expression: '${ .ops // [] }'
    {{/* The same read-again, with the composition of the page written into it by the RESTAction (restaction composition-share, `readFirst`). */}}
    - forPath: actions.rest[0].readFirst
      expression: '${ .readFirst }'
{{- end }}
    - forPath: initialValues
{{- if $fixed }}
      expression: '${ { subjectKind: "User", subjectName: "", scope: "chosen", rights: "open" } }'
{{- else }}
      expression: '${ { subjectKind: "User", subjectName: (.username // ""), scope: "chosen", rights: "open", kindRights: "open", compositions: [] } }'
{{- end }}
    {{/* Greyed with its reason when the signed-in person may not create roles in the active namespace; the apiserver still decides. */}}
    - forPath: disabled
      expression: '${ .deniedCreateRole // false }'
    {{/* The submit button too: a locked action is greyed, and the notice below is its reason. `disabled` greys the fields only. */}}
    - forPath: submitDisabled
{{- if $fixed }}
      expression: '${ (.deniedCreateRole // false) or (((.options // []) | length) == 0) }'
{{- else }}
      expression: '${ .deniedCreateRole // false }'
{{- end }}
    - forPath: notices
      expression: '${ if (.deniedCreateRole // false) then [{type: "warning", title: "You need permission to create roles and role bindings in this namespace to share a composition. Ask an admin for access.", titleKey: "app.settings.access-share.cannot-share"}] else [] end }'
  {{/* ONE DEFINITION FOR BOTH DOORS (the Access page and the window on a composition's page): the right to write is asked in ONE namespace known when the page is
       built (the composition's; on the Access page the namespace the page is on), never over the whole cluster, where a person who may share in their own namespace
       would have the write silently not sent. Each write goes to its composition's namespace, and the apiserver decides it. */}}
  resourcesRefs:
    items: []
  resourcesRefsTemplate:
    - iterator: '${ [ { namespace: (.ns // "") } | select(.namespace != "") ] }'
      template:
        id: create-role
        apiVersion: rbac.authorization.k8s.io/v1
        resource: roles
        namespace: '${ .namespace }'
        verb: POST
    - iterator: '${ [ { namespace: (.ns // "") } | select(.namespace != "") ] }'
      template:
        id: create-rolebinding
        apiVersion: rbac.authorization.k8s.io/v1
        resource: rolebindings
        namespace: '${ .namespace }'
        verb: POST
{{- end -}}

{{/* THE WRITES OF THE SHARE FORM, ONE DEFINITION (dict: ctx, fixed, inert). Each op is one object written for the person: a Role, then its RoleBinding, for the chosen composition(s)
     and, on the Access page, for a whole kind. On the Access page (fixed false) they read the picked compositions from the answers (`.json.compositions`, fanned out). In the drawer on a
     composition's page (fixed true) the composition is NOT a field: the read (restaction composition-share, `ops`) writes this same text with the composition's value in place of
     `.json.compositions`, server side, from the page's own address; here, the static copy is `inert` (every op `when` false) so that nothing is written if that read did not come. */}}
{{- define "share.opsChosen" -}}
{{- $ctx := . -}}
- resourceRefId: create-role
  fanOutPath: compositions
  when: '${ .json.scope != "kind" }'
  {{- include "settings.shareOpRefusals" $ctx | nindent 2 }}
  payload:
    apiVersion: rbac.authorization.k8s.io/v1
    kind: Role
  payloadToOverride:
    - name: metadata.name
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | $n }'
    - name: metadata.namespace
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | $p[3] }'
    - name: metadata.labels
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | {"krateo.io/shared-composition":"true","krateo.io/subject":$s.slug} }'
    - name: metadata.annotations
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | {"krateo.io/subject-kind":$s.kind,"krateo.io/subject-name":$s.display,"krateo.io/subject-names":($s.names | join(","))} }'
    - name: metadata.ownerReferences
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | ([ (.read.fresh.status.items // [])[] | select(.name == $p[4] and .ns == $p[3] and .kind == $p[1]) ] | first // {}) as $f | [{"apiVersion":$f.apiVersion,"kind":$p[1],"name":$p[4],"uid":$f.uid}] }'
    - name: rules
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | [{"apiGroups":["composition.krateo.io"],"resources":[$p[2]],"resourceNames":[$p[4]],"verbs":(if .json.rights == "delete" then ["get","patch","delete"] elif .json.rights == "change" then ["get","patch"] else ["get"] end)}] }'
- resourceRefId: create-rolebinding
  fanOutPath: compositions
  when: '${ .json.scope != "kind" }'
  {{- include "settings.shareOpRefusals" $ctx | nindent 2 }}
  payload:
    apiVersion: rbac.authorization.k8s.io/v1
    kind: RoleBinding
  payloadToOverride:
    - name: metadata.name
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | $n }'
    - name: metadata.namespace
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | $p[3] }'
    - name: metadata.labels
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | {"krateo.io/shared-composition":"true","krateo.io/subject":$s.slug} }'
    - name: metadata.annotations
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | {"krateo.io/subject-kind":$s.kind,"krateo.io/subject-name":$s.display,"krateo.io/subject-names":($s.names | join(","))} }'
    - name: metadata.ownerReferences
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | ([ (.read.fresh.status.items // [])[] | select(.name == $p[4] and .ns == $p[3] and .kind == $p[1]) ] | first // {}) as $f | [{"apiVersion":$f.apiVersion,"kind":$p[1],"name":$p[4],"uid":$f.uid}] }'
    - name: roleRef
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | {"apiGroup":"rbac.authorization.k8s.io","kind":"Role","name":$n} }'
    - name: subjects
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.compositions | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-" + $p[2] + "-" + $p[4] + "-" + $s.slug) as $n | [$s.names[] | {"apiGroup":"rbac.authorization.k8s.io","kind":$s.kind,"name":.}] }'
{{- end -}}
{{- define "share.opsKind" -}}
{{- $ctx := . -}}
- resourceRefId: create-role
  when: '${ .json.scope == "kind" }'
  {{- include "settings.shareOpRefusals" $ctx | nindent 2 }}
  payload:
    apiVersion: rbac.authorization.k8s.io/v1
    kind: Role
  payloadToOverride:
    - name: metadata.name
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | $n }'
    - name: metadata.namespace
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | $p[3] }'
    - name: metadata.labels
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | {"krateo.io/shared-composition":"true","krateo.io/subject":$s.slug} }'
    - name: metadata.annotations
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | {"krateo.io/subject-kind":$s.kind,"krateo.io/subject-name":$s.display,"krateo.io/subject-names":($s.names | join(",")),"krateo.io/shared-scope":"kind","krateo.io/shared-kind":$p[1]} }'
    - name: rules
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | [{"apiGroups":["composition.krateo.io"],"resources":[$p[2]],"verbs":(["get","list","watch"] + (if .json.kindRights == "delete" then ["patch","delete"] elif .json.kindRights == "change" then ["patch"] else [] end))}] }'
- resourceRefId: create-rolebinding
  when: '${ .json.scope == "kind" }'
  {{- include "settings.shareOpRefusals" $ctx | nindent 2 }}
  payload:
    apiVersion: rbac.authorization.k8s.io/v1
    kind: RoleBinding
  payloadToOverride:
    - name: metadata.name
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | $n }'
    - name: metadata.namespace
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | $p[3] }'
    - name: metadata.labels
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | {"krateo.io/shared-composition":"true","krateo.io/subject":$s.slug} }'
    - name: metadata.annotations
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | {"krateo.io/subject-kind":$s.kind,"krateo.io/subject-name":$s.display,"krateo.io/subject-names":($s.names | join(",")),"krateo.io/shared-scope":"kind","krateo.io/shared-kind":$p[1]} }'
    - name: roleRef
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | {"apiGroup":"rbac.authorization.k8s.io","kind":"Role","name":$n} }'
    - name: subjects
      value: '${ def slug: ascii_downcase | gsub("[^a-z0-9-]"; "-"); (.json.kind | split("|")) as $p | ((.json.group // "") | split("~")) as $g | (if .json.subjectKind == "Group" and ($g | length) >= 3 then {kind: "Group", display: $g[0], names: ($g[1] | split(",")), slug: ("group-" + ($g[0] | slug))} elif .json.subjectKind == "Group" then {kind: "Group", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ("group-" + ((.json.subjectName // "") | slug))} else {kind: "User", display: (.json.subjectName // ""), names: [(.json.subjectName // "")], slug: ((.json.subjectName // "") | slug)} end) as $s | ("krateo-share-kind-" + $p[2] + "-" + $s.slug) as $n | [$s.names[] | {"apiGroup":"rbac.authorization.k8s.io","kind":$s.kind,"name":.}] }'
{{- end -}}
{{- define "share.ops" -}}
{{- $t := include "share.opsChosen" .ctx -}}
{{/* `live`: the reference is made from the read of the composition itself (share.readFirst with the same `live`), not from the RESTAction's answer. */}}
{{- if .live -}}{{- $t = replace (include "share.readItems" (dict "live" false)) (include "share.readItems" (dict "live" true)) $t -}}{{- end -}}
{{- if .fixed -}}
{{- $t = regexReplaceAll "(?m)^  fanOutPath: compositions\n" $t "" -}}
{{- $t = replace "(.json.compositions | split(\"|\"))" "(@@C@@ | split(\"|\"))" $t -}}
{{/* One composition: a refused level says so for this composition, in its own words (the Access page's sentence speaks of several). */}}
{{- $t = replace "key: app.settings.access-share.refused" "key: app.compositions.share.refused" $t -}}
{{- $t = replace "fallback: \"You can't give more than you hold. For one of these compositions you don't hold the level you chose. Choose a lower one, or pick other compositions.\"" "fallback: \"You can’t give more than you have. You don’t have the chosen level for this composition. Choose a lower one.\"" $t -}}
{{- if .inert -}}{{- $t = replace "when: '${ .json.scope != \"kind\" }'" "when: '${ false }'" $t -}}{{- end -}}
{{ $t }}
{{- else -}}
{{ $t }}
{{ include "share.opsKind" .ctx }}
{{- end -}}
{{- end -}}

{{/* THE KEYS OF AN OBJECT IN THE ORDER OF A LIST. A schema's `properties` is drawn in the order of its keys, but `tojson` sorts the keys of an object (gojq), so a schema built as an object comes out alphabetical.
     The text is therefore built from a LIST of [key, value] pairs, each written with tojson and joined by commas; braces are written \u007b and \u007d because a literal brace inside a jq string
     ends a ${ } expression early. dict: pairs = the pairs as jq text, separated by commas (a pair that is not offered is `empty`). Used by every form that needs its fields in a fixed order. */}}
{{- define "share.orderedObject" -}}
("\u007b" + ([ {{ .pairs }} ] | map((.[0] | tojson) + ":" + (.[1] | tojson)) | join(",")) + "\u007d")
{{- end -}}

{{/* The fields of the share form, in the order they are asked: Share with (when there is a choice), Name or Group, What to share, Blueprint or Compositions, What they can do. Jq variables $g, $lv, $klv and $kinds come from the form's expression. */}}
{{- define "share.formProps" -}}
(if $g.mode == "set" or $g.mode == "free" then ["subjectKind", { type: "string", title: "Share with", titleKey: "app.settings.access-share.subject-kind-title", enum: ["User", "Group"], default: "User", oneOf: [{ const: "User", title: "Person", titleKey: "app.settings.access-share.subject-kind-person" }, { const: "Group", title: "Group", titleKey: "app.settings.access-share.subject-kind-group" }] }] else empty end),
    ["subjectName", { type: "string", title: "Name", titleKey: "app.settings.access-share.subject-name-title", description: (if $g.mode == "free" then "The person's username, or the group's name. The name isn't checked: type it exactly as in your identity provider." elif $g.mode == "set" then "The person’s username on this platform, exactly as it is, capitals and dots included. The name isn’t checked. Several people need the same compositions? Share with a group instead: one grant covers them all." else "The person’s username on this platform, exactly as it is, capitals and dots included. The name isn’t checked." end), descriptionKey: (if $g.mode == "free" then "app.settings.access-share.free-group-hint" elif $g.mode == "set" then "app.settings.access-share.subject-name-description" else "app.settings.access-share.subject-name-person" end) }],
    (if $g.mode == "set" then ["group", { type: "string", title: "Group", titleKey: "app.settings.access-share.group-title", enum: [ $g.options[] | (.id + "~" + (.names | join(",")) + "~" + .label) ],
                          oneOf: [ $g.options[] | { const: (.id + "~" + (.names | join(",")) + "~" + .label), title: .label } ] }] else empty end),
    ["scope", { type: "string", title: "What to share", titleKey: "app.settings.access-share.scope-title", enum: ["chosen", "kind"], default: "chosen",
                          oneOf: [ { const: "chosen", title: "Chosen compositions", titleKey: "app.settings.access-share.scope-chosen" }, { const: "kind", title: "All compositions of one blueprint", titleKey: "app.settings.access-share.scope-kind" } ] }],
    ["kind", ({ type: "string", title: "Blueprint", titleKey: "app.settings.access-share.kind-title", enum: [ ($kinds)[] | .value ],
                          oneOf: [ ($kinds)[] | { const: .value, title: (.label + " · " + .description) } ] }
                        + (if ($kinds | length) == 0 then { description: "No blueprint has compositions you may list.", descriptionKey: "app.settings.access-share.kind-none" } else { description: "This includes compositions of this blueprint created later.", descriptionKey: "app.settings.access-share.kind-description" } end))],
    ["compositions", ({ type: "array", title: "Compositions", titleKey: "app.settings.access-share.compositions-title", minItems: 1,
                                  items: { type: "string", enum: [ (.options // [])[] | .value ], oneOf: [ (.options // [])[] | { const: .value, title: (.label + " · " + .description) } ] } }
                               + (if ((.options // []) | length) == 0 then { description: "No composition is visible to you, so there is nothing to share.", descriptionKey: "app.settings.access-share.none-left" } else { description: "Shared one by one: nothing else in the namespace becomes visible.", descriptionKey: "app.settings.access-share.compositions-description" } end))],
    ["kindRights", ({ type: "string", title: "What they can do", titleKey: "app.settings.access-share.rights-title", enum: $klv, default: "open",
                               oneOf: [ ({ const: "open", title: "Can open", titleKey: "app.settings.access-share.rights-open" }, { const: "change", title: "Can open and change", titleKey: "app.settings.access-share.rights-change" }, { const: "delete", title: "Can open, change and delete", titleKey: "app.settings.access-share.rights-delete" }) | select(.const as $c | $klv | index($c) != null) ] }
                             + (if ($klv | index("change")) == null then { description: "You can only give “Can open”: you don’t hold the right to change these compositions, and nobody can give more than they hold.", descriptionKey: "app.settings.access-share.locked-change" } elif ($klv | index("delete")) == null then { description: "“Can open, change and delete” isn’t offered: you don’t hold the right to delete these compositions, and nobody can give more than they hold.", descriptionKey: "app.settings.access-share.locked-delete" } else { description: "This grant lets them do what is chosen here on every composition of this blueprint in this namespace, and nothing else.", descriptionKey: "app.settings.access-share.rights-description-kind" } end))],
    ["rights", ({ type: "string", title: "What they can do", titleKey: "app.settings.access-share.rights-title", enum: $lv, default: "open",
                           oneOf: [ ({ const: "open", title: "Can open", titleKey: "app.settings.access-share.rights-open"{{ if .fixed }}, description: "They see it and read it.", descriptionKey: "app.compositions.share.level-open"{{ end }} }, { const: "change", title: "Can open and change", titleKey: "app.settings.access-share.rights-change"{{ if .fixed }}, description: "They open it, change its values and pause it.", descriptionKey: "app.compositions.share.level-change"{{ end }} }, { const: "delete", title: "Can open, change and delete", titleKey: "app.settings.access-share.rights-delete"{{ if .fixed }}, description: "They open it, change it and delete it.", descriptionKey: "app.compositions.share.level-delete"{{ end }} }) | select(.const as $c | $lv | index($c) != null) ] }
                             + (if ($lv | index("change")) == null then { description: "You can only give “Can open”: you don’t hold the right to change these compositions, and nobody can give more than they hold.", descriptionKey: "app.settings.access-share.locked-change" } elif ($lv | index("delete")) == null then { description: "“Can open, change and delete” isn’t offered: you don’t hold the right to delete these compositions, and nobody can give more than they hold.", descriptionKey: "app.settings.access-share.locked-delete" } else {{ if .fixed }}{}{{ else }}{ description: "This grant lets them do what is chosen here on the compositions picked above, and nothing else in the namespace.", descriptionKey: "app.settings.access-share.rights-description" }{{ end }} end))]
{{- end -}}
