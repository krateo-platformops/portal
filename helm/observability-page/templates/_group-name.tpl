{{/* COPIED FROM helm/portal/templates/_group-name.tpl so observability-page can include portal.groupObjectName (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  portal.groupObjectName: a group string as part of a Kubernetes object NAME.

  A Role, RoleBinding or ClusterRole is named from the group it grants to (`<group>-read-reviews-pages`). That was always safe while a group
  was a bare word ("admins"). An identity provider that sends the group's full path ("/admins", "/acme/dev") puts a "/" in the string, and an
  object name cannot hold one: the apiserver refuses it, so the whole release fails. The SUBJECT keeps the raw string (it is the claim's own
  spelling); only the NAME the object is given goes through here.

  THE ONE SANITISER every owner of a path-derived binding uses (keycloak-provider's, byte for byte; one audit grep finds them all): a string with
  no "/" comes back as it was, so every name that works today renders the same bytes. A string with a "/" comes back as its lower-case words
  (anything outside a-z0-9 becomes "-", trimmed, at most 40 characters), then "-", then the first eight hex digits of the sha256 of the WHOLE
  original string ("g" for the words when none are left): "/a-b" and "/a/b" read the same in words and are told apart by the hash.
*/}}
{{- define "portal.groupObjectName" -}}
{{- $g := . -}}
{{- if not (contains "/" $g) -}}
{{- $g -}}
{{- else -}}
{{- $s := regexReplaceAll "[^a-z0-9-]+" (lower $g) "-" | trimAll "-" | trunc 40 | trimSuffix "-" -}}
{{- printf "%s-%s" (default "g" $s) (sha256sum $g | trunc 8) -}}
{{- end -}}
{{- end -}}
