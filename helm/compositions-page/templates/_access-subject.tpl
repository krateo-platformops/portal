{{/* COPIED FROM helm/settings-page/templates/_access-subject.tpl so this chart can include the access defines (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* WHO A GRANT IS FOR, IN AN OBJECT'S NAME, LABEL AND ANNOTATIONS. ONE DEFINITION, used wherever access is given, changed or taken away and by every list that reads grants: the Access
     page's grants, the shares (both doors), the grants of the groups page and the grant count of the Users table. The same bytes in the compositions page and in the groups page
     (scripts/test-copied-helpers.py).

     THE NAME OF AN OBJECT is never evidence of whom it is for: the SUBJECTS of its RoleBinding are. Names only have to be valid and to be different for different grants:
       accessGrantName($kind; $name)        the Role and the RoleBinding of a grant, in the namespace of the grant:    krateo-grant-<user|group>-<readable part>-<16 digits>
       accessShareName($who; $plural; $c)   the Role and the RoleBinding of a share (`$who` = accessChosen, `$c` = the composition, null for every composition of the kind):
                                                                                                                       krateo-sharing-<user|group>-<readable part>-<16 digits>
     The 16 hex digits are of the sha256 of EVERYTHING the grant is for (kind, whole name; for a share every name it is written for, sorted, the plural and the composition), as JSON, so no two
     parts run into each other. The id of an entry in the list of groups is not among them: an entry and a typed group have one share only when their names are the same.
     The name has at most 63 characters, lower case letters, digits and "-", a letter or a digit at both ends, for every user and group name. The prefixes are of their own: an object that was
     named by the earlier rule begins with krateo-access- or krateo-share-, so an earlier object never stands on the name a new grant needs.
       accessSubject($kind; $name)          the label krateo.io/subject, valid for every name. A name that is already valid stands as it is (a group with "group-" before it); any other one is
                                            made valid and ends in eight hex digits. It is for a person who selects objects by hand; no page decides by it.
       accessChosen($json)                  the person or group chosen in the share form: {kind, display, names, label, slug}. A group of the platform's list is the JSON text of {id, names, label}.
       accessNamesText / accessNamesOf      the annotation krateo.io/subject-names: a JSON list. accessNamesOf($text; $display) reads it, and the earlier form (names joined by commas) only
                                            where it is certain: one name. Else null, and nothing is written from it.
       accessGrantOf($kind; $u)             is this RoleBinding (`subject` = its label, `subjects` = its own subjects) a grant of $u? Its own subjects decide, by the exact name and kind ($kind
                                            null: a user or a group of that name). The label speaks only for a binding without subjects, which gives nobody anything, and only with $kind null.
     The full name stands in the annotation krateo.io/subject-name, and in the RoleBinding's subjects.
     `sha256` is a snowplow jq builtin (1.12.87). Free of single quotes, and of literal braces inside jq strings (those end a jq expression in a widget early).
     access.subjectDefs is the definitions; access.subjectDefsLine the same on one line, for a quoted YAML scalar. */}}
{{- define "access.subjectDefs" -}}
def accessTrim: gsub("^-+|-+$"; "");
def accessSlug($n): tostring | ascii_downcase | gsub("[^a-z0-9]+"; "-") | accessTrim | .[0:$n] | accessTrim;
def accessSubject($kind; $name): ((if $kind == "Group" then "group-" else "" end) + ($name | tostring)) as $t
  | if ($t | length) <= 63 and ($t | test("^[a-z0-9]([a-z0-9-]*[a-z0-9])?$"))
       and (($t | split("-") | last | (length == 8 and test("^[0-9a-f]+$"))) | not)
       and (($kind != "Group" and ($t | startswith("group-"))) | not)
    then $t
    else ([ ($t | accessSlug(54)), ([$kind, $name] | tojson | sha256 | .[0:8]) ] | map(select(. != "")) | join("-")) end;
def accessObjectName($prefix; $kind; $name; $key):
  [ $prefix, (if $kind == "Group" then "group" else "user" end), ($name | accessSlug(17)), ($key | tojson | sha256 | .[0:16]) ] | map(select(. != "")) | join("-");
def accessGrantName($kind; $name): accessObjectName("krateo-grant"; $kind; $name; ["grant", (if $kind == "Group" then "Group" else "User" end), $name]);
def accessShareName($who; $plural; $c): accessObjectName("krateo-sharing"; $who.kind; $who.display; ["share", $who.kind, ($who.names | unique), $plural, $c]);
def accessChosen($json): (if $json.subjectKind == "Group" then (try (($json.group // "") | fromjson | .names |= (if type == "string" then [.] else . end) | select((.names | type) == "array" and (.names | length) > 0)) catch null) else null end) as $g
  | (if $g != null then {kind: "Group", display: ($g.id | tostring), names: [ $g.names[] | tostring ], label: (($g.label // $g.id) | tostring)}
     else {kind: (if $json.subjectKind == "Group" then "Group" else "User" end), display: ($json.subjectName // ""), names: [($json.subjectName // "")], label: ($json.subjectName // "")} end)
  | . + {slug: accessSubject(.kind; .display)};
def accessNamesText: tojson;
def accessNamesOf($text; $display): if ($text // "") == "" or $text == $display then [$display]
  elif ($text | startswith("[")) then (try ($text | fromjson | select(type == "array" and length > 0 and all(.[]; type == "string"))) catch null)
  elif ($text | contains(",")) then null else [$text] end;
def accessGrantOf($kind; $u): (.subject // "") as $label
  | if ((.subjects // []) | length) > 0 then any(.subjects[]; .name == $u and ($kind == null or .kind == $kind))
    else $kind == null and $label != "" and (([ ($u | ascii_downcase | gsub("[^a-z0-9-]"; "-")), accessSubject("User"; $u), accessSubject("Group"; $u) ] | index($label)) != null) end;
{{- end -}}
{{- define "access.subjectDefsLine" -}}
{{- regexReplaceAll "\\s*\n\\s*" (include "access.subjectDefs" .) " " | trim -}}
{{- end -}}

{{/* WHAT IS ALREADY THERE, READ AS THE BUTTON IS PRESSED (frontend `readFirst`), so that one person or group has one grant of a thing and a refusal can say WHOSE the thing in the way is.
     dict: ctx, name, of ("grant" | "share"). Plain reads, as the caller; no step writes. EVERY RoleBinding of the namespace is read, not only the portal's: any of them can point to a Role.
     extras: namespaces, subjectKind, subjectName; for a share also subjectNames and picks = [{ns, plural, composition}] (composition "" = every one of the kind).
     Answers {known, denied, held, taken, left}:
       known    both reads answered in every namespace; denied = the ones that did not were refused (403)
       held     what this person or group has already, whatever it is called: {name, ns, composition, bound}; bound false = a Role whose RoleBinding was never written
       taken    an object on the very name this write needs, or a binding to the Role of that name, that is NOT this person's or group's: {name, ns, holder}
       left     (grant) the Role of that name that no RoleBinding of the namespace points to: {name, ns}
     A SHARE IS held ONLY WHEN IT IS FOR THE SAME SET OF NAMES. One that is for some of them, or for more, is another share: it is left alone, and the new one is written beside it, because
     stopping it would take access from people the new one does not name. */}}
{{- define "access.heldRead" -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ .name }}
  namespace: {{ .ctx.Values.namespace }}
spec:
  api:
  - name: bound
    dependsOn:
      name: ""
      iterator: '[ (.namespaces // [])[] | select(. != "") ] | unique | map({ns: .})'
    path: ${ "/apis/rbac.authorization.k8s.io/v1/namespaces/" + (.ns | @uri) + "/rolebindings" }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: boundError
    filter: '[ .bound.items[]? | {name: .metadata.name, ns: .metadata.namespace, managed: ((.metadata.labels // {})["krateo.io/managed-by"] == "portal-access"), role: (if .roleRef.kind == "Role" then .roleRef.name else "" end), subjects: [ (.subjects // [])[] | [.kind, .name] ]} ]'
  - name: roles
    dependsOn:
      name: ""
      iterator: '[ (.namespaces // [])[] | select(. != "") ] | unique | map({ns: .})'
    path: ${ "/apis/rbac.authorization.k8s.io/v1/namespaces/" + (.ns | @uri) + "/roles" }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: rolesError
    filter: '[ .roles.items[]? | ((.rules // [])[0] // {}) as $r | (.metadata.annotations // {}) as $a | {name: .metadata.name, ns: .metadata.namespace, shared: ((.metadata.labels // {})["krateo.io/shared-composition"] == "true"), plural: (($r.resources // [])[0] // ""), composition: (($r.resourceNames // [])[0] // ""), kind: ($a["krateo.io/subject-kind"] // "User"), display: ($a["krateo.io/subject-name"] // ""), names: ($a["krateo.io/subject-names"] // ""){{ if eq .of "grant" }}, rules: (.rules // []){{ end }}} ]'
  filter: |
    {{- include "access.subjectDefs" .ctx | nindent 4 }}
    def who: map(join(" ")) | join(", ");
    ([ (.bound // []) | flatten | .[] | objects ]) as $b | ([ (.roles // []) | flatten | .[] | objects ]) as $r
    | ([ .boundError, .rolesError ] | map(select(. != null and . != [] and . != "")) | flatten) as $errs
    | {known: (($errs | length) == 0), denied: (($errs | length) > 0 and all($errs[]; type == "object" and .code == 403))}
{{- if eq .of "grant" }}
      + ([.subjectKind, .subjectName] as $s | accessGrantName($s[0]; $s[1]) as $n
         | ([ $b[] | . + {mine: (.managed and any(.subjects[]; . == $s))} ]) as $b
         | {held: [ $b[] | select(.mine) | {name, ns, composition: "", bound: true} ],
            taken: [ $b[] | select((.name == $n or .role == $n) and (.mine | not)) | {name, ns, holder: (.subjects | who)} ],
            left: [ $r[] | . as $x | select(.name == $n and (any($b[]; .ns == $x.ns and .role == $n) | not)) | {name, ns} ],
            roles: [ $r[] | select(.name | startswith($n + "-")) | {name, ns, rules} ]})
{{- else }}
      + ({kind: .subjectKind, display: .subjectName, names: (.subjectNames // [])} as $s | ([ $s.names[] | [$s.kind, .] ] | unique) as $mine
         | ([ (.picks // [])[] | . + {name: accessShareName($s; .plural; (if .composition == "" then null else .composition end))} ]) as $want
         | ([ $r[] | select(.shared) | . as $x | ([ $b[] | select(.ns == $x.ns and .role == $x.name) ]) as $on
              | (if ($on | length) > 0 then [ $on[].subjects[] ] else [ (accessNamesOf($x.names; $x.display) // [])[] | [$x.kind, .] ] end | unique) as $subjects
              | . + {bound: (($on | length) > 0), subjects: $subjects, mine: ($subjects == $mine)} ]) as $shares
         | {held: [ $shares[] | . as $x | select(.mine and any($want[]; .ns == $x.ns and .plural == $x.plural and .composition == $x.composition)) | {name, ns, composition, bound} ],
            taken: ([ $want[] | . as $w | (($b[] | select(.ns == $w.ns and (.name == $w.name or .role == $w.name))), ($r[] | select(.ns == $w.ns and .name == $w.name) | . + {subjects: [[.kind, .display]]}))
                       | . as $o | select(any($shares[]; .mine and .ns == $o.ns and (.name == $o.name or .name == ($o.role // ""))) | not) | {name, ns, holder: (.subjects | who)} ] | unique),
            left: []})
{{- end }}
{{- end -}}
