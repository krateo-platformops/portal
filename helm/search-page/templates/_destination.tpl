{{/* The path of the root Flex of the page a kind of search result opens (values.yaml `destinationPages`), validated as a
     namespace and an object name so a mistyped value fails the render and does not become a request. A plain GET of that
     root, as the caller, answers "may this person open that page": it is the object the sidebar must read for the page's
     entry to show (the same test dashboard-inbox makes, its `inboxPages`). */}}
{{- define "search.destinationPath" -}}
{{- $p := index (.Values.destinationPages | default dict) .key | default dict -}}
{{- $ns := $p.namespace | default "" -}}
{{- $root := $p.root | default "" -}}
{{- if not (regexMatch "^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$" $ns) -}}
{{- fail (printf "destinationPages.%s.namespace %q: must be a namespace name (that page chart's `namespace`)" .key $ns) -}}
{{- end -}}
{{- if not (regexMatch "^[a-z0-9]([-.a-z0-9]{0,251}[a-z0-9])?$" $root) -}}
{{- fail (printf "destinationPages.%s.root %q: must be the name of that page's root Flex" .key $root) -}}
{{- end -}}
/apis/widgets.templates.krateo.io/v1beta1/namespaces/{{ $ns }}/flexes/{{ $root }}
{{- end -}}
