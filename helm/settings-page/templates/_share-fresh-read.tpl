{{/* READ THE COMPOSITIONS AGAIN RIGHT BEFORE A WRITE THAT NAMES THEM (frontend `readFirst`, 1.8.243). The Role and the RoleBinding of a share carry an
     ownerReference on the composition: its apiVersion and its UID. Both are the ones the composition has NOW, so the write takes them from a read made when the
     button is pressed, never from the list the page was loaded with (a blueprint update can end the version the list named, and a composition can be created again
     under the same name with another UID; a reference to either is removed by Kubernetes' garbage collector within seconds or minutes).
     Three defines, the same bytes in the settings page and in the compositions page (scripts/test-copied-helpers.py):
       share.freshRead   the RESTAction the form reads (a plain read, no step writes; scripts/test-share-fresh-read.py keeps it that way)
       share.readFirst   the `readFirst` of a rest action: that read (and, with `live`, the composition itself), then four checks in order, each with its own words
       share.readItems   the jq expression of the compositions as they were read: what the last check compares and what the reference of a write is made of
     THE VERSION RULE IS ONE PLACE: the iterator of the `fresh` stage below. It names, for each picked composition, the version to read it through: the first version
     of its kind that is served now (read from the kind's CRD, not from discovery, which lags) and that no CompositionDefinition of that kind lists in
     status.servedVersionsPendingPrune (a version waiting to be removed). When the definitions cannot be read by the caller, the version in the composition's own label
     krateo.io/composition-version, if it is served; if that is not served either, no version: the composition is in `unread`, and the second check stops the write.
     WITHOUT THE KIND'S CRD (a person who was given access in one namespace may not read CRDs) nothing says which versions are served. The composition is then read through the
     version the page carried (`version` of the pick); its label names the version it has now, and `fresh` reads it through that one. If the page's version is not served any more,
     or the definitions can be read and say that the label's version is waiting to be removed, there is no version: `unread`, nothing is written, and loading the page again helps.
     What the caller needs: get on the composition. With get on the CRDs, and get and list on compositiondefinitions (the read role of the administrators holds both), the rule
     above also passes over a version that is waiting to be removed.
     With `live` (dict key, true) the action then reads the composition itself, right before it writes: the UID check and the reference of the write come from that read, with the
     person's own right, and `fresh` only finds the version. */}}
{{- define "share.freshRead" -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ .name }}
  namespace: {{ .ctx.Values.namespace }}
spec:
  {{/* extras: picks = [{name, ns, plural, version}], one entry per picked composition; the kinds may differ. version = the one the page carried. */}}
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
  {{/* The composition is read through a SERVED version (its label does not depend on the version it is read through), without the CRD through the version the page carried. The stored version is not always served: core-provider keeps a version named vacuum for storage only. */}}
  - name: label
    dependsOn:
      name: defs
      iterator: '. as $d | [ ($d.picks // [])[] | . as $p | ([($d.crd // []) | if type == "array" then .[] else . end | select(.plural == $p.plural)] | first) as $c | ((if $c == null then $p.version else (($c.served // []) | first) end) // "") as $v | select($v != "") | {name: $p.name, ns: $p.ns, plural: $p.plural, version: $v} ]'
    path: ${ "/apis/composition.krateo.io/" + .version + "/namespaces/" + .ns + "/" + .plural + "/" + .name }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: labelError
    filter: '.label | {name: .metadata.name, ns: .metadata.namespace, label: (.metadata.labels["krateo.io/composition-version"] // "")}'
  - name: fresh
    dependsOn:
      name: label
      iterator: '. as $d | [ ($d.picks // [])[] | . as $p | ([($d.crd // []) | if type == "array" then .[] else . end | select(.plural == $p.plural)] | first) as $c | ($c.served // []) as $served | (($d.label // []) | if type == "array" then . else [.] end | map(select(. != null and .name == $p.name and .ns == $p.ns)) | first // {}) as $l | (if $d.defsError != null then [] else [ ($d.defs // [])[] | select(.resource == $p.plural) | .version ] end) as $ending | (if $d.defsError != null then null else (($served - $ending) | first) end) as $byRule | (if $c == null then (if ($l.label // "") != "" and ($ending | index($l.label)) == null then $l.label else null end) else ($byRule // (if ($served | index($l.label // "")) != null then $l.label else null end)) end) as $v | select($v != null) | {name: $p.name, ns: $p.ns, plural: $p.plural, version: $v} ]'
    path: ${ "/apis/composition.krateo.io/" + .version + "/namespaces/" + .ns + "/" + .plural + "/" + .name }
    verb: GET
    headers: ['Accept: application/json']
    continueOnError: true
    errorKey: freshError
    filter: '.fresh | {name: .metadata.name, ns: .metadata.namespace, uid: .metadata.uid, apiVersion: .apiVersion, kind: .kind}'
  {{/* The answer is {items, gone, unread} and nothing else: no error text leaves the RESTAction. gone = a pick whose read answered a DEFINITE 404 for exactly its name and kind (the Status carries no namespace, so a name picked in two namespaces is never gone); unread = every other pick that is not in items. */}}
  filter: '(.picks // [] | map({name, ns, plural}) | unique) as $p | ([ (.fresh | if type == "array" then . else [.] end)[] | select(. != null and .uid != null) ]) as $items | ([ .labelError, .freshError ] | map(select(. != null)) | flatten | map(select(type == "object" and .code == 404 and ((.details.name // "") != ""))) ) as $nf | ([ $p[] | . as $x | select(any($items[]; .name == $x.name and .ns == $x.ns) | not) ]) as $missing | ([ $missing[] | . as $x | select((([ $nf[] | select(.details.name == $x.name and .details.kind == $x.plural) ] | length) > 0) and (([ $p[] | select(.name == $x.name and .plural == $x.plural) ] | length) == 1)) | {name, ns, plural} ]) as $gone | {items: $items, gone: $gone, unread: [ $missing[] | . as $x | select(any($gone[]; .name == $x.name and .ns == $x.ns) | not) | {name, ns, plural} ]}'
{{- end -}}

{{/* The compositions as they were read, a list of {name, ns, uid, apiVersion, kind} (dict: live). With `live` from the object itself (one answer, or a list of them), else from the RESTAction. */}}
{{- define "share.readItems" -}}
{{- if .live -}}
([.read.live] | flatten | map(select(type == "object" and .metadata.uid != null) | {name: .metadata.name, ns: .metadata.namespace, uid: .metadata.uid, apiVersion: .apiVersion, kind: .kind}))
{{- else -}}
(.read.fresh.status.items // [])
{{- end -}}
{{- end -}}

{{/* The `readFirst` of a write that names compositions (dict: ctx, name = the RESTAction above, live = read the composition itself too, each = with `live`: the array field that holds the picks, one read per entry; without it there is one pick, picks = a jq expression that gives the list of the compositions the write names,
     each as "apiVersion|Kind|plural|namespace|name|uid" as the list carried them). Four checks, in order; the first that does not hold says its own words and nothing is sent
     (with `held` = the name of an access.heldRead RESTAction four more follow: what is shared already was read; the person or group has no share of the same composition, or of the same
     whole kind, in effect; none that was never finished; and nothing of somebody else stands where the write goes. Subjects are compared, never names):
       a. the answer is there at all (items, gone and unread are lists), else the unread sentence
       b. `unread` is empty (a pick that could not be read: no right, a server error, a time limit), else the unread sentence
       c. `gone` is empty (a definite 404 for exactly that composition), else the gone sentence: it is said only when it is true
       d. each one has the UID the page carried, and there is exactly one such composition
     The write then takes the apiVersion and the UID of each reference from the same list as check d (share.readItems). `live` reads only what `fresh` found: for a composition that
     is gone or unread there is nothing to read, so it asks `fresh` again, and check b or c speaks. A composition that `fresh` still has and that is gone (404) or refused (403)
     fails the read itself: the frontend says its own sentence and sends nothing. A GET on /call of a RESTAction answers the RESTAction itself, and the
     result of its filter is its `.status` (measured on snowplow 1.12.99). */}}
{{- define "share.readFirst" -}}
reads:
  - name: fresh
    path: '${ "/call?resource=restactions&apiVersion=templates.krateo.io/v1&name={{ .name }}&namespace={{ .ctx.Values.namespace }}&extras=" + ({picks: [ {{ .picks }} | .[] | split("|") | {name: .[4], ns: .[3], plural: .[2], version: (.[0] | split("/") | .[1] // "")} ]} | tojson | @uri) }'
{{- if .live }}
{{- $one := ternary (printf "[.json.%s]" (.each | default "")) .picks (not (empty .each)) }}
  - name: live
{{- if .each }}
    each: {{ .each }}
{{- end }}
    path: '${ ({{ $one }} | map(split("|")) | first // []) as $x | ([ (.read.fresh.status.items // [])[] | select(.name == $x[4] and .ns == $x[3] and .kind == $x[1]) ] | first) as $f | if $f == null then "/call?resource=restactions&apiVersion=templates.krateo.io/v1&name={{ .name }}&namespace={{ .ctx.Values.namespace }}&extras=" + ({picks: [ {{ $one }} | .[] | split("|") | {name: .[4], ns: .[3], plural: .[2], version: (.[0] | split("/") | .[1] // "")} ]} | tojson | @uri) else "/call?resource=" + ($x[2] | @uri) + "&apiVersion=" + ($f.apiVersion | @uri) + "&namespace=" + ($x[3] | @uri) + "&name=" + ($x[4] | @uri) end }'
{{- end }}
{{- if .held }}
  - name: held
    path: '${ {{ include "access.subjectDefsLine" .ctx }} accessChosen(.json) as $s | [ (if .json.scope == "kind" then [(.json.kind // "")] else {{ .picks }} end)[] | split("|") | {ns: (.[3] // ""), plural: (.[2] // ""), composition: (.[4] // "")} ] as $picks | "/call?resource=restactions&apiVersion=templates.krateo.io/v1&name={{ .held }}&namespace={{ .ctx.Values.namespace }}&extras=" + ({subjectKind: $s.kind, subjectName: $s.display, subjectNames: $s.names, picks: $picks, namespaces: ([ $picks[].ns ] | unique)} | tojson | @uri) }'
{{- end }}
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
  - that: '${ ({{ .picks }} | map(split("|"))) as $p | {{ include "share.readItems" (dict "live" .live) }} as $i | ($p | all(. as $x | ([ $i[] | select(.name == $x[4] and .ns == $x[3] and .kind == $x[1] and .uid == $x[5]) ] | length) == 1)) }'
    message: "Nothing was changed: {name} was created again since this page was opened. Reload the page and choose it again."
    messageKey: app.common.read-first.recreated
    messageParams:
      name: '${ ({{ .picks }} | map(split("|"))) as $p | {{ include "share.readItems" (dict "live" .live) }} as $i | ([ $p[] | . as $x | select(([ $i[] | select(.name == $x[4] and .ns == $x[3] and .kind == $x[1] and .uid == $x[5]) ] | length) != 1) | $x[4] ] | first // "") }'
{{- if .held }}
  {{/* A caller who may share but may not list what is shared (403) goes on: the page says beside the form that the list can't be seen, and the names of the objects keep two grants apart. Any other failed read stops it. */}}
  - that: '${ (.read.held.status.known == true) or (.read.held.status.denied == true) }'
    message: "Nothing was changed: {name} couldn’t be read just now. Try again in a moment; if it stays like this, tell an administrator."
    messageKey: app.common.read-first.unread
    messageParams:
      name: '${ {{ include "access.subjectDefsLine" .ctx }} accessChosen(.json).label }'
  - that: '${ [ (.read.held.status.held // [])[] | select(.bound == true) ] | length == 0 }'
    message: "Nothing was changed. {subject} already has access to {composition}. To change what they can do, stop that share in the list below, then share again."
    messageKey: app.settings.access-share.held
    messageParams:
      subject: '${ {{ include "access.subjectDefsLine" .ctx }} accessChosen(.json).label }'
      composition: '${ (([ (.read.held.status.held // [])[] | select(.bound == true) ] | first // {}).composition // "") as $c | if $c == "" then ((.json.kind // "") | split("|") | .[1] // "") else $c end }'
  - that: '${ [ (.read.held.status.held // [])[] | select(.bound != true) ] | length == 0 }'
    message: "Nothing was changed. {composition} was shared with {subject} before, but that share isn’t in effect. Finish it or remove it in the list below."
    messageKey: app.settings.access-share.held-unfinished
    messageParams:
      subject: '${ {{ include "access.subjectDefsLine" .ctx }} accessChosen(.json).label }'
      composition: '${ (([ (.read.held.status.held // [])[] | select(.bound == false) ] | first // {}).composition // "") as $c | if $c == "" then ((.json.kind // "") | split("|") | .[1] // "") else $c end }'
  - that: '${ (.read.held.status.taken // []) | length == 0 }'
    message: "Nothing was changed. {name} in {namespace} stands where this share would go, and it is for {holder}. Leave it as it is and ask an administrator to check it."
    messageKey: app.settings.access-share.taken
    messageParams:
      name: '${ ([ (.read.held.status.taken // [])[] ] | first // {}) | (.name // "") | if . == "" then "-" else . end }'
      namespace: '${ ([ (.read.held.status.taken // [])[] ] | first // {}) | (.ns // "") | if . == "" then "-" else . end }'
      holder: '${ ([ (.read.held.status.taken // [])[] ] | first // {}) | (.holder // "") | if . == "" then "-" else . end }'
{{- end }}
{{- end -}}
