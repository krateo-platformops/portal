{{/* WHICH ATTRIBUTE NAMES THE OBJECT A RECORD IS ABOUT (identity-lifecycle audit v0.15.0 and later, and every producer that moves to it).
     The object is `krateo.audit.object_ref.{resource,kind,api_group,name}`; the `k8s.resource.{resource,kind,group,name}` attributes are the
     deprecated spelling a producer still writes during its migration window, and the only one older producers write. So each of the four is
     the object_ref attribute when it holds something, else the k8s.resource one: a record of either shape (or of both) names its object, and a
     record with only object_ref (no server address, no k8s.resource) is still a record of a resource. The namespace is `k8s.namespace.name` in
     both shapes (there is no object_ref.namespace). A membership record (identity-lifecycle) is about its Kind (auditRes: `KeycloakUserGroupMembership`, not the plural and an API group that
     reads like a Keycloak group) and also carries `krateo.audit.membership.group`, the full group path (`/org/team`), from audit schema v0.19.0;
     an older record has none. Each define is one SQL expression, put where `LogAttributes['k8s.resource.<x>']` stood. */}}
{{- define "audit.attr.resource" -}}if(LogAttributes['krateo.audit.object_ref.resource'] != '', LogAttributes['krateo.audit.object_ref.resource'], LogAttributes['k8s.resource.resource']){{- end -}}
{{- define "audit.attr.kind" -}}if(LogAttributes['krateo.audit.object_ref.kind'] != '', LogAttributes['krateo.audit.object_ref.kind'], LogAttributes['k8s.resource.kind']){{- end -}}
{{- define "audit.attr.group" -}}if(LogAttributes['krateo.audit.object_ref.api_group'] != '', LogAttributes['krateo.audit.object_ref.api_group'], LogAttributes['k8s.resource.group']){{- end -}}
{{- define "audit.attr.name" -}}if(LogAttributes['krateo.audit.object_ref.name'] != '', LogAttributes['krateo.audit.object_ref.name'], LogAttributes['k8s.resource.name']){{- end -}}

{{/* Helpers shared by the /audit page (AUDIT-9, installer#415). Each jq define is ONE line, so it
     can be included inside a single-quoted `${ … }` expression; none of them uses a single quote. */}}

{{/* WHAT A FILTER MAY CONTAIN. These checks sit between a URL query param and the SQL string
     literal it lands in, so they ALLOW rather than strip: a value with any other character is
     refused and the stage makes no call (the obs.traces.valid rule). None of the classes admits a
     quote, a backslash, a space or a percent sign.
       namespace: a Kubernetes namespace name (RFC 1123 label, at most 63 characters). The same
                  check runs on every name the namespaces stage returns before it goes into SQL.
       user:      the class obs.traces.valid allows for a user (usernames, emails,
                  system:serviceaccount:…, OIDC subjects with + / =). @uri-encoded in the URL.
                  `(none)` selects the records written with NO user.name (rest-dynamic-controller
                  writes none); it is outside the class, so no real user can collide with it.
       outcome:   the audit library's three words (snowplow internal/support/audit Event.Outcome).
       traceId:   32 lowercase hex characters, as the exporter writes it.
     `num` reads a 64-bit integer either way ClickHouse writes it in FORMAT JSON: quoted (the
     server default, output_format_json_quote_64bit_integers=1) or as a bare number (the demo cluster,
     ClickHouse 26.8). */}}
{{- define "audit.valid" -}}
def num: if type == "number" then . elif type == "string" then (tonumber? // 0) else 0 end; def okNs: test("^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"); def okNsFilter: . == "" or okNs; def okUser: . == "" or . == "(none)" or test("^[A-Za-z0-9._@:+=/-]{1,256}$"); def okKind: . == "" or test("^[A-Za-z0-9.]{1,63}$"); def okName: . == "" or test("^[A-Za-z0-9._-]{1,253}$"); def okOutcome: . == "" or . == "success" or . == "failure" or . == "denied"; def okTraceId: test("^[0-9a-f]{32}$");
{{- end }}

{{/* WHICH ROWS THE CALLER MAY SEE, from the two apiserver stages every audit RESTAction runs
     (see restaction.audit-records.yaml for why each one asks what it asks):
       all: the caller may list the audit trail (auditrecords.audit.krateo.io) in EVERY namespace,
            a grant only a ClusterRoleBinding can make, so no namespace predicate is applied and
            records of deleted namespaces, or with none, are shown;
       acc: otherwise, the namespaces where the caller may list the audit trail, each checked as
            a namespace name again before it goes into SQL. Empty means no call at all.
     Evaluated against the resolve dict. */}}
{{- define "audit.access" -}}
{all: (.allNamespaces == true), acc: ([ (.namespaces // []) | if type == "array" then .[] else empty end | strings | select(okNs) ] | unique)}
{{- end }}

{{/* The route a filter chip opens: the current filters with one changed. `projects` is the shell
     scope and rides every route, as on the other pages. */}}
{{- define "audit.route" -}}
def auditRoute($over): ({range: ((.range // "24h") | tostring), auditNamespace: ((.auditNamespace // "") | tostring), auditOutcome: ((.auditOutcome // "") | tostring), auditUser: ((.auditUser // "") | tostring), auditKind: ((.auditKind // "") | tostring), auditName: ((.auditName // "") | tostring), projects: ((.projects // "") | tostring)} + $over) as $q | ["range", "auditNamespace", "auditOutcome", "auditUser", "auditKind", "auditName", "projects"] | map(select($q[.] != "") | . + "=" + ($q[.] | @uri)) | "/audit?" + join("&");
{{- end }}

{{/* The window a ?range selects: 1h, 24h (the default; anything else is 24h too), 7d, 30d. No
     unbounded choice: the trail keeps 365 days, and one screen does not need them. */}}
{{- define "audit.window" -}}
(if .r == "1h" then "1%20HOUR" elif .r == "7d" then "7%20DAY" elif .r == "30d" then "30%20DAY" else "24%20HOUR" end) as $iv
{{- end }}

{{/* SQL TEXT IS ENCODED HERE, AT RENDER TIME, so every %XX in a stage path is a STRING LITERAL of
     the path program. snowplow (internal/pathtemplate, snowplow#1123) sends literals as written and
     escapes every spliced value once, `%` included, so a fragment built at request time would be
     encoded twice — the portal 1.8.99 Traces bug. Go's QueryEscape writes a space as `+`, which
     a query string reads as a space but ClickHouse's own encoding test (no bare `+`) would not, so
     it becomes %20; a literal `+` was already %2B. The output holds only unreserved characters and
     %XX: no quote can close the jq string or the YAML scalar around it. */}}
{{- define "audit.enc" -}}
{{- . | urlquery | replace "+" "%20" -}}
{{- end }}

{{/* The scope identity-lifecycle writes its audit records under (its internal/auditing Scope). Its
     records are cluster-scoped identity events: `deactivate.user` and `session.logout` carry no
     k8s.namespace.name (they are writes to the identity provider), `revoke.binding` has one. */}}
{{- define "audit.scope.identity" -}}
github.com/krateo-platformops/identity-lifecycle/audit
{{- end }}

{{/* The scope access-review writes its audit records under (its internal/auditing Scope; writer class
     controller, the actor its ServiceAccount, written as user.name). It writes the revocations a review
     campaign makes (`revoke.binding`: a RoleBinding or ClusterRoleBinding, the person losing access in
     krateo.audit.affected_user.name, the campaign as its cause) and the snapshot / evidence ConfigMap
     writes. A ClusterRoleBinding has no namespace, so `revoke.binding` on one carries no
     k8s.namespace.name. */}}
{{- define "audit.scope.accessreview" -}}
github.com/krateo-platformops/access-review/audit
{{- end }}

{{/* The scope authn writes its request-writer records under (its internal/auditlog ScopeRequest): the sign-ins
     (`authn.login.<strategy>`), the step-up (`authn.stepup.oidc`) and the delegations (`authn.delegate`,
     `authn.delegate.credential`). The object is the credential Secret in the platform's namespace
     (k8s.namespace.name set, resource secrets); a request refused before any Secret is known (name_missing)
     names no namespace. authn writes `outcome` and `krateo.audit.outcome` both (audit v0.20.0, legacy keys),
     and the page reads `outcome`. */}}
{{- define "audit.scope.authn" -}}
github.com/krateo-platformops/authn/audit
{{- end }}

{{/* The scopes whose records show their krateo.action as the Action (the HTTP method would misname
     what they did): identity-lifecycle, access-review and authn. Used by auditAction and the search CASE.
     authn's sign-in and step-up actions are shown as the words "Sign-in" and "Step-up" (auditAction);
     the raw name stays in the drawer and in the search. */}}
{{- define "audit.scopes.verbatim" -}}
'{{ include "audit.scope.identity" . }}', '{{ include "audit.scope.accessreview" . }}', '{{ include "audit.scope.authn" . }}'
{{- end }}

{{/* The scopes whose records may legitimately carry NO namespace, as a JSON array (one source for the
     SQL list below and for `conforming`'s jq): identity-lifecycle, whose `deactivate.user` and
     `session.logout` are writes to the identity provider, not to a namespaced object; and
     access-review, whose `revoke.binding` of a ClusterRoleBinding is cluster-scoped; and authn, whose request
     refused before any credential Secret is known (name_missing) names no object. */}}
{{- define "audit.scopes.namespaceOptional" -}}
{{- list (include "audit.scope.identity" .) (include "audit.scope.accessreview" .) (include "audit.scope.authn" .) | toJson -}}
{{- end }}

{{/* The same list as SQL string literals. */}}
{{- define "audit.scopes.namespaceOptional.sql" -}}
{{- $q := list -}}{{- range (include "audit.scopes.namespaceOptional" . | fromJsonArray) -}}{{- $q = append $q (printf "'%s'" .) -}}{{- end -}}
{{- join ", " $q -}}
{{- end }}

{{/* rest-dynamic-controller's scope, in the two spellings found in krateo_audit: the bare
     `rest-dynamic-controller/audit` (the older cluster) and `github.com/krateo-platformops/rest-dynamic-controller/audit`
     (demo, 123 rows in 30 days, which the page did not match before). One list, so every rule that names it
     (the population, `kept`, the user.name exception here and in `conforming`) reads both. */}}
{{- define "audit.scopes.rdc" -}}
'rest-dynamic-controller/audit', 'github.com/krateo-platformops/rest-dynamic-controller/audit'
{{- end }}

{{/* THE ALLOWLIST OF SCOPES THAT WRITE AUDIT RECORDS into krateo_audit, ONE definition used by the
     population and by the `kept` subquery. The table also holds the agent gateway's access log
     (ScopeName `request`) and test rows; neither is an audit record and neither may appear, which
     is why this is a list of names and never "everything but". A scope joins it only when its
     writer follows the audit library's schema (snowplow, rest-dynamic-controller, identity-lifecycle, access-review; authn's only in part, below). */}}
{{- define "audit.scopes" -}}
'github.com/krateo-platformops/snowplow/audit', {{ include "audit.scopes.rdc" . }}, '{{ include "audit.scope.identity" . }}', '{{ include "audit.scope.accessreview" . }}'
{{- end }}

{{/* authn's scope is NOT in the list above: it holds more than the people's sign-ins. Only these of its krateo.action values are in the
     population: the sign-ins of people (`authn.login.oidc`, `.basic`, `.ldap`, `.oauth`) and the step-up (`authn.stepup.oidc`). Left out on
     purpose, because they would bury the people: `authn.login.serviceaccount` (services sign in often and would read as "Sign-in"),
     `authn.delegate` and `authn.delegate.credential`, `authn.username.check`, `token.exchange` and `grant.exchange`. One definition, used
     by the population and by `kept`. */}}
{{- define "audit.authn.actions" -}}
'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'
{{- end }}

{{/* The rows of the audit population as a SQL condition: a scope of audit.scopes, or authn's records of audit.authn.actions. */}}
{{- define "audit.scopes.where" -}}
(ScopeName IN ({{ include "audit.scopes" . }}) OR (ScopeName = '{{ include "audit.scope.authn" . }}' AND LogAttributes['krateo.action'] IN ({{ include "audit.authn.actions" . }})))
{{- end }}

{{/* The audit population: the scopes in audit.scopes. Ends where the window is spliced in. */}}
{{- define "audit.sql.population" -}}
{{- include "audit.enc" (printf "%s AND Timestamp > now() - INTERVAL " (include "audit.scopes.where" .)) -}}
{{- end }}

{{/* A preview (dry run): the key the shared audit library writes from v0.4.0, or the krateo.action
     suffix snowplow writes today (`call.dryRun`, `restaction.dryRun`). */}}
{{- define "audit.sql.dryRun" -}}
(LogAttributes['krateo.audit.dry_run'] = 'true' OR endsWith(LogAttributes['krateo.action'], '.dryRun'))
{{- end }}

{{/* Whether the record's trace was kept: its TraceId is in otel_traces, which keeps 7 days. The
     inner set is the audit trail's own trace ids for those 7 days, so the lookup is bounded by the
     trail, not by every trace. TraceId is a LogRecord field, not an attribute. */}}
{{- define "audit.sql.kept" -}}
(TraceId != '' AND TraceId IN (SELECT TraceId FROM otel_traces WHERE Timestamp > now() - INTERVAL 7 DAY AND TraceId IN (SELECT TraceId FROM krateo_audit WHERE {{ include "audit.scopes.where" . }} AND Timestamp > now() - INTERVAL 7 DAY AND TraceId != '')))
{{- end }}

{{/* A record this page cannot fully read: no user.name, no namespace, no target (a resource, a
     kind or a server address) or an outcome outside the library's three words. It is still shown,
     with "—" where a field is missing; the count goes in the note. The table's own classification
     (`conforming` in restaction.audit-records.yaml) is the same rule, and the note compares the two.
     A missing user.name is a gap only on a snowplow record, which always has a caller. A
     rest-dynamic-controller record has none — a controller writing to an external system acts for
     no person — so its blank user is expected and not counted (installer#415, 2026-11-09).
     A missing NAMESPACE is expected on an identity-lifecycle record in the same way: `deactivate.user`
     and `session.logout` are writes to the identity provider, cluster-scoped, so they carry none. The same
     holds for an access-review `revoke.binding` of a ClusterRoleBinding (no namespace by design). Its
     user.name is the controller's ServiceAccount, always written, so a blank one is still a gap. */}}
{{- define "audit.sql.unread" -}}
((LogAttributes['user.name'] = '' AND ScopeName NOT IN ({{ include "audit.scopes.rdc" . }})) OR (LogAttributes['k8s.namespace.name'] = '' AND ScopeName NOT IN ({{ include "audit.scopes.namespaceOptional.sql" . }})) OR ({{ include "audit.attr.resource" . }} = '' AND {{ include "audit.attr.kind" . }} = '' AND LogAttributes['server.address'] = '') OR LogAttributes['outcome'] NOT IN ('success', 'failure', 'denied'))
{{- end }}

{{/* The predicates request input adds, after the window, as jq bound to variables: the access
     predicate ($acc) and the three chip filters ($nsC, $usrC, $ocC). Each is an `if` whose branches
     are literals, so snowplow sends them as written; the only spliced values are the checked
     namespace, user (@uri-encoded) and outcome, and the namespace list, which is @uri-encoded here. */}}
{{- define "audit.sql.filters" -}}
([39] | implode) as $q | (if .all then "" else "{{ include "audit.enc" " AND LogAttributes['k8s.namespace.name'] IN (" }}" + (.acc | map($q + . + $q) | join(", ") | @uri) + "%29" end) as $acc | (if .ns == "" then "" else "{{ include "audit.enc" " AND LogAttributes['k8s.namespace.name'] = '" }}" + .ns + "%27" end) as $nsC | (if .usr == "" then "" elif .usr == "(none)" then "{{ include "audit.enc" " AND LogAttributes['user.name'] = ''" }}" else "{{ include "audit.enc" " AND LogAttributes['user.name'] = '" }}" + (.usr | @uri) + "%27" end) as $usrC | (if .oc == "" then "" else "{{ include "audit.enc" " AND LogAttributes['outcome'] = '" }}" + .oc + "%27" end) as $ocC | (if .kd == "" then "" else "{{ include "audit.enc" (printf " AND (lower(%s) = lower('" (include "audit.attr.kind" .)) }}" + (.kd | @uri) + "{{ include "audit.enc" (printf "') OR lower(%s) = lower('" (include "audit.attr.resource" .)) }}" + (.kd | @uri) + "{{ include "audit.enc" "'))" }}" end) as $kdC | (if .nm == "" then "" else "{{ include "audit.enc" (printf " AND %s = '" (include "audit.attr.name" .)) }}" + (.nm | @uri) + "%27" end) as $nmC
{{- end }}

{{/* Display formats. A record time is epoch milliseconds, shown in UTC to the second. Action comes
     from the HTTP method and is never guessed: POST Create, PATCH/PUT Update, DELETE Delete, no
     method "—", any other method verbatim. An export (krateo.action `export`, snowplow
     internal/support/audit Event.Action) is a read sent as GET or POST, so it is named for what it
     is before the method is read, or a POST export would show as Create. An identity-lifecycle
     record, and an access-review one, shows its krateo.action as written (`deactivate.user`, `session.logout`, `revoke.binding`):
     the audit library says krateo.action is "not the verb", and the method of its identity-provider
     writes (a POST for a logout, a PUT for a disable) would read "Create" and "Update" for what is an
     offboarding step. Its target is the user the action was done to (krateo.audit.affected_user.name),
     then the object it deleted, and a write to the identity provider names that host as `on <host>`.
     Resource is the plural (k8s.resource.resource), or the Kind where a producer writes only that
     (rest-dynamic-controller), then its API group — `core` for a plural with no group, as kubectl
     says it. A Table cell has one colour, so the group cannot be grey beside a plain plural; it
     follows a middle dot instead. A `rest.write` record names the external host it wrote to. */}}
{{- define "audit.format" -}}
def auditIso: (tonumber? // 0) as $ms | (($ms / 1000) | floor | todate); def auditUtc: (tonumber? // 0) as $ms | (($ms / 1000) | floor | todate) as $iso | $iso[0:10] + " " + $iso[11:19]; def auditAction: if .scope == "{{ include "audit.scope.authn" . }}" and (.action | startswith("authn.login.")) then "Sign-in" elif .scope == "{{ include "audit.scope.authn" . }}" and .action == "authn.stepup.oidc" then "Step-up" elif (.scope == "{{ include "audit.scope.identity" . }}" or .scope == "{{ include "audit.scope.accessreview" . }}" or .scope == "{{ include "audit.scope.authn" . }}") and .action != "" then .action elif .action == "export" then "Export" elif .method == "POST" then "Create" elif .method == "PATCH" or .method == "PUT" then "Update" elif .method == "DELETE" then "Delete" elif .method == "" then "—" else .method end; def auditRes: ((.scope == "{{ include "audit.scope.identity" . }}" and .kind != "" and .server == "") as $obj | (if $obj then .kind elif .resource != "" then .resource else .kind end) as $r | (if $obj or $r == "" then "" elif .group != "" then .group elif .resource != "" then "core" else "" end) as $g | (if (.action == "rest.write" or .scope == "{{ include "audit.scope.identity" . }}") and .server != "" then .server else "" end) as $s | ([ $r, $g ] | map(select(. != "")) | join(" · ")) as $rg | { base: $rg, server: $s, text: (if $rg == "" and $s == "" then "—" elif $s == "" then $rg elif $rg == "" then "on " + $s else $rg + ", on " + $s end) }); def auditActionKey: ({"Export": "app.audit.action.export", "Create": "app.audit.action.create", "Update": "app.audit.action.update", "Delete": "app.audit.action.delete"}[auditAction]) // ""; def auditResource: auditRes.text; def auditResKey: auditRes as $x | if $x.server == "" then "" elif $x.base == "" then "app.audit.table.on-server" else "app.audit.table.resource-on-server" end; def auditResParams: auditRes as $x | {server: $x.server} + (if $x.base == "" then {} else {resource: $x.base} end); def auditTarget: (.affected // "") as $a | if $a != "" and .name != "" then $a + " · " + .name elif $a != "" then $a else .name end; def auditOutcomeKey: ({"success": "app.audit.table.outcome-success", "failure": "app.audit.table.outcome-failure", "denied": "app.audit.table.outcome-denied"}[.outcome]) // ""; def auditOutcomeParams: {suffix: (if .code == "" then "" else " · " + .code end)}; def auditOutcomeTag: (if .outcome == "" then "—" else .outcome end) as $w | {label: ($w + (if .code == "" then "" else " · " + .code end)), color: (if .outcome == "failure" then "red" elif .outcome == "denied" then "orange" else "gray" end)}; def auditTrace: if .kept and (.untraced | not) then "Trace linked" else "No trace" end; def auditTraceKey: if .kept and (.untraced | not) then "app.audit.table.trace-linked" else "app.audit.table.trace-none" end; def dash: if . == "" then "—" else . end;
{{- end }}

{{/* THE TWO STAGES THAT DECIDE WHICH ROWS THE CALLER MAY SEE, shared by every audit RESTAction
     (restaction.audit-records.yaml says why). Both ask ONE explicit grant, `list` on
     auditrecords.audit.krateo.io — the platform's own audit-trail kind — so reading a namespace's
     audit records is something an administrator grants on purpose, with a namespaced Role, and not
     a side effect of any other permission. Both run on snowplow's ServiceAccount and are narrowed
     per item by the CALLER's RBAC (userAccessFilter, resolvers/restactions/api/refilter.go
     applyUserAccessFilterOnPig), and both fail CLOSED: an error or a missing identity leaves the
     list empty and `allNamespaces` false. snowplow refuses a request whose extras name a stage or
     an errorKey (#1116, resolvers/restactions/api/reserved_extras.go), so `?namespaces=` or
     `?allNamespaces=true` cannot stand in for a stage that failed. */}}
{{- define "audit.accessStages" -}}
- name: namespaces
  path: /api/v1/namespaces
  verb: GET
  headers:
    - 'Accept: application/json'
  userAccessFilter:
    verb: list
    group: audit.krateo.io
    resource: auditrecords
    namespaceFrom: .metadata.name
  filter: "[.namespaces.items[]? | .metadata.name]"
  continueOnError: true
  errorKey: namespacesError
{{- /* The same grant asked at cluster scope. RBAC matches resource strings, so both checks hold
       whether or not the AuditRecord CRD is served. No dependsOn: neither stage reads another. */}}
- name: allNamespaces
  path: /api/v1/namespaces/{{ .Values.namespace }}
  verb: GET
  headers:
    - 'Accept: application/json'
  userAccessFilter:
    verb: list
    group: audit.krateo.io
    resource: auditrecords
    namespaceFrom: .metadata.namespace
  filter: '((.allNamespaces // {}) | (.metadata.name // "")) != ""'
  continueOnError: true
  errorKey: allNamespacesError
{{- end }}

{{/* The request input every audit query reads, checked, joined with the caller's access. Yields
     nothing — so the ClickHouse stage makes NO call — when a filter holds a character outside its
     class or the caller may see no namespace. */}}
{{- define "audit.iterator" -}}
{{ include "audit.valid" . }} [ ({r: ((.range // "24h") | tostring), ns: ((.auditNamespace // "") | tostring), usr: ((.auditUser // "") | tostring), oc: ((.auditOutcome // "") | tostring), kd: ((.auditKind // "") | tostring), nm: ((.auditName // "") | tostring)} + ({{ include "audit.access" . }})) | select((.ns | okNsFilter) and (.usr | okUser) and (.oc | okOutcome) and (.kd | okKind) and (.nm | okName) and (.all or (.acc | length) > 0)) ]
{{- end }}

{{/* What a range is called in a sentence. */}}
{{- define "audit.rangeLabel" -}}
def rangeLabel: if . == "1h" then "the last hour" elif . == "7d" then "the last 7 days" elif . == "30d" then "the last 30 days" else "the last 24 hours" end;
{{- end }}

{{/* The namespace the observability chart installs its pages into, where the trace page's root
     (`page-trace-detail`) lives. It goes into an apiserver path, so anything but a namespace name
     fails the render. */}}
{{- define "audit.traceNamespace" -}}
{{- $n := .Values.traceNamespace | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $n) -}}
{{- fail (printf "traceNamespace %q: must be a namespace name (the observability page chart's `namespace`)" $n) -}}
{{- end -}}
{{- $n -}}
{{- end }}
