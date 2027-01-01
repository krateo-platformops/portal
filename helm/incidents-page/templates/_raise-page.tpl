{{/* COPIED FROM helm/portal/templates/_raise-page.tpl so this chart can include portal.raisePageStage and portal.raisePageDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* WHETHER THE RAISE A REQUEST PAGE EXISTS, for a link to it from another page. An access review says who MAY open the page, not that it is installed:
     without the service-desk chart, somebody with cluster-wide rights was offered a link to a missing page.

     portal.raisePageStage (argument: the service desk's namespace): the page's root read as the caller, as audit-page's audit-raise-page does. A LIST with a
     fieldSelector, so a desk that is not installed answers an empty list and not NotFound: a failed step keeps the RESTAction's answer from being stored.
     No dependsOn: it runs beside the other first reads.

     portal.raisePageDefs: raisePageGone(.raisePage; .raisePageError; $mayOpen) is true only when the page is known not to exist: a 404, or an empty list for
     somebody the access review says may open it. A refused caller keeps the locked link with its reason; a read with no answer leaves the link usable. */}}
{{- define "portal.raisePageStage" -}}
- name: raisePage
  path: /apis/widgets.templates.krateo.io/v1beta1/namespaces/{{ . }}/flexes?fieldSelector=metadata.name%3Dpage-request-new
  verb: GET
  headers:
    - 'Accept: application/json'
  userAccessFilter:
    verb: get
    group: widgets.templates.krateo.io
    resource: flexes
    namespaceFrom: .metadata.namespace
  filter: '[ (.raisePage.items // [])[]? | select((.metadata.name // "") == "page-request-new") ] | length > 0'
  continueOnError: true
  errorKey: raisePageError
{{- end -}}
{{- define "portal.raisePageDefs" -}}
def raisePageGone($listed; $err; $mayOpen):
  ([ ($err // []) | if type == "array" then .[] else . end | objects | ((.code // 0) | tonumber? // 0) ] | any(. == 404))
  or ($listed == false and $mayOpen == true);
{{- end -}}
