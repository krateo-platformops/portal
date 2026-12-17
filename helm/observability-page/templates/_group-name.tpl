{{/* COPIED FROM helm/portal/templates/_group-name.tpl so observability-page can include portal.groupObjectName (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  portal.groupObjectName: a group string as part of a Kubernetes object NAME.

  A Role, RoleBinding or ClusterRole is named from the group it grants to (`<group>-read-reviews-pages`). That was
  always safe while a group was a bare word ("admins"). An identity provider that sends the group's full path
  ("/admins", "/acme/dev") puts a "/" in the string, and an object name cannot hold one: the apiserver refuses it,
  so the whole release fails. The SUBJECT keeps the raw string (it is the claim's own spelling, a subject name may
  hold anything); only the NAME the object is given goes through here.

  A string made of letters, digits and . _ : - comes back unchanged, so every name that works today renders the
  same bytes. Anything else comes back as its lower-case words joined by "-", then "-", then the first eight hex
  digits of the sha256 of the WHOLE original string: "/a.b" and "/a/b" read the same in words and are told apart
  by the hash, and a rename of a group never lands on another group's objects.
*/}}
{{- define "portal.groupObjectName" -}}
{{- $g := toString . -}}
{{- if and (regexMatch "^[A-Za-z0-9._:-]+$" $g) (ne $g ".") (ne $g "..") -}}
{{- $g -}}
{{- else -}}
{{- $words := trimAll "-" (regexReplaceAll "[^a-z0-9]+" (lower $g) "-") -}}
{{- printf "%s-%s" $words (trunc 8 (sha256sum $g)) | trimPrefix "-" -}}
{{- end -}}
{{- end -}}
