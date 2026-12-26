{{/* READ THE COMPOSITIONS AGAIN RIGHT BEFORE A WRITE THAT NAMES THEM (frontend `readFirst`, 1.8.243). The Role and the RoleBinding of a share carry an
     ownerReference on the composition: its apiVersion and its UID. Both are the ones the composition has NOW, so the write takes them from a read made when the
     button is pressed, never from the list the page was loaded with (a blueprint update can end the version the list named, and a composition can be created again
     under the same name with another UID; a reference to either is removed by Kubernetes' garbage collector within seconds or minutes).
     Two defines, the same bytes in the settings page and in the compositions page (scripts/test-copied-helpers.py):
       share.freshRead   the RESTAction the form reads (a plain read, no step writes; scripts/test-share-fresh-read.py keeps it that way)
       share.readFirst   the `readFirst` of a rest action: that read, then four checks in order, each with its own words
     THE VERSION RULE IS ONE PLACE: the iterator of the `fresh` stage below. It names, for each picked composition, the version to read it through: the first version
     of its kind that is served now (read from the kind's CRD, not from discovery, which lags) and that no CompositionDefinition of that kind lists in
     status.servedVersionsPendingPrune (a version waiting to be removed). When the definitions cannot be read by the caller, the version in the composition's own label
     krateo.io/composition-version, if it is served; if that is not served either, no version: the composition is not in the answer, and the first check stops the write.
     What the caller needs: get on the CRDs, get and list on compositiondefinitions (the read role of the administrators holds both) and get on the composition. */}}
{{- define "share.freshRead" -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ .name }}
  namespace: {{ .ctx.Values.namespace }}
spec:
  {{/* extras: picks = [{name, ns, plural}], one entry per picked composition; the kinds may differ. */}}
  api:
  - name: crd
    dependsOn:
      name: ""
      iterator: '[ (.picks // [])[] | .plural ] | unique | map({plural: .})'
    path: ${ "/apis/apiextensions.k8s.io/v1/customresourcedefinitions/" + .plural + ".composition.krateo.io" }
    verb: GET
    headers: ['Accept: application/json']
    filter: '.crd | {plural: (.spec.names.plural // ""), served: [.spec.versions[]? | select(.served == true) | .name]}'
    continueOnError: true
    errorKey: crdError
  - name: defs
    dependsOn: {name: crd}
    path: /apis/core.krateo.io/v1alpha1/compositiondefinitions
    verb: GET
    headers: ['Accept: application/json']
    filter: '[ (.defs.items // [])[] | (.status.resource // "") as $r | (.status.servedVersionsPendingPrune // [])[] | {resource: $r, version: .version} ] | unique'
    continueOnError: true
    errorKey: defsError
  {{/* The composition is read through a SERVED version (its label does not depend on the version it is read through). The stored version is not always served: core-provider keeps a version named vacuum for storage only. */}}
  - name: label
    dependsOn:
      name: defs
      iterator: '. as $d | [ ($d.picks // [])[] | . as $p | (((([($d.crd // []) | if type == "array" then .[] else . end | select(.plural == $p.plural)] | first // {}) .served // []) | first) // "") as $v | select($v != "") | {name: $p.name, ns: $p.ns, plural: $p.plural, version: $v} ]'
    path: ${ "/apis/composition.krateo.io/" + .version + "/namespaces/" + .ns + "/" + .plural + "/" + .name }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: labelError
    filter: '.label | {name: .metadata.name, ns: .metadata.namespace, label: (.metadata.labels["krateo.io/composition-version"] // "")}'
  - name: fresh
    dependsOn:
      name: label
      iterator: '. as $d | [ ($d.picks // [])[] | . as $p | (([($d.crd // []) | if type == "array" then .[] else . end | select(.plural == $p.plural)] | first // {}) .served // []) as $served | (($d.label // []) | if type == "array" then . else [.] end | map(select(. != null and .name == $p.name and .ns == $p.ns)) | first // {}) as $l | (if $d.defsError != null then null else (($served - [ ($d.defs // [])[] | select(.resource == $p.plural) | .version ]) | first) end) as $byRule | ($byRule // (if ($served | index($l.label // "")) != null then $l.label else null end)) as $v | select($v != null) | {name: $p.name, ns: $p.ns, plural: $p.plural, version: $v} ]'
    path: ${ "/apis/composition.krateo.io/" + .version + "/namespaces/" + .ns + "/" + .plural + "/" + .name }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: freshError
    filter: '.fresh | {name: .metadata.name, ns: .metadata.namespace, uid: .metadata.uid, apiVersion: .apiVersion, kind: .kind}'
  {{/* The answer is {items, gone, unread} and nothing else: no error text leaves the RESTAction. gone = a pick whose read answered a DEFINITE 404 for exactly its name and kind (the Status carries no namespace, so a name picked in two namespaces is never gone); unread = every other pick that is not in items. */}}
  filter: '(.picks // [] | unique) as $p | ([ (.fresh | if type == "array" then . else [.] end)[] | select(. != null and .uid != null) ]) as $items | ([ .labelError, .freshError ] | map(select(. != null)) | flatten | map(select(type == "object" and .code == 404 and ((.details.name // "") != ""))) ) as $nf | ([ $p[] | . as $x | select(any($items[]; .name == $x.name and .ns == $x.ns) | not) ]) as $missing | ([ $missing[] | . as $x | select((([ $nf[] | select(.details.name == $x.name and .details.kind == $x.plural) ] | length) > 0) and (([ $p[] | select(.name == $x.name and .plural == $x.plural) ] | length) == 1)) | {name, ns, plural} ]) as $gone | {items: $items, gone: $gone, unread: [ $missing[] | . as $x | select(any($gone[]; .name == $x.name and .ns == $x.ns) | not) | {name, ns, plural} ]}'
{{- end -}}

{{/* The `readFirst` of a write that names compositions (dict: ctx, name = the RESTAction above, picks = a jq expression that gives the list of the compositions the write names,
     each as "apiVersion|Kind|plural|namespace|name|uid" as the list carried them). Four checks, in order; the first that does not hold says its own words and nothing is sent:
       a. the answer is there at all (items, gone and unread are lists), else the unread sentence
       b. `unread` is empty (a pick that could not be read: no right, a server error, a time limit), else the unread sentence
       c. `gone` is empty (a definite 404 for exactly that composition), else the gone sentence: it is said only when it is true
       d. each one has the UID the page carried, and there is exactly one such composition
     The write then takes the apiVersion and the UID of each reference from `.read.fresh.status.items`: a GET on /call of a RESTAction answers the RESTAction itself, and the
     result of its filter is its `.status` (measured on snowplow 1.12.99). */}}
{{- define "share.readFirst" -}}
reads:
  - name: fresh
    path: '${ "/call?resource=restactions&apiVersion=templates.krateo.io/v1&name={{ .name }}&namespace={{ .ctx.Values.namespace }}&extras=" + ({picks: [ {{ .picks }} | .[] | split("|") | {name: .[4], ns: .[3], plural: .[2]} ]} | tojson | @uri) }'
mustHold:
  - that: '${ ((.read.fresh.status.items | type) == "array") and ((.read.fresh.status.unread | type) == "array") and ((.read.fresh.status.gone | type) == "array") }'
    message: "Nothing was changed: {name} couldn’t be read just now. Try again in a moment; if it stays like this, tell an administrator."
    messageKey: app.common.read-first.unread
    messageParams:
      name: '${ ({{ .picks }} | map(split("|")) | .[0][4] // "") }'
  - that: '${ ((.read.fresh.status.unread // [1]) | length) == 0 }'
    message: "Nothing was changed: {name} couldn’t be read just now. Try again in a moment; if it stays like this, tell an administrator."
    messageKey: app.common.read-first.unread
    messageParams:
      name: '${ (.read.fresh.status.unread // [{name: ""}]) | (.[0].name // "") }'
  - that: '${ ((.read.fresh.status.gone // [1]) | length) == 0 }'
    message: "Nothing was changed: {name} isn’t there any more. Reload the page."
    messageKey: app.common.read-first.gone
    messageParams:
      name: '${ (.read.fresh.status.gone // [{name: ""}]) | (.[0].name // "") }'
  - that: '${ ({{ .picks }} | map(split("|"))) as $p | (.read.fresh.status.items // []) as $i | ($p | all(. as $x | ([ $i[] | select(.name == $x[4] and .ns == $x[3] and .kind == $x[1] and .uid == $x[5]) ] | length) == 1)) }'
    message: "Nothing was changed: {name} was created again since this page was opened. Reload the page and choose it again."
    messageKey: app.common.read-first.recreated
    messageParams:
      name: '${ ({{ .picks }} | map(split("|"))) as $p | (.read.fresh.status.items // []) as $i | ([ $p[] | . as $x | select(([ $i[] | select(.name == $x[4] and .ns == $x[3] and .kind == $x[1] and .uid == $x[5]) ] | length) != 1) | $x[4] ] | first // "") }'
{{- end -}}
