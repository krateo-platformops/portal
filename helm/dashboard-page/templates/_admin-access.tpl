{{/* COPIED FROM helm/portal/templates/_admin-access.tpl so this chart can include portal.adminAccessDecl, portal.adminAccessDefs and portal.adminAccessGate (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  THE ADMIN GATE, in ONE place: "may this caller list every composition, in every namespace?" It is a
  PERMISSION, never a group name, and it is how a page decides whether to show what only a platform admin may see
  (the dashboard's Tenants card; the S10 guide).

  THE MECHANISM IS snowplow #1730: `spec.access: [{name, verb, group, resource, namespace?}]` on a RESTAction,
  evaluated with the same RBAC check, answered as `access.<name>.allowed` in the RESTAction's dict, cached per
  identity, read-only and refreshed when RBAC changes. A widget template cannot read `allowed`, and this must not be
  built from a probe (a SelfSubjectAccessReview stage, a name-selector LIST, a userAccessFilter trick).

  TODO(snowplow#1730): until it ships, nothing declares the access, `access.admin.allowed` is never set, and the
  gate reads as "not an admin": every caller gets today's page. When it ships, add

      access:
      {{ "{{- include \"portal.adminAccessDecl\" . | nindent 2 }}" }}

  under `spec:` of each RESTAction that gates on it (the `access` key is left out now because the RESTAction CRD of the
  cluster does not admit it yet), and check the resource (see the declaration).

  ONE SEAM, three defines, all driven by the one name `admin`:
    portal.adminAccessDecl     the declaration, one list item at column 0 (the includer indents it): verb list on
                               group composition.krateo.io, namespace "" (cluster scope).
    portal.adminAccessDefs     jq defs, no single quote: `isAdmin` (the dict says the caller may). Anything but an
                               explicit true is false, so an unanswered or absent check fails closed.
    portal.adminAccessGate     the jq an iterator starts with to yield an element ONLY for an admin, so a step that
                               must not run for anyone else makes no request: `select(isAdmin-as-written)`, used as
                               `iterator: '[ {{ include "portal.adminAccessGate" . }} | { ... } ]'`.
  Copied (COPIED FROM) into each page chart that includes it; scripts/test-copied-helpers.py keeps the copies
  byte-identical.
*/}}
{{- define "portal.adminAccessDecl" -}}
- name: admin
  verb: list
  group: composition.krateo.io
  {{- /* TODO(snowplow#1730): the compositions are many kinds, one resource per kind; "*" is the whole group, and is allowed only to a
         caller whose grant names "*" (cluster-admin does). Confirm with the mechanism what "every composition" is. */}}
  resource: "*"
  namespace: ""
{{- end -}}
{{- define "portal.adminAccessDefs" -}}
def isAdmin: ((.access.admin.allowed // false) == true);
{{- end -}}
{{- define "portal.adminAccessGate" -}}
select((.access.admin.allowed // false) == true)
{{- end -}}
