{{/*
  portal.readerRestactions: the RESTActions of the release namespace that the portal's reader roles name, one list for all of them:
  the role of every `readerGroups` entry (rbac.shell-readers.yaml), the `devs` role (rbac.cyberjoker-rbac.yaml) and the `sre` role
  (rbac.sre-rbac.yaml). These are the RESTActions this chart ships there; the shell, the pages and the frontend read them by name.

  A RESTAction added to this chart is added here. A RESTAction of another chart comes with that chart's own role for its readers.
  scripts/lint-reader-restactions.py keeps the list, the RESTActions and the three roles in step.
*/}}
{{- define "portal.readerRestactions" -}}
- agentiko-licence-access
- blueprint-palette
- blueprint-render
- blueprint-render-draft
- blueprints-cards
- compositions-list
- controller-render-draft
- form-options-namespaces
- kog-oas-operations
- projects
- sidebar-nav
- user-locale
{{- end }}
