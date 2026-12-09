{{/* COPIED FROM helm/portal/templates/_admin-access.tpl so this chart can include portal.adminAccessStage, portal.adminAccessDefs and portal.adminAccessGate (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  THE ADMIN GATE, in ONE place: "may this caller list every composition, in every namespace?" It is a
  PERMISSION, never a group name, and it is how a page decides whether to show what only a platform admin may see
  (the dashboard's Tenants card; the S10 guide).

  THE MECHANISM IS snowplow #1730: an `access` STAGE KIND in a RESTAction's `spec.api`, with an `access` block in place
  of path, endpointRef and payload. It is evaluated for the CALLER with the same RBAC check, cached per identity,
  refreshed when RBAC changes, read-only, and it runs in prewarm. Its result is ALWAYS a list, in iterator order,
  `[{verb, group, resource, namespace, name, allowed}]`, so the answer is `.admin[0].allowed`. Cluster scope
  (namespace "") needs a ClusterRoleBinding grant; `"*"` is the literal RBAC wildcard (cluster-admin has it, and the
  admins read role grants it). A widget template cannot read `allowed`, and this must not be built from a probe (a
  SelfSubjectAccessReview stage, a name-selector LIST, a userAccessFilter trick).

  Anything but an explicit true (false, an empty list, a stage that FAILED: an `adminError` entry and no result) is
  "not an admin": the gate fails closed, and `continueOnError` keeps a failed stage from failing the RESTAction.

  ONE SEAM, three defines, all driven by the one stage name `admin`:
    portal.adminAccessStage    the stage: one list item at column 0 (the includer indents it into its `api:`),
                               BEFORE any step that gates on it.
    portal.adminAccessDefs     jq defs, no single quote: `isAdmin`, over the RESTAction's dict.
    portal.adminAccessGate     the jq an iterator starts with to yield an element ONLY for an admin, so a step that
                               must not run for anyone else makes no request:
                               `iterator: '[ {{ include "portal.adminAccessGate" . }} | { ... } ]'` with
                               `dependsOn.name: ""`.
  Copied (COPIED FROM) into each page chart that includes it; scripts/test-copied-helpers.py keeps the copies
  byte-identical. A chart that includes the stage needs a snowplow that has the stage kind (`krateo.io/requires-snowplow`).
*/}}
{{- define "portal.adminAccessStage" -}}
- name: admin
  access:
    verb: list
    group: composition.krateo.io
    resource: "*"
    namespace: ""
  {{- /* A failed access stage (a template or RBAC evaluation error, which snowplow#1731 says FAILS the stage) must not fail
         the whole RESTAction: it is an errorKey entry and no result, which isAdmin reads as "not an admin". */}}
  continueOnError: true
  errorKey: adminError
{{- end -}}
{{- define "portal.adminAccessDefs" -}}
def isAdmin: ((((.admin // [])[0] // {}).allowed // false) == true);
{{- end -}}
{{- define "portal.adminAccessGate" -}}
select((((.admin // [])[0] // {}).allowed // false) == true)
{{- end -}}
