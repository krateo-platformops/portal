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
{{/* THE OUTCOME is `krateo.audit.outcome`; `outcome` is its v0.3 name, which the library still dual-writes for
     every writer EXCEPT pam (audit v0.22.0 schema_gen.go:3573-3583, KeyLegacyOutcome NoDualWrite WriterPAM; legacy.go:26-47),
     so a pam-hop record has only the new key. Each is the canonical key when it holds something, else the legacy one. */}}
{{/* An `intent` has no outcome yet. One that is counted at all is one no result has settled (audit.sql.counted), so it reads `started`: the word of
     "Started, no result recorded", and a filter, a chip and a figure like any other outcome. `unknown` is the library's: the call was sent and no answer came. */}}
{{- /* A refused request, for emergency access (grant.deny) or for an account (accessrequest.decision, audit.attr.decision), is recorded with outcome success: the refusal was carried out, the request did not succeed. Both read `none`: a dash, counted in the total and under no outcome. */ -}}
{{- /* THE DECISION ON AN ACCOUNT REQUEST, `approved` or `rejected`: krateo.audit.decision (identity-lifecycle from 0.36.0), else what the body of an older record says; '' for any other
       record and for a wording not known here. The one place these texts stand: the action's name, the outcome and the drawer all read it. */ -}}
{{- define "audit.attr.decision" -}}if(LogAttributes['krateo.action'] != 'accessrequest.decision', '', if(LogAttributes['krateo.audit.decision'] != '', LogAttributes['krateo.audit.decision'], if(Body = 'access request approved', 'approved', if(Body = 'access request rejected', 'rejected', '')))){{- end -}}
{{- define "audit.attr.outcome.written" -}}if(LogAttributes['krateo.audit.record_phase'] = 'intent', 'started', if(LogAttributes['krateo.audit.outcome'] != '', LogAttributes['krateo.audit.outcome'], LogAttributes['outcome'])){{- end -}}
{{- define "audit.attr.outcome" -}}if(((ScopeName = '{{ include "audit.scope.breakglass" . }}' AND LogAttributes['krateo.action'] = 'grant.deny') OR (ScopeName = '{{ include "audit.scope.identity" . }}' AND {{ include "audit.attr.decision" . }} = 'rejected')) AND {{ include "audit.attr.outcome.written" . }} = 'success', 'none', {{ include "audit.attr.outcome.written" . }}){{- end -}}
{{- define "audit.attr.name" -}}if(LogAttributes['krateo.audit.object_ref.name'] != '', LogAttributes['krateo.audit.object_ref.name'], LogAttributes['k8s.resource.name']){{- end -}}
{{/* ONE CHANGE, TWO RECORDS (audit library with paired records; portal#1058). A change of a group of the identity provider is written as an `intent`
     (before the change, no outcome) and a `result` (after it) sharing one id, and one id can carry many records: deleting a group writes the deletion's
     intent (`group.delete`), one intent per person who loses it (`membership.leave`) and ONE result for the deletion. A record of a pair carries the id in
     `krateo.audit.request_id` and is absent on every other record; `krateo.audit.record_phase` is also written by break-glass records (request, open, close)
     so its VALUE decides: only `intent` is left out of the rows. THE NAME OF THE ID ATTRIBUTE IS THIS ONE LINE: change it here and every reader follows. */}}
{{- define "audit.attr.requestId" -}}LogAttributes['krateo.audit.request_id']{{- end -}}
{{- define "audit.attr.phase" -}}LogAttributes['krateo.audit.record_phase']{{- end -}}
{{/* The affected person: the provider's own unchanging id, else the name (a record with no id still tells one person from another). On every
     membership.* record, empty on group.*. */}}
{{- define "audit.attr.affectedKey" -}}if(LogAttributes['krateo.audit.affected_user.uid'] != '', LogAttributes['krateo.audit.affected_user.uid'], LogAttributes['krateo.audit.affected_user.name']){{- end -}}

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
def num: if type == "number" then . elif type == "string" then (tonumber? // 0) else 0 end; def okNs: test("^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"); def okNsFilter: . == "" or okNs; def okUser: . == "" or . == "(none)" or test("^[A-Za-z0-9._@:+=/-]{1,256}$"); def okKind: . == "" or test("^[A-Za-z0-9.]{1,63}$"); def okName: . == "" or test("^[A-Za-z0-9._-]{1,253}$"); def okOutcome: . == "" or . == "success" or . == "failure" or . == "denied" or . == "unknown" or . == "started"; def okTraceId: test("^[0-9a-f]{32}$");
{{- end }}

{{/* WHICH ROWS THE CALLER MAY SEE, from the two apiserver stages every audit RESTAction runs
     (see restaction.audit-records.yaml for why each one asks what it asks):
       all: the caller may list the audit trail (auditrecords.audit.krateo.io) in EVERY namespace,
            a grant only a ClusterRoleBinding can make, so no namespace predicate is applied and
            records of deleted namespaces, or with none, are shown;
       acc: otherwise, the namespaces where the caller may list the audit trail, each checked as
            a namespace name again before it goes into SQL. Empty means no call at all.
       since: for each of those, its start (Unix seconds), in the order of `acc`: the date in `auditNamespaceSince` if there is one, else
            metadata.creationTimestamp minus 5 seconds. A namespace with neither, or with a date that is not YYYY-MM-DDThh:mm:ssZ, is left out.
       unread: true when neither stage gave an answer that settles it: the caller may not list at cluster scope (all is not true) and a stage
            FAILED (an error that is not a 403 or a 404, which are the apiserver's own no) or never answered. NO ANSWER IS NOT A NO: where
            `all` is false and `acc` empty, a caller with `unread` false has been told no ("not shared with you"), one with `unread` true could
            not be asked ("could not be read"). Every reader that says "not shared" says it only for `unread` false.
     Evaluated against the resolve dict. */}}
{{- define "audit.access" -}}
def accessUnread($e): [ ($e // empty) | (if type == "array" then .[] else . end) | select(((type == "object") | not) or (((.code // 0) != 403) and ((.code // 0) != 404))) ] | length > 0; ({{ .Values.auditNamespaceSince | default dict | toJson | replace "'" "\\u0027" }} as $cfg | ([ (.namespaces // []) | if type == "array" then .[] else empty end | objects | select((.name | type) == "string" and (.name | okNs)) | ($cfg[.name] // null) as $c | (if $c != null then ($c | if type == "string" and test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$") then fromdateiso8601 else null end) elif ((.created // "") | type == "string" and test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")) then ((.created | fromdateiso8601) - 5) else null end) as $s | select($s != null and $s > 0) | {n: .name, s: ($s | floor)} ] | unique_by(.n)) as $l | {all: (.allNamespaces == true), acc: ($l | map(.n)), since: ($l | map(.s)), unread: ((.allNamespaces != true) and (accessUnread(.allNamespacesError) or accessUnread(.namespacesError) or (((.allNamespaces | type) != "boolean") and (.allNamespacesError == null)) or (((.namespaces | type) != "array") and (.namespacesError == null))))})
{{- end }}

{{/* The route a filter chip opens: the current filters with one changed. `projects` is the shell
     scope and rides every route, as on the other pages. */}}
{{- define "audit.route" -}}
def auditRoute($over): ({range: ((.range // "24h") | tostring), auditNamespace: ((.auditNamespace // "") | tostring), auditOutcome: ((.auditOutcome // "") | tostring), auditUser: ((.auditUser // "") | tostring), auditKind: ((.auditKind // "") | tostring), auditName: ((.auditName // "") | tostring), projects: ((.projects // "") | tostring)} + $over) as $q | ["range", "auditNamespace", "auditOutcome", "auditUser", "auditKind", "auditName", "projects"] | map(select($q[.] != "") | . + "=" + ($q[.] | @uri)) | "/audit?" + join("&");
{{- end }}

{{/* The window a ?range selects: 1h, 24h (the default; anything else is 24h too), 7d, 30d. No
     unbounded choice: the trail keeps 365 days, and one screen does not need them. */}}
{{- define "audit.window" -}}
(if .r == "1h" then "1%20HOUR" elif .r == "7d" then "7%20DAY" elif .r == "30d" then "30%20DAY" else "24%20HOUR" end) as $iv | {{ include "audit.sql.signinsText" . }} as $sg
{{- end }}

{{/* THE SIGN-IN CONDITION OF THE POPULATION AS A JQ STRING, `$sg` (it needs `$iv`, bound just before it). The default is audit.sql.idpShown, the provider's own sign-in left out
     when the platform's already shows it. With `.sg == "all"` (the button "All sign-in records", ?auditSignins=all) it is the condition `1 = 1`: both records are in the list, the
     figures and every read that shares the population (the export re-reads the table's own read). A reader whose input has no `sg` reads the default. */}}
{{- define "audit.sql.signinsText" -}}
{{- $parts := splitList "@IV@" (include "audit.sql.idpShown" .) -}}
{{- $out := list -}}{{- range $i, $part := $parts -}}{{- if $i -}}{{- $out = append $out "\" + $iv + \"" -}}{{- end -}}{{- $out = append $out (include "audit.enc" $part) -}}{{- end -}}
(if .sg == "all" then "{{ include "audit.enc" "1 = 1" }}" else "{{ join "" $out }}" end)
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

{{/* The scope the identity-lifecycle GROUP SERVICE writes under (audit v0.25.0, docs/schema.md "Where each writer's records land"): the changes a person
     makes to groups and their memberships, as intent/result pairs. It is a different scope from the controllers' `.../audit` above, which stays for the
     single records they write (access requests, memberships, retention). The only scope that pairs. */}}
{{- define "audit.scope.identityAction" -}}
github.com/krateo-platformops/identity-lifecycle/audit/action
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

{{/* The scope the identity provider's own events are written under (identity-lifecycle's idp writer): who signed in to which application, who
     signed out, and what changed on an account (a credential set or removed, a reset asked, an address changed or verified, a profile changed, an
     outside sign-in linked or removed, a setup link used). These records are the provider's, not a request to the platform: a person has no
     namespace and no object. A refused sign-in with an unknown name, or through an outside provider, has no person at all. */}}
{{- define "audit.scope.idp" -}}
github.com/krateo-platformops/identity-lifecycle/audit/idp
{{- end }}

{{/* The scope the privileged-access hop (agentgateway-policies cert-replay-hop) writes under (audit schema
     v0.22.0, schema_gen.go schemaPopulations: Writer pam, Who "pam-hop"). Its krateo.action is
     pam.request, pam.stream or pam.replay; a request that is not a Kubernetes object read (a stream, a
     replay) carries no namespace. To confirm against agentgateway-policies 0.8.25. */}}
{{- define "audit.scope.pam" -}}
github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit
{{- end }}

{{/* EMERGENCY ACCESS (break-glass). The record's user.name is the controller; the person who took the step is krateo.audit.acted_by.name. A step the platform took by itself (expiry, or ended early with acted_by.program) has no person; a step whose person is not known stays empty. */}}
{{- define "audit.scope.breakglass" -}}
github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit
{{- end }}
{{- define "audit.attr.actor" -}}multiIf(ScopeName != '{{ include "audit.scope.breakglass" . }}', LogAttributes['user.name'], LogAttributes['krateo.audit.acted_by.name'] != '', LogAttributes['krateo.audit.acted_by.name'], LogAttributes['krateo.audit.acted_by.program'] = 'true' OR LogAttributes['krateo.action'] = 'grant.expire', 'krateo:platform', 'krateo:unknown'){{- end -}}

{{/* The scopes whose records show their krateo.action as the Action (the HTTP method would misname
     what they did): identity-lifecycle, access-review and authn. Used by auditAction and the search CASE.
     authn's sign-in and step-up actions are shown as the words "Sign-in" and "Step-up" (auditAction);
     the raw name stays in the drawer and in the search. */}}
{{- define "audit.scopes.verbatim" -}}
'{{ include "audit.scope.identity" . }}', '{{ include "audit.scope.identityAction" . }}', '{{ include "audit.scope.accessreview" . }}', '{{ include "audit.scope.authn" . }}', '{{ include "audit.scope.pam" . }}', '{{ include "audit.scope.idp" . }}', '{{ include "audit.scope.breakglass" . }}'
{{- end }}

{{/* The scopes whose records may legitimately carry NO namespace, as a JSON array (one source for the
     SQL list below and for `conforming`'s jq): identity-lifecycle, whose `deactivate.user` and
     `session.logout` are writes to the identity provider, not to a namespaced object; and
     access-review, whose `revoke.binding` of a ClusterRoleBinding is cluster-scoped; and authn, whose request
     refused before any credential Secret is known (name_missing) names no object. */}}
{{/* A CLUSTER-SCOPED OBJECT HAS NO NAMESPACE (a ClusterRole, a ClusterRoleBinding, a CustomResourceDefinition, a Namespace), and a record of one is complete without. A writer that has the
     audit library's `krateo.audit.object_ref.scope` marks its record `cluster` or `namespaced`; a record without the key (every record of an older writer, and now and then one of a
     newer) does not say, and keeps the old rule: no namespace is a gap, and the drawer says that it isn't known whether a namespace belongs. A `namespaced` record without a namespace is a gap,
     and a record of a Namespace object itself, `cluster`, may carry a namespace: it is complete either way. Until the writers have the library the page reads as it did.
     THE KEY'S NAME AND ITS VALUE ARE THESE TWO LINES: change them here and every reader (the SQL of `unread`, the row's `scopekind`, `conforming` and `incomplete`) follows. */}}
{{- define "audit.attr.scopeKind" -}}LogAttributes['krateo.audit.object_ref.scope']{{- end -}}
{{- define "audit.attr.clusterScoped" -}}{{ include "audit.attr.scopeKind" . }} = 'cluster'{{- end -}}
{{- define "audit.scopes.namespaceOptional" -}}
{{- list (include "audit.scope.identity" .) (include "audit.scope.identityAction" .) (include "audit.scope.accessreview" .) (include "audit.scope.authn" .) (include "audit.scope.pam" .) (include "audit.scope.idp" .) (include "audit.scope.breakglass" .) | toJson -}}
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
'github.com/krateo-platformops/snowplow/audit', {{ include "audit.scopes.rdc" . }}, '{{ include "audit.scope.identity" . }}', '{{ include "audit.scope.identityAction" . }}', '{{ include "audit.scope.accessreview" . }}', '{{ include "audit.scope.pam" . }}', '{{ include "audit.scope.idp" . }}', '{{ include "audit.scope.breakglass" . }}'
{{- end }}

{{/* THE SCOPES THAT WRITE INTENT/RESULT PAIRS (a shared `krateo.audit.request_id`): identity-lifecycle's group and people services (`.../audit/action`) and its controllers (`.../audit`). The pairing lookups read these and nothing else. A scope joins this
     list only when its writer pairs its records; it must also be in audit.scopes. */}}
{{- define "audit.scopes.paired" -}}
'{{ include "audit.scope.identityAction" . }}', '{{ include "audit.scope.identity" . }}'
{{- end }}

{{/* WHAT NAMES ONE CHANGE. In the services' scope the id alone: the one `group.delete` result also settles the `membership.leave` intents beside it. In the controllers' scope the id AND the
     action: an expiry and the deletion that follows it share an id and are two changes, each with a result of its own. */}}
{{- define "audit.attr.changeId" -}}if(ScopeName = '{{ include "audit.scope.identity" . }}', concat({{ include "audit.attr.requestId" . }}, '|', LogAttributes['krateo.action']), {{ include "audit.attr.requestId" . }}){{- end -}}

{{/* THE LIBRARY'S SCOPES THIS PAGE DELIBERATELY DOES NOT READ, each with its reason. Nothing renders this define: the check in
     scripts/test-audit-page.py reads it, and fails when a scope of the audit library's `populations` (vendored in
     scripts/fixtures/audit-populations.v0.22.0.yaml) is in neither audit.scopes nor here, so a new library scope is decided, never missed.
     One `scope | reason` per line. */}}
{{- define "audit.scopes.excluded" -}}
github.com/krateo-platformops/authn/audit/controller | authn's background credential writes (renewal, step-up Secret sweep, startup backfill): system bookkeeping, not a person's action
github.com/krateo-platformops/observability/gateway-audit | the collector's gateway-audit projection, a different record shape (gateway writer), not read by this page yet
github.com/krateo-platformops/composition-dynamic-controller/audit | no writer on demo yet (zero rows ever); read once its first release is measured
github.com/krateo-platformops/audit | no rows on demo (oldest row 2026-11-05); the old v0.3.0 shape has no actor and would show the affected person as the actor, so it stays out for good
github.com/krateo-platformops/core-provider/audit | no writer on demo yet (zero rows ever); read once its first release is measured
github.com/krateo-platformops/oasgen-provider/audit | no writer on demo yet (zero rows ever); read once its first release is measured
request | the agent gateway's access log: rows written before the collector kept that log out of this table; they are access records, not audit records
{{- end }}

{{/* THE EXCLUDED SCOPES AS SQL: the names of audit.scopes.excluded (the text before ` | `), quoted, for `ScopeName NOT IN (...)`. The unknown-sources read (restaction.audit-unknown-sources) is the one reader: a scope in none of audit.scopes, the authn scope or this list is a source the page does not know. */}}
{{- define "audit.scopes.excluded.sql" -}}
{{- $q := list -}}{{- range (include "audit.scopes.excluded" . | splitList "\n") -}}{{- $n := (index (splitList " | " .) 0) | trim -}}{{- if $n -}}{{- $q = append $q (printf "'%s'" $n) -}}{{- end -}}{{- end -}}
{{- join ", " $q -}}
{{- end }}

{{/* WHICH RECORDS COUNT, once for every reader (portal#1058). A record counts unless it is an `intent`; an intent counts only as "started, no result
     recorded", and only for an id no `result` carries since the window began (a result is always written after its intent, so an intent inside the window has its
     result inside it too; the lookup is bounded by that time alone, never by a chip, a namespace or a user, so a filter can never make a finished change
     look unrecorded). `@IV@` is where the reader's own window is spliced in (audit.sql.population). An intent without an id is malformed and is shown.
     Of the intents of one unsettled id only the `group.*` one counts, so a deletion is ONE row (a person's intent is a line under it, in the detail);
     an id with no `group.*` intent (a lone join or leave) counts its own. Pairing is by id (audit.attr.changeId), never by time. A controller tries again under the same id, so one
     intent can have SEVERAL results (a failure per try, the success last): only the newest counts, so the change is one row with the outcome it ended with, in every figure and under every
     filter. The older ones are in the first list too, as `<change>|<nanoseconds>`, which no change's own name can equal. The subqueries read only records that carry
     an id, which almost none do. */}}
{{- define "audit.sql.links" -}}
{{- $idp := include "audit.scope.idp" . -}}
{{- $authn := include "audit.scope.authn" . -}}
{{- $paired := include "audit.scopes.paired" . -}}
{{- $oc := include "audit.attr.outcome" . -}}
{{- $h := "LogAttributes['krateo.audit.identity_provider.session_sha256']" -}}
{{- $c := "LogAttributes['krateo.audit.identity_provider.client_id']" -}}
{{- $r := "LogAttributes['krateo.audit.identity_provider.realm']" -}}
{{- $e := "LogAttributes['krateo.audit.source_event.id']" -}}
{{- $t := "toUnixTimestamp64Milli(Timestamp)" -}}
{{- $act := "LogAttributes['krateo.action']" -}}
{{- $authnActs := "'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'" -}}
(SELECT arrayConcat(a, arrayMap(x -> concat(x.1, '|', toString(x.2)), arrayFilter((x, i) -> s[i + 1].1 = x.1, s, arrayEnumerate(s)))), g, h FROM (SELECT groupArrayArray(res_ids) AS a, arraySort(arrayDistinct(groupArrayArray(res_at))) AS s, groupArrayArray(gint_ids) AS g, groupArrayArray(hidden) AS h FROM (SELECT hh, cc, groupArrayIf(rid, is_res) AS res_ids, groupArrayIf(tuple(rid, tns), is_res AND sc = '{{ include "audit.scope.identity" . }}') AS res_at, groupArrayIf(rid, is_gint) AS gint_ids, groupArrayIf(tuple(tms, rr, ee), is_idp) AS idps, groupArrayIf(tms, is_authn) AS atimes, arrayMap(i -> sipHash128(i.1, hh, cc, i.2, i.3), arrayFilter(i -> arrayExists(x -> x >= i.1 - 60000 AND x <= i.1 + 600000, atimes), idps)) AS hidden FROM (SELECT tms, tns, sc, hh, cc, rr, ee, rid, (sc = '{{ $idp }}' AND act = 'idp.signin' AND oc = 'success') AS is_idp, (sc = '{{ $authn }}' AND act IN ({{ $authnActs }}) AND oc = 'success') AS is_authn, (sc IN ({{ $paired }}) AND ph = 'result') AS is_res, (sc IN ({{ $paired }}) AND ph = 'intent' AND startsWith(act, 'group.')) AS is_gint FROM (SELECT {{ $t }} AS tms, toUnixTimestamp64Nano(Timestamp) AS tns, ScopeName AS sc, {{ $act }} AS act, {{ $oc }} AS oc, {{ $h }} AS hh, {{ $c }} AS cc, {{ $r }} AS rr, {{ $e }} AS ee, {{ include "audit.attr.changeId" . }} AS rid, {{ include "audit.attr.phase" . }} AS ph FROM krateo_audit WHERE Timestamp > now() - INTERVAL @IV@ - INTERVAL 1 MINUTE AND ((ScopeName IN ('{{ $idp }}', '{{ $authn }}') AND {{ $act }} IN ('idp.signin', {{ $authnActs }}) AND {{ $h }} != '' AND {{ $c }} != '') OR (ScopeName IN ({{ $paired }}) AND {{ include "audit.attr.requestId" . }} != '' AND Timestamp > now() - INTERVAL @IV@ AND ({{ include "audit.attr.phase" . }} = 'result' OR ({{ include "audit.attr.phase" . }} = 'intent' AND startsWith({{ $act }}, 'group.'))))))) GROUP BY hh, cc)))
{{- end }}
{{- define "audit.sql.counted" -}}
(ScopeName NOT IN ({{ include "audit.scopes.paired" . }}) OR {{ include "audit.attr.requestId" . }} = '' OR {{ include "audit.attr.phase" . }} NOT IN ('intent', 'result') OR (if({{ include "audit.attr.phase" . }} = 'intent', {{ include "audit.attr.changeId" . }}, concat({{ include "audit.attr.changeId" . }}, '|', toString(toUnixTimestamp64Nano(Timestamp)))) NOT IN (SELECT arrayJoin(tupleElement({{ include "audit.sql.links" . }}, 1))) AND ({{ include "audit.attr.phase" . }} = 'result' OR startsWith(LogAttributes['krateo.action'], 'group.') OR {{ include "audit.attr.requestId" . }} NOT IN (SELECT arrayJoin(tupleElement({{ include "audit.sql.links" . }}, 2))))))
{{- end }}

{{/* A REPEATED DELIVERY is the same id AND phase AND action AND affected person (or, for the identity provider's own records, the same realm AND event id AND action), and only that counts once (the same id and phase alone is not a
     repetition: a deletion has many intents). `audit.sql.dedupeKey` is a list of three keys for `LIMIT 1 BY`: that text for a record with an id (0, 0 after it), and for one without the row's own part and offset (so a record
     without an id is never merged with another, and costs one integer pair, not a text). `audit.sql.n` counts rows once each in an aggregate. */}}
{{- define "audit.sql.idKey" -}}
if({{ include "audit.attr.requestId" . }} != '', concat({{ include "audit.attr.requestId" . }}, '|', {{ include "audit.attr.phase" . }}, '|', LogAttributes['krateo.action'], '|', {{ include "audit.attr.affectedKey" . }}), if(LogAttributes['krateo.audit.source_event.id'] != '', concat('idp|', LogAttributes['krateo.audit.identity_provider.realm'], '|', LogAttributes['krateo.audit.source_event.id'], '|', LogAttributes['krateo.action']), ''))
{{- end }}
{{- define "audit.sql.dedupeKey" -}}
{{ include "audit.sql.idKey" . }}, if({{ include "audit.attr.requestId" . }} != '' OR LogAttributes['krateo.audit.source_event.id'] != '', 0, _part_index), if({{ include "audit.attr.requestId" . }} != '' OR LogAttributes['krateo.audit.source_event.id'] != '', 0, _part_offset)
{{- end }}
{{- define "audit.sql.n" -}}
(countIf({{ include "audit.attr.requestId" . }} = '' AND LogAttributes['krateo.audit.source_event.id'] = '') + uniqExactIf({{ include "audit.sql.idKey" . }}, {{ include "audit.attr.requestId" . }} != '' OR LogAttributes['krateo.audit.source_event.id'] != ''))
{{- end }}

{{/* authn's scope is NOT in the list above: it holds more than the people's sign-ins. Only these of its krateo.action values are in the
     population: the sign-ins of people (`authn.login.oidc`, `.basic`, `.ldap`, `.oauth`), the step-up (`authn.stepup.oidc`) and the use of a
     privileged access (`grant.exchange`). authn writes exactly one `grant.exchange` record per exchange: the person, their groups, the grant's
     name and UID, the approver on success, the outcome and, on a refusal, a reason from a closed list; no secret. It is rare, so it does not
     bury the people. A refusal of an unverified token may carry no user.name: its row then shows "—" and the reason, and it is not counted as
     a record the page cannot fully read. Left out on purpose, because they would bury the people or say nothing a person did:
     `authn.login.serviceaccount` (services sign in often and would read as "Sign-in"), `token.exchange` (every token swap),
     `authn.delegate` and `authn.delegate.credential`, and `authn.username.check`. One definition, used by the population and by `kept`. */}}
{{- define "audit.authn.actions" -}}
'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange'
{{- end }}

{{/* The rows of the audit population as a SQL condition: a scope of audit.scopes, or authn's records of audit.authn.actions. */}}
{{- define "audit.scopes.where" -}}
(ScopeName IN ({{ include "audit.scopes" . }}) OR (ScopeName = '{{ include "audit.scope.authn" . }}' AND LogAttributes['krateo.action'] IN ({{ include "audit.authn.actions" . }})))
{{- end }}

{{/* AN IDENTITY-PROVIDER SIGN-IN THAT THE PLATFORM'S OWN SIGN-IN ALREADY SHOWS is left out of the rows, and only that one. The provider writes
     `idp.signin` for the person's sign-in to an application and authn writes `authn.login.*` / `authn.stepup.oidc` when the platform accepts it: one act, two lines.
     An `idp.signin` is hidden ONLY when ALL of this holds, else it is shown:
       - it succeeded (a refused sign-in is never hidden, and neither is one whose outcome is not written);
       - an authn sign-in or step-up that ALSO succeeded carries the SAME session hash (krateo.audit.identity_provider.session_sha256) AND the SAME client_id,
         both non-empty (a key a record lacks reads as '' in ClickHouse, and '' = '' must never join two records);
       - that authn record is dated from one minute before the provider's to ten minutes after it.
     The window function finds it in one pass over the two kinds of record, ordered by time in milliseconds: each row looks one minute back and ten forward within its
     (hash, client) partition. The row is named by its time, hash, client, realm and the provider's event id, which cannot name another record. The read starts one minute
     before the reader's window so a record at its edge is judged as one inside it is. A record without a hash or a client is shown without being looked up. Whether an export
     keeps these lines is not decided here: an export re-reads the table's own read. */}}
{{- define "audit.sql.idpShown" -}}
(ScopeName != '{{ include "audit.scope.idp" . }}' OR LogAttributes['krateo.action'] != 'idp.signin' OR {{ include "audit.attr.outcome" . }} != 'success' OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = '' OR LogAttributes['krateo.audit.identity_provider.client_id'] = '' OR sipHash128(toUnixTimestamp64Milli(Timestamp), LogAttributes['krateo.audit.identity_provider.session_sha256'], LogAttributes['krateo.audit.identity_provider.client_id'], LogAttributes['krateo.audit.identity_provider.realm'], LogAttributes['krateo.audit.source_event.id']) NOT IN (SELECT arrayJoin(tupleElement({{ include "audit.sql.links" . }}, 3))))
{{- end }}

{{/* The audit population: the rows of audit.scopes.where. Ends where the window is spliced in. Called with (dict "c" . "iv" X): X is the jq variable `$iv` of a reader
     that has its window in one (the pairing lookups then read the same window as the rows), or the literal, already encoded interval of a reader with a fixed one. */}}
{{- define "audit.sql.population" -}}
{{- $sp := ternary "\" + $iv + \"" .iv (eq .iv "$iv") -}}
{{- $scopes := include "audit.scopes.where" .c -}}
{{- $counted := include "audit.sql.counted" .c -}}
{{- $shown := include "audit.sql.idpShown" .c -}}
{{- if eq .iv "$iv" -}}
{{- /* a reader that has its window in `$iv` also has `$sg`, the sign-in condition (audit.window, audit.sql.signinsText) */ -}}
{{- range $i, $part := splitList "@IV@" (printf "%s AND %s AND " $scopes $counted) -}}{{- if $i -}}{{- $sp -}}{{- end -}}{{- include "audit.enc" $part -}}{{- end -}}" + $sg + "{{- include "audit.enc" " AND Timestamp > now() - INTERVAL " -}}
{{- else -}}
{{- range $i, $part := splitList "@IV@" (printf "%s AND %s AND %s AND Timestamp > now() - INTERVAL " $scopes $counted $shown) -}}{{- if $i -}}{{- $sp -}}{{- end -}}{{- include "audit.enc" $part -}}{{- end -}}
{{- end -}}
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

{{/* A record that names its own gap (krateo.audit.incomplete): every word is a gap, `verb` alone too. ONE exception, written once: a refusal (denied) whose reason is one of
     the three the writer gives when the call names a kind and no name (no_mapping, ambiguous_mapping, not_a_service_account) and whose marker is exactly `actor_class,verb,method`
     (that text, in that order: it is compared, not sorted). With any further word, or any other outcome or reason, it is a gap. */}}
{{- define "audit.attr.incompleteGap" -}}
LogAttributes['krateo.audit.incomplete'] != '' AND NOT ({{ include "audit.attr.outcome" . }} = 'denied' AND LogAttributes['krateo.audit.denial_reason'] IN ('no_mapping', 'ambiguous_mapping', 'not_a_service_account') AND LogAttributes['krateo.audit.incomplete'] = 'actor_class,verb,method') AND NOT ({{ include "audit.attr.leftOut" . }})
{{- end }}
{{/* ... and one on the changes to a person's access: `refused_value`, alone, on a refusal of user.deactivate, user.reactivate or user.read (audit v0.37.0, docs/schema.md). There it means
     LEFT OUT, not wrong: the writer was given a value such a record does not carry, and the rest of the record is complete. Beside another word that word is still a gap. The row's own
     rule (`leftOut` in restaction.audit-records.yaml) is the same. */}}
{{- define "audit.attr.leftOut" -}}
ScopeName = '{{ include "audit.scope.identityAction" . }}' AND LogAttributes['krateo.action'] IN ('user.deactivate', 'user.reactivate', 'user.read') AND {{ include "audit.attr.outcome" . }} = 'denied' AND LogAttributes['krateo.audit.incomplete'] = 'refused_value'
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
     user.name is the controller's ServiceAccount, always written, so a blank one is still a gap.
     authn's refusal of a grant.exchange whose token did not verify (`subject_token_invalid`, `subject_token_expired`) happens before authn knows who
     asked or what for: it has no person and no object by design, shows "—" and the reason, and is not a gap; token.exchange has the same exception.
     A record has ONE of THREE targets: a resource (or kind), a server address, or the endpoint's url.path (every call that is about no one object); a
     summary of many refused attempts (krateo.audit.repeated.count) names none of them and is whole. authn's refusals with no person on purpose are
     listed one per action and reason (bad_credentials and unknown_account on a basic or ldap login, ambiguous_account on ldap, code_rejected on an
     oidc, oauth or step-up, id_token_rejected on an oidc or step-up); the right password of a disabled account has a person, and name_missing stays a gap.
     A record that names its own gap (krateo.audit.incomplete) is a gap whatever else holds, every word and `verb` too, but for the one refusal
     the writer marks `actor_class,verb,method` on a call that names a kind and no name (audit.attr.incompleteGap). The table's own flag (`conforming` in restaction.audit-records.yaml) is the same rule. */}}
{{- define "audit.sql.unread" -}}
(({{ include "audit.attr.incompleteGap" . }}) OR (NOT (ScopeName = '{{ include "audit.scope.authn" . }}' AND LogAttributes['krateo.action'] IN ('grant.exchange', 'token.exchange') AND LogAttributes['krateo.audit.denial_reason'] IN ('subject_token_invalid', 'subject_token_expired')) AND ((LogAttributes['user.name'] = '' AND ScopeName NOT IN ({{ include "audit.scopes.rdc" . }}) AND NOT (ScopeName = '{{ include "audit.scope.authn" . }}' AND {{ include "audit.attr.outcome" . }} = 'denied' AND ((LogAttributes['krateo.action'] IN ('authn.login.basic', 'authn.login.ldap') AND LogAttributes['krateo.audit.denial_reason'] IN ('bad_credentials', 'unknown_account')) OR (LogAttributes['krateo.action'] = 'authn.login.ldap' AND LogAttributes['krateo.audit.denial_reason'] = 'ambiguous_account') OR (LogAttributes['krateo.action'] IN ('authn.login.oidc', 'authn.login.oauth', 'authn.stepup.oidc') AND LogAttributes['krateo.audit.denial_reason'] = 'code_rejected') OR (LogAttributes['krateo.action'] IN ('authn.login.oidc', 'authn.stepup.oidc') AND LogAttributes['krateo.audit.denial_reason'] = 'id_token_rejected') OR (LogAttributes['krateo.audit.repeated.count'] != '' AND LogAttributes['krateo.action'] IN ('authn.login.basic', 'authn.login.ldap', 'authn.login.oidc', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange', 'token.exchange')))) AND NOT (ScopeName = '{{ include "audit.scope.idp" . }}' AND ((LogAttributes['krateo.action'] = 'idp.signin' AND {{ include "audit.attr.outcome" . }} IN ('failure', 'denied')) OR LogAttributes['krateo.action'] = 'idp.account.reset_requested' OR (LogAttributes['krateo.action'] = 'idp.account.created' AND {{ include "audit.attr.outcome" . }} IN ('failure', 'denied'))))) OR (LogAttributes['k8s.namespace.name'] = '' AND ScopeName NOT IN ({{ include "audit.scopes.namespaceOptional.sql" . }}) AND NOT ({{ include "audit.attr.clusterScoped" . }})) OR ({{ include "audit.attr.resource" . }} = '' AND {{ include "audit.attr.kind" . }} = '' AND LogAttributes['server.address'] = '' AND LogAttributes['url.path'] = '' AND LogAttributes['krateo.audit.repeated.count'] = '' AND ScopeName != '{{ include "audit.scope.idp" . }}') OR {{ include "audit.attr.outcome" . }} NOT IN ('none', 'success', 'failure', 'denied', 'unknown', 'started'))))
{{- end }}

{{/* The predicates request input adds, after the window, as jq bound to variables: the access
     predicate ($acc) and the three chip filters ($nsC, $usrC, $ocC). Each is an `if` whose branches
     are literals, so snowplow sends them as written; the only spliced values are the checked
     namespace, user (@uri-encoded) and outcome, and the namespace list, which is @uri-encoded here. */}}
{{- define "audit.sql.filters" -}}
([39] | implode) as $q | (if .all then "" else "{{ include "audit.enc" (printf " AND ScopeName != '%s' AND LogAttributes['k8s.namespace.name'] IN (" (include "audit.scope.breakglass" .)) }}" + (.acc | map($q + . + $q) | join(", ") | @uri) + "%29{{ include "audit.enc" " AND Timestamp >= toDateTime64(" }}" + (.since | min | tostring) + "{{ include "audit.enc" ", 9) AND arrayExists((n, s) -> LogAttributes['k8s.namespace.name'] = n AND Timestamp >= toDateTime64(s, 9), [" }}" + (.acc | map($q + . + $q) | join(",") | @uri) + "{{ include "audit.enc" "], [" }}" + (.since | map(tostring) | join(",") | @uri) + "{{ include "audit.enc" "])" }}" end) as $acc | (if .ns == "" then "" else "{{ include "audit.enc" " AND LogAttributes['k8s.namespace.name'] = '" }}" + .ns + "%27" end) as $nsC | (if .usr == "" then "" elif .usr == "(none)" then "{{ include "audit.enc" (printf " AND %s = ''" (include "audit.attr.actor" .)) }}" else "{{ include "audit.enc" (printf " AND %s = '" (include "audit.attr.actor" .)) }}" + (.usr | @uri) + "%27" end) as $usrC | (if .oc == "" then "" else "{{ include "audit.enc" (printf " AND %s = '" (include "audit.attr.outcome" .)) }}" + .oc + "%27" end) as $ocC | (if .kd == "" then "" else "{{ include "audit.enc" (printf " AND (lower(%s) = lower('" (include "audit.attr.kind" .)) }}" + (.kd | @uri) + "{{ include "audit.enc" (printf "') OR lower(%s) = lower('" (include "audit.attr.resource" .)) }}" + (.kd | @uri) + "{{ include "audit.enc" "'))" }}" end) as $kdC | (if .nm == "" then "" else "{{ include "audit.enc" (printf " AND %s = '" (include "audit.attr.name" .)) }}" + (.nm | @uri) + "%27" end) as $nmC
{{- end }}

{{/* HOW A USER READS ON THIS PAGE, one definition for every place that shows one: the user chips, Top users, the table's User cell, a Summary card and the record drawer's User fact. The privileged-access proxy records its callers as `krateo:pam:user:<name>`, a different identity from a plain `<name>`, so the two must not read the same: the proxy's reads "<name> (privileged access)" (the catalog message app.audit.user.privileged-access, params {name}) and a plain user reads as it is, with no key. Only the DISPLAY changes: every filter route is built from the full value. Each define reads the full value (a string). */}}
{{- define "audit.user" -}}
def auditUserPam: type == "string" and startswith("krateo:pam:user:"); def auditUserName: sub("^krateo:pam:user:"; ""); def auditUserText: if auditUserPam then auditUserName + " (privileged access)" elif . == "krateo:platform" then "The platform" elif . == "krateo:unknown" then "Not known" else . end; def auditUserKey: if auditUserPam then "app.audit.user.privileged-access" elif . == "krateo:platform" then "app.audit.user.platform" elif . == "krateo:unknown" then "app.audit.outcome.unknown" else "" end; def auditUserParams: if auditUserPam then {name: auditUserName} else {} end;
{{- end }}

{{/* THE VIEW RECORD ACTION, one definition for the audit table (a click on a row) and the Summary cards (a row action): the same drawer, given the same extras. The VALUES name a field of the row: a table cell's valueKey, a card's item field, both built from `auditRecordFields` (audit.format), so the two cannot drift. */}}
{{- define "audit.record.action" -}}
- id: view-record
  type: openDrawer
  resourceRefId: audit-record
  title: Audit record
  titleKey: app.audit.drawer.title
  size: default
  extras:
    recTime: timeUtc
    recUser: userFull
    recAction: action
    recRawAction: rawAction
    recResource: resource
    recResourceBase: resourceBase
    recResourceServer: resourceServer
    recName: nameBase
    recMemberGroup: memberGroup
    recNamespace: namespace
    recOutcome: outcomeText
    recCode: code
    recGroup: group
    recDenial: denial
    recStatus: statusReason
    recMethod: method
    recGrant: grantId
    recApprover: approver
    recGrantName: grantName
    recGrantRight: grantRight
    recGrantTarget: grantTarget
    recGrantFrom: grantFrom
    recGrantTo: grantTo
    recGrantFor: grantFor
    recIdpClient: idpClient
    recIdpCred: idpCred
    recIdpFields: idpFields
    recIdpBroker: idpBroker
    recIdpAccount: idpAccount
    recSubresource: subresource
    recIncomplete: incomplete
    recRid: rid
    recPhase: phase
    recTraceKept: traceKept
    recTraceId: traceId
    recAt: at
    recObject: objectName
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
def auditIso: (tonumber? // 0) as $ms | (($ms / 1000) | floor | todate); def auditUtc: (tonumber? // 0) as $ms | (($ms / 1000) | floor | todate) as $iso | $iso[0:10] + " " + $iso[11:19]; def auditActionWords: {"group.create": "Group created", "group.describe": "Group described", "group.delete": "Group deleted", "membership.join": "Added to group", "membership.leave": "Removed from group", "login": "Sign-in", "session.logout": "Sign-out", "deactivate.user": "User deactivated", "user.deactivate": "User deactivated", "user.reactivate": "User reactivated", "user.read": "Read of people", "revoke.binding": "Access revoked", "grant.request": "Emergency access requested", "grant.approve": "Emergency access approved", "grant.deny": "Emergency access refused", "grant.revoke": "Emergency access taken back", "grant.expire": "Emergency access expired", "grant.exchange": "Privileged access used", "pam.request": "Privileged request", "pam.stream": "Privileged stream", "pam.replay": "Privileged replay", "idp.signin": "Sign-in to an application", "idp.signout": "Sign-out from an application", "idp.account.credential_set": "Sign-in method set", "idp.account.credential_removed": "Sign-in method removed", "idp.account.reset_requested": "Password reset requested", "idp.account.email_changed": "Email address changed", "idp.account.email_verified": "Email address verified", "idp.account.profile_changed": "Profile changed", "idp.account.setup_link_used": "Set-up link used", "idp.account.provider_linked": "Linking an outside sign-in", "idp.account.provider_unlinked": "Outside sign-in removed", "idp.account.created": "Account creation"}; def auditPeople: ((.action // "") | IN("user.deactivate", "user.reactivate", "user.read")) and (.scope // "") == "{{ include "audit.scope.identityAction" . }}"; def auditNobody: auditPeople and (.affected // "") == ""; def auditSelf: (.action == "membership.join" or .action == "membership.leave") and (.affected // "") != "" and .affected == .user; def auditVerbWords: {"create": "Create", "post": "Create", "update": "Update", "put": "Update", "patch": "Update", "delete": "Delete", "get": "Read", "list": "List", "watch": "Watch", "deletecollection": "Delete several", "head": "Read headers", "options": "Options"}; def auditAction: if .scope == "{{ include "audit.scope.authn" . }}" and (.action | startswith("authn.login.")) then "Sign-in" elif .scope == "{{ include "audit.scope.authn" . }}" and .action == "authn.stepup.oidc" then "Step-up" elif .scope == "{{ include "audit.scope.authn" . }}" and .action == "grant.exchange" then auditActionWords[.action] elif (.scope == "{{ include "audit.scope.identity" . }}" or .scope == "{{ include "audit.scope.identityAction" . }}" or .scope == "{{ include "audit.scope.accessreview" . }}" or .scope == "{{ include "audit.scope.pam" . }}" or .scope == "{{ include "audit.scope.idp" . }}" or .scope == "{{ include "audit.scope.breakglass" . }}") and .action != "" then (if auditSelf then ({"membership.join": "Added themselves to group", "membership.leave": "Removed themselves from group"}[.action]) elif .action == "accessrequest.decision" then ({"approved": "Request approved", "rejected": "Request rejected"}[(.rights.decision // "")] // "Request decided") else (auditActionWords[.action] // .action) end) elif .action == "export" then "Export" elif (.verb // "") != "" then (auditVerbWords[.verb] // (.verb[0:1] | ascii_upcase) + .verb[1:]) elif .method == "POST" then "Create" elif .method == "PATCH" or .method == "PUT" then "Update" elif .method == "DELETE" then "Delete" elif .method == "" then "—" else .method end; def auditRes: ((.scope == "{{ include "audit.scope.identity" . }}" and .kind != "" and .server == "") as $obj | (if $obj then .kind elif .resource != "" then .resource else .kind end) as $r | (if $obj or $r == "" then "" elif .group != "" then .group elif .resource != "" then "core" else "" end) as $g | (if (.action == "rest.write" or auditPeople or .scope == "{{ include "audit.scope.identity" . }}") and .server != "" then .server else "" end) as $s | ([ $r, $g ] | map(select(. != "")) | join(" · ")) as $rg | { base: $rg, server: $s, text: (if $rg == "" and $s == "" then "—" elif $s == "" then $rg elif $rg == "" then "on " + $s else $rg + ", on " + $s end) }); def auditActionKeys: {"Emergency access requested": "app.audit.action.emergency-requested", "Emergency access approved": "app.audit.action.emergency-approved", "Emergency access refused": "app.audit.action.emergency-refused", "Emergency access taken back": "app.audit.action.emergency-revoked", "Emergency access expired": "app.audit.action.emergency-expired", "Export": "app.audit.action.export", "Create": "app.audit.action.create", "Read": "app.audit.action.read", "List": "app.audit.action.list", "Watch": "app.audit.action.watch", "Delete several": "app.audit.action.delete-collection", "Read headers": "app.audit.action.head", "Options": "app.audit.action.options", "Update": "app.audit.action.update", "Delete": "app.audit.action.delete", "Group created": "app.audit.action.group-create", "Group described": "app.audit.action.group-describe", "Group deleted": "app.audit.action.group-delete", "Added to group": "app.audit.action.membership-join", "Removed from group": "app.audit.action.membership-leave", "Added themselves to group": "app.audit.action.membership-join-self", "Removed themselves from group": "app.audit.action.membership-leave-self", "Sign-in": "app.audit.action.login", "Sign-out": "app.audit.action.session-logout", "User deactivated": "app.audit.action.deactivate-user", "User reactivated": "app.audit.action.user-reactivate", "Read of people": "app.audit.action.user-read", "Access revoked": "app.audit.action.revoke-binding", "Privileged access used": "app.audit.action.grant-exchange", "Privileged request": "app.audit.action.pam-request", "Privileged stream": "app.audit.action.pam-stream", "Privileged replay": "app.audit.action.pam-replay", "Sign-in to an application": "app.audit.action.idp-signin", "Sign-out from an application": "app.audit.action.idp-signout", "Sign-in method set": "app.audit.action.idp-credential-set", "Sign-in method removed": "app.audit.action.idp-credential-removed", "Password reset requested": "app.audit.action.idp-reset-requested", "Email address changed": "app.audit.action.idp-email-changed", "Email address verified": "app.audit.action.idp-email-verified", "Profile changed": "app.audit.action.idp-profile-changed", "Set-up link used": "app.audit.action.idp-setup-link-used", "Linking an outside sign-in": "app.audit.action.idp-provider-linked", "Outside sign-in removed": "app.audit.action.idp-provider-unlinked", "Account creation": "app.audit.action.idp-account-created", "Request approved": "app.audit.action.request-approved", "Request rejected": "app.audit.action.request-rejected", "Request decided": "app.audit.action.request-decided"}; def auditActionKey: (auditActionKeys[auditAction]) // ""; def auditResource: auditRes.text; def auditResKey: auditRes as $x | if $x.server == "" then "" elif $x.base == "" then "app.audit.table.on-server" else "app.audit.table.resource-on-server" end; def auditResParams: auditRes as $x | {server: $x.server} + (if $x.base == "" then {} else {resource: $x.base} end); def auditTarget: if (.grantName // "") != "" or (.grantFor // "") != "" then ([ (.grantFor // ""), (.grantName // "") ] | map(select(. != "")) | join(" · ")) else (.affected // "") as $a | if auditNobody then "No person named" elif $a != "" and .name != "" then $a + " · " + .name elif $a != "" then $a else .name end end; def auditListName: if auditPeople and (.affected // "") != "" then .affected else auditTarget end; def auditOutcomeKey: ({"success": "app.audit.table.outcome-success", "failure": "app.audit.table.outcome-failure", "denied": "app.audit.table.outcome-denied", "unknown": "app.audit.table.outcome-unknown", "started": "app.audit.table.outcome-started-short"}[.outcome]) // ""; def auditOutcomeParams: {suffix: (if .code == "" then "" else " · " + .code end)}; def auditOutcomeWord: if .outcome == "" or .outcome == "none" then "—" elif .outcome == "unknown" then "Not known" elif .outcome == "started" then "No result" else .outcome end; def auditOutcomeTag: auditOutcomeWord as $w | {label: ($w + (if .code == "" then "" else " · " + .code end)), color: (if .outcome == "failure" then "red" elif .outcome == "denied" then "orange" elif .outcome == "unknown" then "violet" elif .outcome == "started" then "blue" else "gray" end)}; def auditTrace: if .kept and (.untraced | not) then "Trace linked" else "No trace arrived" end; def auditTraceKey: if .kept and (.untraced | not) then "app.audit.table.trace-linked" else "app.audit.table.trace-not-arrived" end; def dash: if . == "" then "—" else . end; def auditRecordFields: {timeUtc: (.tsMs | auditUtc), userFull: (.user | dash), action: auditAction, rawAction: .action, resource: auditResource, resourceBase: auditRes.base, resourceServer: auditRes.server, nameBase: (auditTarget | dash), memberGroup: (.mgroup // ""), namespace: (.namespace | dash), outcomeText: .outcome, rid: .rid, phase: .phase, code: .code, denial: .denial, statusReason: .statusReason, group: .group, method: .method, grantId: .grantId, approver: .approver, grantRight: (.grantRight // ""), grantTarget: (.grantTarget // ""), grantFrom: (.grantFrom // ""), grantTo: (.grantTo // ""), grantFor: (.grantFor // ""), grantName: (.grantName // ""), idpClient: (.idpClient // ""), idpCred: (.idpCred // ""), idpFields: (.idpFields // ""), idpBroker: (.idpBroker // ""), idpAccount: (.idpAccount // ""), subresource: .subresource, incomplete: .incomplete, traceKept: (if .kept and (.untraced | not) then "1" else "" end), traceId: (if .kept then .traceId else "" end), at: (.at // ""), objectName: (.name // "")};
{{- end }}

{{/* The bound of one namespace, for a reader of a single namespace: the iterator adds `ss` (that namespace's `since`, see audit.access). */}}
{{- define "audit.sql.sinceOne" -}}
(if .all then "" else "{{ include "audit.enc" (printf " AND ScopeName != '%s' AND Timestamp >= toDateTime64(" (include "audit.scope.breakglass" .)) }}" + (.ss | tostring) + "{{ include "audit.enc" ", 9)" }}" end)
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
  filter: '[.namespaces.items[]? | {name: .metadata.name, created: (.metadata.creationTimestamp // "")}]'
  continueOnError: true
  errorKey: namespacesError
{{- /* The same grant asked at cluster scope. RBAC matches resource strings, so both checks hold
       whether or not the AuditRecord CRD is served. It waits for `namespaces` (by name only, no iterator) so that every step that waits for
       allNamespaces and reads `.namespaces` finds it: the order is stated, not left to the queue. */}}
- name: allNamespaces
  dependsOn:
    name: namespaces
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
