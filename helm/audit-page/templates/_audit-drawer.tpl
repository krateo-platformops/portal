{{/* THE RECORD DRAWER'S HEAD: the shared `audit.record.action` with its static title "Audit record" replaced by one that names the
     record, "Delete secrets · db-credentials" (frame 7), the resource without its group: the `${…}` placeholders are filled from the row the drawer opens from, in the
     viewer's language (a row's cells are the text it shows). A row with no name gets "Delete secrets": the frontend drops the
     placeholder and the separator before it. Kept apart from _audit.tpl, which other charts carry byte-identical copies of. */}}
{{- define "audit.record.action.titled" -}}
{{- include "audit.record.action" . | replace "title: Audit record\n  titleKey: app.audit.drawer.title" "title: ${action} ${resourceWord} · ${nameBase}\n  titleKeyField: drawerTitleKey\n  titleParamsField: drawerTitleParams" -}}
{{- end }}
{{/* The same drawer for a card (a Listy item), whose row already carries the catalogue message and its values (`titleKey`, `titleParams`): the drawer takes
     the card's own words, so it reads as the card does in every language; `title` is the fallback when the row has none. */}}
{{- define "audit.record.action.titled.card" -}}
{{- include "audit.record.action" . | replace "title: Audit record\n  titleKey: app.audit.drawer.title" "title: ${action} ${resourceWord}\n  titleKeyField: titleKey\n  titleParamsField: titleParams" -}}
{{- end }}
