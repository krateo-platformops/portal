{{/* TWO RESTACTIONS, ONE DEFINITION. The state of /blueprints/onboard is declared here once and rendered as two RESTActions that differ only in which stages they declare:

       blueprint-onboard-state    the Kubernetes GETs only (record, startInstalled, startRecords, rollout, approverSettings, sbxRequest, sbxJob, sbxPod). It declares no
                                  endpointRef and no non-GET verb. This is the RESTAction every widget reads unless its data is a render result, so the server that resolves it can STORE its result and PUSH
                                  a change to a page that is open: a page left on the Sandbox step follows the run from Queued to its result with no reload.
       blueprint-onboard-render   everything the first one declares PLUS the three calls to the render service (resolve, validateInspect, validate: POSTs through endpointRef
                                  blueprint-render-endpoint). Only the widgets whose data is a render result read it (the Register step's chart lookup and the Validate step's
                                  checks); scripts/test-blueprint-onboard.py names them and proves each one depends on a render result and no other one does.

     WHY. snowplow never stores the result of a RESTAction that DECLARES any non-GET stage, whether or not that stage is dialled in a given request: an answer that is never stored
     can never be pushed to an open page. So one RESTAction holding the three POSTs made every widget that read it static, although eight of its eleven stages are plain reads. The
     split is general: it does not name a step, and nothing polls or reloads.

     THE FILTER IS THE SAME TEXT IN BOTH. It reads the three render results as `(.resolve // null)`, `(.validate // null)` and `(.validateInspect // null)`, so on `blueprint-onboard-state`,
     where those stages do not exist, they are absent exactly as they are on every step whose iterators select nothing. A widget that reads `blueprint-onboard-state` must therefore
     resolve to the same thing with or without a render result in its input (that is the rule that decides which RESTAction a widget reads, and the test holds it).

     Each define below is included by BOTH objects, so they cannot drift: `blueprint-onboarding.onboardStateStages` (the GETs), `blueprint-onboarding.onboardRenderStages` (the POSTs) and
     `blueprint-onboarding.onboardStateFilter`. `blueprint-onboarding.onboardState` writes one object from a dict: `root` (the chart's root context), `name`, `render` (true adds the POST stages). */}}
{{/* THE STATE OF /blueprints/onboard, step 1 (Register). Everything the page says is computed here.

     INPUT (the page's extras): `name` (the blueprint), `url` and `version` (the chart, typed), `step` and `run` (see steps 2 to 4). The name is derived from the chart URL's last segment
     when the form sends none.

     READS
       record   as the caller: the onboarding record `blueprint-record-<name>` in recordsNamespace (a GET through the fetchable guard). A record means
                the blueprint is registered: the page shows its pin and nothing else is asked.
       resolve  the chart, by the render service (POST /inspect through endpointRef blueprint-render-endpoint: a SHARED credential, never the caller's,
                which is why the page is admin-only by RBAC) as a pure function, only when there is a chart to look at and no record yet. It answers
                the chart's `metadata`, default `values`, `valuesSchema` and, for an OCI chart, `digest` (helm-render-service#31): the pin. /inspect pulls and loads the chart and RENDERS NOTHING and
                checks no values: a blueprint whose inputs are the tenant's (required, no default) is named and pinned like any other. (POST /render would refuse it on its own schema, with no digest.) A chart that cannot be fetched or loaded is
                DATA, not an error: the service answers 200 with `error`.

     STATE (`state`)
       form        nothing typed yet
       failed      the chart could not be resolved, or no digest came back: nothing is registered and nothing can be. `failure` says why; the
                   private-registry case is named, because the render service pulls anonymously only (public charts)
       resolved    the chart resolved to a digest and there is no record: Register is offered
       registered  a record exists: its pin and who and when

     STEP 2, VALIDATE (?step=validate, with a record): the PINNED chart (the record's chart.url and chart.version, at its default values) is
     rendered by the render service, whose answer says whether the chart renders and whether its default values match its own
     values.schema.json (helm validates them at render, verified against the service's Render). The service's `digest` must equal the
     record's chart.digest: if the tag has moved the chart is NOT the one pinned, and nothing is validated against it.
       validation.state   pending (not asked) | invalid | moved | valid | validated (the record already holds validated.digest == chart.digest)
       validation.errors  the schema errors one by one, or the render error verbatim; the checks the mockup draws are `checks`
     The digest is the pin. It is NEVER taken from the typed version: only from the render service's answer.

     STEP 3, SANDBOX TEST (?step=sandbox, with a record; ?run=<runId> is carried by the redirect after Run, and only it can tell an EXPIRED run from a never-run one). The page
     asks the platform for a run by creating the ConfigMap `run-<name>` in {{ .Values.sandboxNamespace }} (one data key, `blueprint`) as the caller, and then only READS: the request, the
     runner Job `sandbox-runner-<runId>` and the result in krateo-system/blueprint-rollout. There is no phase field; `sandbox.phase` is derived (docs/blueprint-sandbox.md of the
     blueprint-selfservice repo, "The flow", "RBAC for the person who starts a run", "The result"), runId = "r" + the first 12 hex digits of the request's UID:
       queued    the request exists, last-test does not name its run, and the runner Job has not started (absent, or no startTime and nothing active)
       running   the request exists, last-test does not name its run, and the Job has started
       done      last-test names the run; or, with no request and no ?run=, the latest recorded result when tested-digest is this chart's digest
       expired   the request is gone, ?run= names a run, and last-test does not name it (the teardown deletes the request only AFTER the write, so this is a write-back that never fired)
       none      nothing recorded for this digest
       unread    the rollout ConfigMap could not be read (not a 403/404), or last-test is not a shape the platform writes
     Only the LATEST result is shown. A result for another digest is not this chart's result: it is `none` here, and the Approve gate (below) says so. The approver groups
     are read as Approve reads them (blueprint-rollout-settings): a 403 on that ConfigMap is how the platform says "not an approver" (its Role names the approver groups only).
     STEP 4, APPROVE (?step=approve, with a record): ONE UPDATE of the record writes approved.by/at/version/digest/metering together. What the page
     says about it is `approval`, computed here from the record, the rollout ConfigMap and the approver-groups settings, and mirroring the record
     guard (docs/blueprint-rollout.md, The record and its guard, rules 14 to 18) so a person is not given a button the guard would refuse. The guard stays
     the authority: a refusal is shown from its prefix on.
       reads    rollout           krateo-system/blueprint-rollout, as the caller: `<name>.last-test` and `<name>.tested-digest` (written by the platform only)
                approverSettings  the read-only ConfigMap blueprint-rollout-settings in `settingsNamespace` (default krateo-system; blueprint-rollout >= 0.2.94 publishes it
                                  there, 0.2.91 to 0.2.93 in the records namespace), key `approverGroups`, a JSON array of group
                                  names (the blueprint-rollout chart publishes it from the groups its guard uses, so the page never hard-codes one)
       identity the caller's username AND groups come from snowplow, never from the browser: a widget that declares `identityContext: [username, groups]`
                has both folded into this RESTAction's dict from the authenticated JWT (snowplow resolvers/widgets/resolve.go, widgets.go IdentityExtras).
                `username` is the same value Register stamps as chart.by.
       view     approved   the record holds approved.* for THIS chart version, digest and metering: the summary, and Continue to Expose
                unknown    the approver groups could not be read (or are empty): nothing is offered, and the page says so
                waiting    the viewer is in none of the approver groups: no button, only a line naming the groups
                approve    the viewer is an approver: the card, the checks and the button (`can` says whether it is enabled)
       checks   in the guard's order, each with its reason: 16 the viewer did not submit this version (chart.by is present and is not the viewer), 17 the
                validated version and digest are the chart's, 18 the sandbox test passed for this digest (last-test starts with Passed, tested-digest is
                chart.digest). `reason` is the FIRST unmet one; the rows stop there. */}}
{{- define "blueprint-onboarding.onboardStateStages" }}
    {{/* The record is read by a LITERAL core path ("/api/v1/namespaces/<records>/configmaps/" + name), with the name checked as a DNS label by the
         iterator, so the derivation of the admin read role sees exactly which kind this page reads (a path built by the fetchable guard is
         "dynamic" to it and would leave an admin without cluster-admin unable to read the record). */}}
    - name: record
      dependsOn:
        name: ""
        iterator: >-
          [ . as $d | (($d.name // "") | tostring) as $n
            | select($n | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$") and (length <= 200))
            | { name: $n } ]
      path: ${ "/api/v1/namespaces/{{ .Values.recordsNamespace }}/configmaps/blueprint-record-" + .name }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: recordError
    {{/* WHO MAY SEE WHO REJECTED A VERSION: a person who may PATCH the onboarding records (the right an approver or a rejecter needs: the decision is ONE patch of the record written as the caller; a
         reader of the records has `get` only). Asked as the caller with an access stage, never by a group name. The name leaves the data for everyone else: no answer, or a failed stage, is no
         name. NAMESPACE: the records namespace (onboarding.recordsNamespace), the same the record is read from. */}}
    - name: mayDecide
      access:
        verb: patch
        group: ""
        resource: configmaps
        namespace: {{ .Values.recordsNamespace }}
      continueOnError: true
      errorKey: mayDecideError
    {{/* MAY THE CALLER REGISTER (create a record): asked beside mayDecide, which is the patch of a record. No dependsOn: no further round of reads. */}}
    - name: mayCreateRecord
      access:
        verb: create
        group: ""
        resource: configmaps
        namespace: {{ .Values.recordsNamespace }}
      continueOnError: true
      errorKey: mayCreateRecordError
    {{/* THE START STATE (ONB-2): with no blueprint chosen (no ?name=, no ?url=), the installed blueprints that were never onboarded. Two
         LITERAL reads as the caller, only on that route: the installed CompositionDefinitions and the onboarding records' names. Nothing
         else is read for them; a caller refused either gets the sentence for it, not an empty "all onboarded". */}}
    - name: startInstalled
      dependsOn:
        name: ""
        iterator: '[ select((((.name // "") | tostring) == "") and (((.url // "") | tostring) == "")) | { start: true } ]'
      path: /apis/core.krateo.io/v1alpha1/compositiondefinitions
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: startInstalledError
      filter: '[ .startInstalled.items[]? | { name: (.metadata.name // ""), namespace: (.metadata.namespace // ""), created: (.metadata.creationTimestamp // ""), url: (.spec.chart.url // ""), version: (.spec.chart.version // ""), repo: (.spec.chart.repo // ""), ready: (([ .status.conditions[]? | select(.type == "Ready") ][0].status) // "Unknown") } ]'
    - name: startRecords
      dependsOn:
        name: ""
        iterator: '[ select((((.name // "") | tostring) == "") and (((.url // "") | tostring) == "")) | { start: true } ]'
      path: /api/v1/namespaces/{{ .Values.recordsNamespace }}/configmaps
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: startRecordsError
      filter: '[ .startRecords.items[]? | select((.metadata.name // "") | startswith("blueprint-record-")) | { name: (.metadata.name | ltrimstr("blueprint-record-")), data: ((.data // {}) | with_entries(select(.key | test("^(chart[.](version|digest|archiveDigest|by|at|metering|usage)|validated[.](version|digest)|approved[.](version|digest|metering|usage)|rejected[.](by|at|version|digest|reason))$")))) } ]'
    {{/* The sandbox tests' results, for "Not finished yet": which registered blueprint failed its test and which waits for approval. Same route, same caller. A 404 is "no test
         component": nothing has been tested. Any other failure is said on the card. */}}
    - name: startRollout
      dependsOn:
        name: ""
        iterator: '[ select((((.name // "") | tostring) == "") and (((.url // "") | tostring) == "")) | { start: true } ]'
      path: /api/v1/namespaces/krateo-system/configmaps/blueprint-rollout
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: startRolloutError
    {{/* Step 4: the sandbox test's result, read by LITERAL core paths so the admin read role is derived from them. Only when asked (?step=approve) and
         registered. A 404 is "no test yet", not a failure. */}}
    - name: rollout
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | select((true) and ($d.record // null) != null) | { approve: true } ]
      path: /api/v1/namespaces/krateo-system/configmaps/blueprint-rollout
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: rolloutError
    - name: approverSettings
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | select(($d.record // null) != null) | { approve: true } ]
      path: /api/v1/namespaces/{{ .Values.settingsNamespace | default "krateo-system" }}/configmaps/{{ .Values.settingsName | default "blueprint-rollout-settings" }}
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: approverSettingsError
    {{/* Step 3: the sandbox request and its runner Job, read as the caller (the approver groups hold get/list/watch on configmaps and jobs in the sandbox namespace, by the
         blueprint-sandbox chart's Role krateo-sandbox-requester) by LITERAL core and batch paths. A 404 is "no request" / "no Job yet", never a failure. */}}
    - name: sbxRequest
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | (($d.name // "") | tostring) as $n
            | select((($d.step // "") | tostring | . == "sandbox" or . == "") and ($d.record // null) != null and ($n | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) and (length <= 200))
            | { name: $n } ]
      path: ${ "/api/v1/namespaces/{{ .Values.sandboxNamespace }}/configmaps/run-" + .name }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: sbxRequestError
    - name: sbxJob
      dependsOn:
        name: sbxRequest
        iterator: >-
          [ . as $d | (($d.sbxRequest.metadata.uid // "") | tostring | gsub("-"; "")) as $u
            | select(($d.sbxRequest.kind // "") == "ConfigMap" and ($u | test("^[0-9a-f]{12,}$")))
            | { runId: ("r" + $u[0:12]) } ]
      path: ${ "/apis/batch/v1/namespaces/{{ .Values.sandboxNamespace }}/jobs/sandbox-runner-" + .runId }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: sbxJobError
    {{/* The run's phase (installing, testing) and when it began: the runner records them as annotations of its own pod (blueprint-sandbox, "The phase"). The approver groups read pods of the sandbox
         namespace by the blueprint-sandbox Role krateo-sandbox-requester; the pod is read as a LIST with a labelSelector on the run id (the form snowplow watches, so a change of the pod reaches an open page by itself) and is narrowed to the run in jq again. A runner of an older platform records
         nothing, and the page then says "Running" with the elapsed time, never a phase nobody recorded. */}}
    - name: sbxPod
      dependsOn:
        name: sbxRequest
        iterator: >-
          [ . as $d | (($d.sbxRequest.metadata.uid // "") | tostring | gsub("-"; "")) as $u
            | select(($d.sbxRequest.kind // "") == "ConfigMap" and ($u | test("^[0-9a-f]{12,}$")))
            | { runId: ("r" + $u[0:12]) } ]
      path: ${ "/api/v1/namespaces/{{ .Values.sandboxNamespace }}/pods?labelSelector=krateo.io%2Fsandbox-run-id%3D" + .runId }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: sbxPodError
    {{/* The values a person typed for the test (_sandbox-values-contract.tpl): only their stamp is used here, to say whether the last pass still counts (Approve step, Sandbox step) and whether a save came after the run
         began. The approver groups hold get on the records namespace; a 404 is "none". Read on the Sandbox and Approve steps only. */}}
    - name: sbxTyped
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | (($d.name // "") | tostring) as $n
            | select(((($d.step // "") | tostring) == "sandbox" or (($d.step // "") | tostring) == "approve") and ($d.record // null) != null and ($n | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) and (length <= 200))
            | { name: $n } ]
      path: ${ "/api/v1/namespaces/{{ include "blueprint-onboarding.sv.ns" . }}/configmaps/{{ include "blueprint-onboarding.sv.prefix" . }}" + .name }
      verb: GET
      headers:
        - 'Accept: application/json'
      continueOnError: true
      errorKey: sbxTypedError
{{ include "blueprint-onboarding.prereqStages" . }}
{{- end }}
{{/* THE INPUTS A CHART LEAVES TO THE PERSON WHO INSTALLS IT. A chart whose values.schema.json requires a value it gives no default for (a repository name, a tenant) is correct: that value is typed at create time. The
     Validate step looks at what the chart is for (it is fetchable, it renders, its schema is valid), so it renders with a type-correct stand-in for each such input and SAYS so (`validation.placeholders`).
     A stand-in is only ever made for a REQUIRED property that neither the chart's default values nor its sandbox-values.yaml gives: it is the schema's own `default`, `const`, first `enum`, first `examples`
     entry, or the type's plain value (the string "placeholder", the number's minimum or 0, false, [] or {} with its own required properties filled the same way). A `$ref` into the schema's own `#/` is followed.
     Nothing here names a chart or a property; the helpers carry no single quote and no comment, so they can sit in a YAML block. The same text is included by the stage that renders and by the filter that reports. */}}
{{- define "blueprint-onboarding.placeholderDefs" -}}
def phRef($root): if type == "object" and has("$ref") and ((."$ref" | type) == "string") and (."$ref" | startswith("#/")) then (. as $s | ((try ($root | getpath($s."$ref"[2:] | split("/"))) catch {}) | if type == "object" then . else {} end) + ($s | del(."$ref"))) else . end;
def phType: (.type // (if (.properties // null) != null then "object" elif (.items // null) != null then "array" else "string" end)) | if type == "array" then ([ .[] | select(. != "null") ] | first // "null") else . end;
def phValue($root; $d): phRef($root) as $s | if ($s | type) != "object" or $d > 6 then null
  elif ($s | has("default")) then $s.default
  elif ($s | has("const")) then $s.const
  elif (($s.enum // []) | type) == "array" and (($s.enum // []) | length) > 0 then $s.enum[0]
  elif (($s.examples // []) | type) == "array" and (($s.examples // []) | length) > 0 then $s.examples[0]
  else ($s | phType) as $t
    | if $t == "object" then (($s.properties // {}) as $pr | reduce (($s.required // []) | if type == "array" then .[] else empty end) as $k ({}; . + { ($k): (($pr[$k] // {}) | phValue($root; $d + 1)) }))
      elif $t == "array" then (($s.minItems // 0) as $n | if $n > 0 then [ range(0; $n) | ($s.items // {}) | phValue($root; $d + 1) ] else [] end)
      elif $t == "integer" then ($s.minimum // (if ($s | has("exclusiveMinimum")) then ($s.exclusiveMinimum + 1) else 0 end) | floor)
      elif $t == "number" then ($s.minimum // (if ($s | has("exclusiveMinimum")) then ($s.exclusiveMinimum + 1) else 0 end))
      elif $t == "boolean" then false
      elif $t == "null" then null
      else ("placeholder" | . + ("x" * ((($s.minLength // 0) - length) | if . > 0 then . else 0 end))) end end;
def phSays: (has("default") or has("const") or ((.enum // []) | type == "array" and length > 0) or ((.examples // []) | type == "array" and length > 0));
def phNeeds($root; $sch; $v; $p; $d): ($sch | phRef($root)) as $s
  | if ($s | type) != "object" or $d > 6 or ($v | type) != "object" then []
    else (($s.properties // {}) | if type == "object" then . else {} end) as $pr
      | (($s.required // []) | if type == "array" then [ .[] | strings ] else [] end) as $req
      | [ ($pr | keys[]) as $k
          | (($pr[$k] // {}) | phRef($root)) as $ks
          | if ($v | has($k)) and $v[$k] != null then phNeeds($root; $pr[$k]; $v[$k]; $p + [$k]; $d + 1)
            elif ($req | index($k)) != null then
              (if ($ks | type) == "object" and ($ks | phSays | not) and (($ks | phType) == "string") and (($ks.pattern // null) | type) == "string" then [ { path: ($p + [$k]), pattern: $ks.pattern } ]
               else (phNeeds($root; $ks; {}; $p + [$k]; $d + 1)) as $kids | if ($kids | length) > 0 then $kids else [ { path: ($p + [$k]), value: ($ks | phValue($root; $d + 1)) } ] end end)
            else [] end ] | add // [] end;
def phNeedsOf($i; $sb): ($i.valuesSchema // null) as $sc | if ($sc | type) != "object" then [] else ((((($i.values // {}) | if type == "object" then . else {} end)) * $sb) as $eff | phNeeds($sc; $sc; $eff; []; 0)) end;
def phStandIns($i; $sb): [ phNeedsOf($i; $sb)[] | select(has("pattern") | not) ];
def phMissing($i; $sb): [ phNeedsOf($i; $sb)[] | select(has("pattern")) ];
def phValuesOf($i; $sb): (reduce phStandIns($i; $sb)[] as $x ({}; setpath($x.path; $x.value))) * $sb;
{{- end }}
{{- define "blueprint-onboarding.onboardRenderStages" }}
    {{/* The chart is looked at only when it was typed, is an OCI reference and no record exists. */}}
    {{/* A HELM-REPO CHART is resolved by the render service like an OCI one, and pinned by the sha256 of its .tgz archive the service answers as
         `archiveDigest` (the same pin core-provider enforces as spec.chart.archiveDigest, and the rollout guard and the sandbox take): the record carries the
         repository URL, the chart name, the version and chart.archiveDigest. */}}
    - name: resolve
      dependsOn:
        name: record
        iterator: >-
          [ ((.url // "") | tostring) as $u | select(($u | test("^oci://[^ ]+$|^https://[^/ ]+/[^ ]*[^/ ]$")) and (($u | endswith(".tgz")) | not) and ((($u | test("^https://[^/ ]+:[0-9]+/")) and (($u | test("^https://[^/ ]+:443/")) | not)) | not) and (((.version // "") | tostring) | test("^[0-9A-Za-z][0-9A-Za-z.+_-]*$")) and ((.record // null) == null)) ]
      endpointRef:
        name: blueprint-render-endpoint
        namespace: {{ .Release.Namespace }}
      path: /inspect
      verb: POST
      headers:
        - 'Content-Type: application/json'
      continueOnError: true
      errorKey: resolveError
      payload: '${ (.url | tostring) as $u | { chart: (if ($u | startswith("https://")) then { url: ($u | sub("/[^/]+/?$"; "")), repo: ($u | rtrimstr("/") | split("/") | last), version: (.version | tostring) } else { url: $u, version: (.version | tostring) } end) } | tojson }'
    {{/* A NEW VERSION of a registered blueprint (?name=<registered>&version=<other>): the same /inspect POST as `resolve`, for the version typed and the chart URL the RECORD holds (chart.url is
         immutable), only when a record exists and the version differs from the record's chart.version. The page then compares what it answers with the approved version (`update` in the state). */}}
    - name: resolveUpdate
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | (($d.name // "") | tostring) as $n
            | ([ ($d.record // empty) | [ . ] | flatten | .[] | objects | select(.kind == "ConfigMap" and .metadata.name == ("blueprint-record-" + $n)) ] | first // null) as $rec
            | select($rec != null)
            | ($rec.data // {}) as $r | (($r["chart.url"] // "") | tostring) as $u | (($d.version // "") | tostring) as $v
            | select(($u | test("^oci://[^ ]+$|^https://[^/ ]+/[^ ]*[^/ ]$")) and (($u | endswith(".tgz")) | not) and ($v | test("^[0-9A-Za-z][0-9A-Za-z.+_-]*$")) and $v != (($r["chart.version"] // "") | tostring))
            | { url: $u, version: $v } ]
      endpointRef:
        name: blueprint-render-endpoint
        namespace: {{ .Release.Namespace }}
      path: /inspect
      verb: POST
      headers:
        - 'Content-Type: application/json'
      continueOnError: true
      errorKey: resolveUpdateError
      payload: '${ (.url | tostring) as $u | { chart: (if ($u | startswith("https://")) then { url: ($u | sub("/[^/]+/?$"; "")), repo: ($u | rtrimstr("/") | split("/") | last), version: (.version | tostring) } else { url: $u, version: (.version | tostring) } end) } | tojson }'
    {{/* Step 2: the pinned chart, looked at first (POST /inspect: its sandbox-values.yaml, which names the values the Sandbox test installs with), then rendered with those values,
         only when asked (?step=validate) and registered. */}}
    - name: validateInspect
      dependsOn:
        name: record
        iterator: >-
          [ . as $d | select((($d.step // "") | tostring) == "validate" and ($d.record // null) != null)
            | ($d.record.data // {}) as $r
            | select((($r["chart.url"] // "") | test("^oci://[^ ]+$|^https://[^/ ]+/[^ ]*[^/ ]$")) and (($r["chart.version"] // "") != ""))
            | { url: $r["chart.url"], version: $r["chart.version"] } ]
      endpointRef:
        name: blueprint-render-endpoint
        namespace: {{ .Release.Namespace }}
      path: /inspect
      verb: POST
      headers:
        - 'Content-Type: application/json'
      continueOnError: true
      errorKey: validateInspectError
      payload: '${ .url as $u | { chart: (if ($u | startswith("https://")) then { url: ($u | sub("/[^/]+/?$"; "")), repo: ($u | rtrimstr("/") | split("/") | last), version: .version } else { url: $u, version: .version } end) } | tojson }'
    {{/* The render takes the chart's own sandbox-values.yaml as its values, the same file the Sandbox preflight reads. A file the Sandbox would refuse (oversize, not YAML, not a map) is not rendered: the page says so. */}}
    - name: validate
      dependsOn:
        name: validateInspect
        iterator: >-
          {{- include "blueprint-onboarding.placeholderDefs" . | nindent 10 }}
          [ . as $d | ($d.validateInspect // {}) as $i
            | select((($i.sandboxValuesStatus // "") | IN("present", "none")) and (($d.validateInspect.error // "") == ""))
            | ($d.record.data // {}) as $r
            | (($i.sandboxValues // {}) | if type == "object" then . else {} end) as $sb
            | select((phMissing($i; $sb) | length) == 0)
            | { url: $r["chart.url"], version: $r["chart.version"], values: phValuesOf($i; $sb) } ]
      endpointRef:
        name: blueprint-render-endpoint
        namespace: {{ .Release.Namespace }}
      path: /render
      verb: POST
      headers:
        - 'Content-Type: application/json'
      continueOnError: true
      errorKey: validateError
      payload: '${ .url as $u | { chart: (if ($u | startswith("https://")) then { url: ($u | sub("/[^/]+/?$"; "")), repo: ($u | rtrimstr("/") | split("/") | last), version: .version } else { url: $u, version: .version } end), values: .values } | tojson }'
{{- end }}
{{- define "blueprint-onboarding.onboardStateFilter" }}
    {{- include "portal.readFailureDefs" . | nindent 4 }}
    {{- include "marketplace.catalogDefs" . | nindent 4 }}
    {{- include "portal.marketplaceComponentDefs" . | nindent 4 }}
    {{- include "portal.marketplaceRequiredKinds" . | nindent 4 }}
    {{- include "blueprint-onboarding.prereqDefs" . | nindent 4 }}
    {{- include "blueprint-onboarding.placeholderDefs" . | nindent 4 }}
    {{- include "blueprint-onboarding.unfinishedDefs" . | nindent 4 }}
    {{- include "blueprint-onboarding.clearNoDef" . | nindent 4 }}
    {{/* WHERE THE SANDBOX RUN OF A BLUEPRINT STANDS, one definition for the Sandbox step and the registered card. */}}
    def phaseOf($absent; $unread; $req; $named; $kind; $started; $runId; $td; $cd):
      if $absent then "unavailable"
      elif $unread then "unread"
      elif $req != null then (if $named then (if $kind == "" then "unread" else "done" end) elif $started then "running" else "queued" end)
      elif $runId != "" then (if $named then (if $kind == "" then "unread" else "done" end) else "expired" end)
      elif $kind != "" and $td == $cd and $cd != "" then "done"
      else "none" end;
    def str: if type == "string" then . else "" end;
    def cm($k): ([ (.[$k] // empty) | [ . ] | flatten | .[] | objects | select(.kind == "ConfigMap") ] | first // null);
    {{/* THE TYPED VALUES, as the verdict sees them (_sandbox-values-contract.tpl): `current` is the platform's stamp of the saved values (`none` when there are none, `unknown` when the platform stamped none),
         `tested` is what the last test recorded about them (the key is named in the contract, an absent key counting as `none`). A pass counts only while they are equal; `changed` is false when the stamp is unknown (a platform
         that does not stamp does not check either). `at` is when they were saved, for "saved after the run began". */}}
    def typedOf($ro; $n):
      (cm("sbxTyped")) as $t
      | ((($t.data // {})["{{ include "blueprint-onboarding.sv.key" . }}"] // "") | if type == "string" then . else "" end) as $doc
      | (if $t == null or ($doc | gsub("[ \t\r\n]"; "")) == "" then "{{ include "blueprint-onboarding.sv.none" . }}" else ((($t.metadata.annotations // {})["{{ include "blueprint-onboarding.sv.annSha" . }}"] // "") | str | if . == "" then "unknown" else . end) end) as $cur
      | ((($ro[$n + "{{ include "blueprint-onboarding.sv.testedKey" . }}"] // "") | str) | if . == "" then "{{ include "blueprint-onboarding.sv.none" . }}" else . end) as $tst
      | { current: $cur, tested: $tst, changed: ($cur != "unknown" and $cur != $tst), used: ($tst != "{{ include "blueprint-onboarding.sv.none" . }}"),
          present: ($cur != "{{ include "blueprint-onboarding.sv.none" . }}"), at: ((($t.metadata.annotations // {})["{{ include "blueprint-onboarding.sv.annSetAt" . }}"] // "") | str) };
    {{- include "blueprint.gateDefs" . | nindent 4 }}
    {{/* THE GATE, THE APPROVER VIEW: the lines of a gate as plain text, and what changed against the approved gate. A capability is by NAME. Removing a capability or an
         operation is shown as weakening, in words. A view, never a rule. */}}
    def gateOf($s): if $s == "" then [] else ((try ($s | fromjson) catch []) | if type == "array" then [ .[] | objects | { capability: (.capability | str), acr: (.acr | str), "label": (.label | str), operations: [ (.operations // [])[]? | objects | (.group | str) + "/" + (.resource | str) + " " + ([ (.verbs // [])[]? | strings ] | join(",")) ], covers: [ (.covers // [])[]? | objects | ([ (.groups // [])[]? | strings ] | join(",")) + "/" + ([ (.resources // [])[]? | strings ] | join(",")) + " " + ([ (.verbs // [])[]? | strings ] | join(",")) ] } ] else [] end) end;
    def gateLine: .capability + " · " + .label + " · needs " + .acr + " · refuses " + (.operations | join("; ")) + " · its rules grant " + (.covers | join("; "));
    def gateParams: { capability: .capability, "label": .label, level: .acr, refuses: (.operations | join("; ")), grants: (.covers | join("; ")) };
    def gateStruct($s): if $s == "" then [] else ((try ($s | fromjson) catch []) | if type == "array" then [ .[] | objects | { capability: (.capability | str), acr: (.acr | str), label: (.label | str),
        protects: [ (.operations // [])[]? | objects | { resource: (.resource | str), group: (.group | str), verbs: [ (.verbs // [])[]? | strings ] } ],
        grants: [ (.covers // [])[]? | objects | (([ (.verbs // [])[]? | strings ])) as $vs | ((.resources // [])[]? | strings) as $r | { resource: $r, verbs: $vs } ] } ] else [] end) end;
    def gatePairs: [ .protects[] | .group + "/" + .resource as $r | .verbs[] | $r + " " + . ];
    def gateActions($new; $old; $cmp; $lvl):
      ($old | map({ key: .capability, value: . }) | from_entries) as $o | ($new | map({ key: .capability, value: . }) | from_entries) as $n
      | def lv($x): if $lvl == null then "unknown" elif ($lvl | index($x.acr)) == null then "unset" else "set" end;
        ( [ $new[] | . as $m | $o[.capability] as $p
            | (if ($cmp | not) then "" elif $p == null then "added" elif $p == $m then "" elif ((($p | gatePairs) - ($m | gatePairs)) | length) > 0 then "weaker" else "changed" end) as $d
            | $m + { diff: $d, level: lv($m), lvl: gLvl($m.acr) } ]
          + [ if $cmp then $old[] | select($n[.capability] == null) | . + { diff: "removed", level: lv(.), lvl: gLvl(.acr) } else empty end ] )
        | map(. + { rank: (if .diff == "weaker" then 0 elif .diff == "removed" then 1 elif .level == "unset" then 2 elif .diff == "changed" then 3 elif .diff == "added" then 4 else 5 end) })
        | sort_by(.rank);
    def gateDiff($old; $new):
      ($old | map({ key: .capability, value: . }) | from_entries) as $o | ($new | map({ key: .capability, value: . }) | from_entries) as $n
      | [ $new[] | select($o[.capability] == null) | { label: "Added", kind: "added", line: gateLine, note: "A new action the platform asks a stronger sign-in for.", noteKey: "app.blueprint-onboarding.approve.gate-added-note", textKey: "app.blueprint-onboarding.approve.gate-line-added", textParams: gateParams } ]
        + [ $old[] | select($n[.capability] == null) | { label: "Removed", kind: "removed", line: gateLine, note: "Weakened: this action no longer asks a stronger sign-in.", noteKey: "app.blueprint-onboarding.approve.gate-removed-note", textKey: "app.blueprint-onboarding.approve.gate-line-removed", textParams: gateParams } ]
        + [ $new[] | . as $m | $o[$m.capability] as $p | select($p != null and $p != $m)
            | { label: "Changed", kind: "changed", textKey: "app.blueprint-onboarding.approve.gate-line-changed", textParams: ($m | gateParams), line: ($m | gateLine), note: (if (($p.operations - $m.operations) | length) > 0 then "Weakened: it refuses fewer actions than before." else "" end),
                noteKey: (if (($p.operations - $m.operations) | length) > 0 then "app.blueprint-onboarding.approve.gate-changed-weaker" else "app.blueprint-onboarding.approve.gate-changed-before" end), noteParams: ($p | gateParams) } ];
    {{/* STEP 3, THE GLOSS: one plain line per reason the mockup draws (the approved mockup's S6 to S8), keyed by the code or its fixed prefix. A code it does not draw has NO gloss: the
         recorded reason is always shown beside it, as plain text (a runner's text, never markup), and the line is optional. */}}
    {{/* The catalog key of a check's result, and the count a "{n} errors" result carries. */}}
    def vresKey($r): if $r == "Pass" then "app.blueprint-onboarding.validate.result-pass" elif $r == "Not checked" then "app.blueprint-onboarding.validate.result-not-checked" elif $r == "1 error" then "app.blueprint-onboarding.validate.result-error" elif ($r | test("^[0-9]+ errors$")) then "app.blueprint-onboarding.validate.result-errors" elif $r == "The tag now points to another chart" then "app.blueprint-onboarding.validate.result-moved" else "" end;
    def vres: . + { resultKey: vresKey(.result), resultParams: { n: ((try (.result | capture("^(?<n>[0-9]+) errors?$") | .n) catch "") // "") } };
    def sbxGlossId($t):
      if $t == "deadline-exceeded" then "gloss-deadline"
      elif $t == "install:helm-failed" then "gloss-helm-failed"
      elif ($t | startswith("install:not-ready:")) then "gloss-not-ready"
      elif $t == "preflight:digest-moved" then "gloss-digest-moved"
      elif ($t | startswith("preflight:sandbox-values:")) then "gloss-sandbox-values"
      elif $t == "runner-failed" then "gloss-runner-failed"
      elif $t == "reason-malformed" then "gloss-reason-malformed"
      elif $t == "verdict-unavailable" then "gloss-verdict-unavailable"
      elif ($t | startswith("verdict:")) then "gloss-verdict-negative"
      elif ($t | startswith("install:contract:")) then (($t | ltrimstr("install:contract:")) as $id | if ($id | IN("parse","version-v2","sections-missing","rolemapping","capabilities","ticketing-queue","usage-metrics","health-https","descriptor-missing","descriptor-count","unknown")) then "gloss-contract-" + $id else "" end)
      else "" end;
    def sbxGloss($t):
      if $t == "deadline-exceeded" then "The run took longer than its deadline and was stopped."
      elif $t == "install:helm-failed" then "The blueprint could not be installed in the sandbox."
      elif ($t | startswith("install:not-ready:")) then "The blueprint was installed in the sandbox, but a workload did not become ready."
      elif $t == "preflight:digest-moved" then "The run stopped before installing: the chart at this version no longer matches the validated digest."
      elif ($t | startswith("preflight:sandbox-values:")) then "The run stopped before installing: the chart's values, with its sandbox-values.yaml, are not accepted. If the chart requires inputs it gives no value for, Validate lists them: give them in sandbox-values.yaml and register the new version."
      elif $t == "runner-failed" then "The sandbox runner itself failed, so the blueprint was not tested."
      elif $t == "reason-malformed" then "The run failed, but the reason it recorded could not be read."
      elif $t == "verdict-unavailable" then "The blueprint installed, but the run could not get a verdict."
      elif ($t | startswith("verdict:")) then "The blueprint installed, but the run's verdict was negative."
      elif ($t | startswith("install:contract:")) then (($t | ltrimstr("install:contract:")) as $id | (if false then ""
          elif $id == "parse" then "blueprintContract.yaml must be present and be one YAML mapping." elif $id == "version-v2" then "The contract version must be v2." elif $id == "sections-missing" then "Every contract section must be present: version, blueprint, identity, roleMapping, capabilities, sso, usage, health, tagging, ticketing." elif $id == "rolemapping" then "roleMapping needs at least one entry; each maps a nativeRole to a predefined role or a declared capability." elif $id == "capabilities" then "capabilities needs at least one entry; aggregateTo may name only the predefined roles." elif $id == "ticketing-queue" then "ticketing.routing.queue is required, so no ticket lands unrouted." elif $id == "usage-metrics" then "usage.metrics needs at least one metric, each with a unique lowercase name, a unit and a kind (gauge, counter or capacity)." elif $id == "health-https" then "A health endpoint must use https://." elif $id == "descriptor-missing" then "The chart ships no contract descriptor." elif $id == "descriptor-count" then "The chart ships more than one contract descriptor." elif $id == "unknown" then "The contract was refused for a reason the platform could not classify. A platform operator can read the reason in the test run's log."
          else "" end) | if . == "" then "" else "Platform's explanation: " + . end)
      else "" end;
    def kindOf($k; $kind): ([ (.[$k] // empty) | [ . ] | flatten | .[] | objects | select(.kind == $kind) ] | first // null);
    {{/* A LIST is named by the service that answers: snowplow makes "PodsList" from the plural (listenvelope.KindFor), the API server says "PodList". The stage reads ONE fixed path, so the apiVersion is already known; either name is this list. (portal-agents agents-policy-formdef knows the same naming: "NamespacesList".) */}}
    def listOf($k; $kinds): ([ (.[$k] // empty) | [ . ] | flatten | .[] | objects | select(.kind as $x | ($kinds | index($x)) != null) ] | first // null);
    {{/* A digest as the mockup writes it: "sha256:" and the first four hex digits, an ellipsis, the last four. Anything else is shown as it came. */}}
    def shortDigest: if type == "string" and test("^sha256:[0-9a-f]{12,}$") then .[0:11] + "…" + .[-4:] else . end;
    def codes($e): [ $e | .[]? | objects | .code // empty ];
    {{/* THE CONTRACT PROOF (docs/blueprint-contract.md, "The tested-contract key"): `<name>.tested-contract` is absent (never tested with the contract), "" (the latest stamped run failed) or "v2" (proven for `<name>.tested-digest`).
         It means "proven" ONLY next to a tested-digest equal to the digest asked about. state: off (the record has not opted in), proven, failed (the key is empty for this digest), never (absent, or for another digest), unknown (the rollout ConfigMap could not be read). */}}
    def proofOf($d; $ro; $name; $unreadAny):
      (($d["contract.version"] // "") | str) as $v
      | ((($d["chart.digest"] // $d["chart.archiveDigest"] // "")) | str) as $cd
      | (($ro[$name + ".tested-digest"] // "") | str) as $td
      | ($ro | has($name + ".tested-contract")) as $has
      | (($ro[$name + ".tested-contract"] // "") | str) as $tc
      | { opted: ($v == "v2"), value: $v,
          state: (if $v != "v2" then "off" elif $unreadAny then "unknown" elif $has and $tc == "v2" and $td == $cd and $cd != "" then "proven" elif $has and $tc == "" and $td == $cd and $cd != "" then "failed" else "never" end) };
    def proofText($p): if $p.state == "proven" then "v2 proven · for this digest" elif $p.state == "never" then "v2 declared, not proven · Never tested with the contract." elif $p.state == "failed" then "v2 not proven · The last contract test failed." else null end;
    {{/* WHO THE VIEWER IS to the approver groups (blueprint-rollout-settings, as Approve reads them): approver, other (a 403 on the settings, which only the approver groups may read, or groups that do not include the viewer's) or unknown. */}}
    def approverRole:
      (cm("approverSettings") | (.data // {})) as $set
      | ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end) as $mine
      | ((try (($set["approverGroups"] // "") | fromjson) catch null) | if type == "array" then [ .[] | strings ] else [] end) as $ap
      | ([ $ap[] | select(. as $g | ($mine | map(select(. == $g)) | length) > 0) ] | length > 0) as $is
      | (codes(.approverSettingsError) | index(403) != null) as $forb
      | if $is then "approver" elif $forb or ($ap | length) > 0 then "other" else "unknown" end;
    {{/* A step that did not answer says its CLASS (portal.readFailureDefs), never the message: a transport error carries the whole request. */}}
    def failedSay($e; $what): ($e | errCause) as $c | if $c == "" then "" else $what + " did not answer (" + $c + ")" end;
    {{/* THE RENDER SERVICE'S OWN WORDS. The three render stages call only that service, and it refuses a request it will not answer with a 4xx whose body is its own sentence (`{"error": "..."}`: a bad body, a bad release
         name), which snowplow leaves under the errorKey. That sentence is the service's answer, not a transport error: it carries no request, address or query, so the page shows it. A 401, a 403, a 404, a 408 and a 429 are
         about the caller or the path, and a 5xx or a transport string can carry the request (test-no-raw-error-text.py): those stay a class, as before. */}}
    def serviceSay($e): ([ $e | if type == "array" then .[] else . end | select(type == "object") | select((((.code // 0) | tonumber? // 0)) as $c | $c >= 400 and $c < 500 and ([401, 403, 404, 408, 429] | index($c)) == null) | (.message // .error // "") | strings | select(. != "") ] | unique | join("; "));
    def failedSayService($e; $what): serviceSay($e) as $m | if $m != "" then $m else failedSay($e; $what) end;
    {{/* THE CONTRACT OPT-IN as text, one wording for the Register card and the Approve facts. */}}
    def contractText($v): if $v == "v2" then "Opted in to v2" elif $v == "" then "Not opted in" else "Not opted in · the record says \"" + $v + "\"" end;
    {{/* The same states as message keys (a message for the person, no field names): [key, params]. */}}
    def contractKey($v; $never): if $v == "v2" then (if $never then ["app.blueprint-onboarding.contract.state-v2-unproven", {}] else ["app.blueprint-onboarding.contract.state-v2", {}] end) elif $v == "" then ["app.blueprint-onboarding.contract.state-none", {}] else ["app.blueprint-onboarding.contract.state-other", { value: $v }] end;
    def errmsg($e): if $e == null then "" else ([ $e | if type == "array" then .[] else . end | if type == "object" then (.message // .reason // tojson) else tostring end ] | map(select(. != "")) | unique | join("; ")) end;
    {{/* THE STEP A RECORD STILL NEEDS (validate, sandbox or approve), by unfinishedOf's own rules, for a record holding $data: a write says where the page goes next, never the address it was made from. */}}
    def nextStepOf($n; $data): ([ unfinishedOf([ { name: $n, data: $data } ]; (cm("rollout") | (.data // {})); (errmsg(.rolloutError) != "" and ((.rolloutError | [ .[]? | objects | .code // empty ] | index(404)) == null)); ((.username // "") | str))[] ] | first | .step) // "approve";
    {{/* THE DECLARED USAGE (record rules 22 to 25): `chart.usage` is a compact JSON array of {name, unit, kind} strings, sorted by name, written by Register; `approved.usage` is the
         copy an approval carries. Both are shown as PLAIN TEXT lines "name · unit · kind" (a field is projected through `str`, so only strings leave this filter, whatever the
         string held). A value that is not such an array counts as none: the guard refuses it on write, and the card never invents a meter. The difference against the approved
         version is by NAME: the same name with another unit or kind is Changed, a rename is Removed plus Added. It is a view, never a rule: it changes nothing Approve does. */}}
    def usageOf($s): if $s == "" then [] else ((try ($s | fromjson) catch []) | if type == "array" then [ .[] | objects | { name: (.name | str), unit: (.unit | str), kind: (.kind | str) } ] else [] end) end;
    def usageLine: .name + " · " + .unit + " · " + .kind;
    def usageDiff($old; $new):
      ($old | map({ key: .name, value: . }) | from_entries) as $o | ($new | map({ key: .name, value: . }) | from_entries) as $n
      | [ $new[] | select($o[.name] == null) | { label: "Added", kind: "added", line: usageLine, textKey: "app.blueprint-onboarding.approve.usage-line-added", textParams: { line: usageLine }, note: "New meter: it's billed only once the price list includes it.", noteKey: "app.blueprint-onboarding.value.usage-new-meter" } ]
        + [ $old[] | select($n[.name] == null) | { label: "Removed", kind: "removed", line: usageLine, textKey: "app.blueprint-onboarding.approve.usage-line-removed", textParams: { line: usageLine }, note: "" } ]
        + [ $new[] | . as $m | $o[$m.name] as $p | select($p != null and $p != $m)
            | ($p.unit != $m.unit) as $uc | ($p.kind != $m.kind) as $kc
            | { label: "Changed", kind: "changed", line: ($m.name + ": " + ([ (if $uc then "unit was " + $p.unit + ", now " + $m.unit else empty end), (if $kc then "kind was " + $p.kind + ", now " + $m.kind else empty end) ] | join("; "))), note: "",
                textKey: (if $uc and $kc then "app.blueprint-onboarding.approve.usage-line-changed-both" elif $uc then "app.blueprint-onboarding.approve.usage-line-changed-unit" else "app.blueprint-onboarding.approve.usage-line-changed-kind" end),
                textParams: { name: $m.name, unitFrom: $p.unit, unitTo: $m.unit, kindFrom: $p.kind, kindTo: $m.kind } } ];
    {{/* THE DECLARATIONS A CHART MAKES AT REGISTER (render service >= 0.7.0 answers `values`, the chart's defaults, and `annotations`, Chart.yaml's, both always present).
         METERING is the annotation `krateo.io/metering`: adapter or host. ABSENT means NO chart.metering key on the record (the guard reads absent as host; one representation per declaration,
         as the record contract describes: absent = host); any other value refuses Register.
         USAGE is `blueprintContract.usage.metrics[]` of the default values, or the legacy `serviceContract.usage.metrics` only when it is the only contract key. It is validated exactly as the
         record guard does (blueprint-rollout >= 0.2.98, rule 22) and Register is refused with ONE message, the first problem, in this order: (a) the contract's rules (name
         ^[a-z0-9]+([._][a-z0-9]+)*$, unit not empty, kind gauge|capacity|counter), (b) the record's limits (1 to 200 meters, name at most 128 characters, unit [A-Za-z0-9._/%{}-]{1,32}),
         (c) a name twice, (d) both contract generations present. A refusal records nothing. Only then is the record's string built, by hand and not with `tojson`: the gojq snowplow pins
         (krateo-platformops/gojq v0.13.1, encoder.go encodeObject, which sorts an object's keys) would write kind, name, unit; the validated name and unit have nothing to escape. */}}
    def rf($k; $p; $t): { k: $k, p: $p, t: $t };
    def shortText: tostring | if length > 64 then .[0:64] + "…" else . end;
    def usageRefusal($v):
      (($v.blueprintContract // null) | type == "object") as $hasB
      | (($v.serviceContract // null) | type == "object") as $hasS
      | (if $hasB then $v.blueprintContract elif $hasS then $v.serviceContract else null end) as $c
      | (if $c == null then null else ($c.usage // null) end) as $u
      | (if ($u | type) == "object" and ($u | has("metrics")) then $u.metrics else null end) as $ms
      | (if ($ms | type) == "array" then $ms else [] end) as $list
      | ([ $list | to_entries[] | select((.value | type) == "object") ]) as $objs
      | def mlabel($i): "Usage meter " + (($i + 1) | tostring) + (if ((.name // null) | type) == "string" and .name != "" then " (" + (.name | shortText) + ")" else "" end);
        def mp($i): { n: ($i + 1), name: (if ((.name // null) | type) == "string" then (.name | shortText) else "" end), named: (if ((.name // null) | type) == "string" and .name != "" then "yes" else "no" end) };
        ([ (if $ms != null and ($ms | type) != "array" then rf("app.blueprint-onboarding.refuse.usage-metrics-not-list"; {}; "The chart's usage.metrics must be a list of meters.") else empty end),
           ($list | to_entries[] | .key as $i | .value as $m
            | if ($m | type) != "object" then rf("app.blueprint-onboarding.refuse.usage-meter-not-object"; { n: ($i + 1) }; "Usage meter " + (($i + 1) | tostring) + " must be an object with a name, a unit and a kind.")
              else ($m | mlabel($i)) as $l
                   | (if (($m.name | type) != "string" or $m.name == "") then rf("app.blueprint-onboarding.refuse.usage-name-required"; ($m | mp($i)); $l + ": name is required.") elif ($m.name | test("^[a-z0-9]+([._][a-z0-9]+)*$")) then empty else rf("app.blueprint-onboarding.refuse.usage-name-format"; ($m | mp($i)); $l + ": name must be lowercase letters and digits, joined by . or _.") end),
                     (if (($m.unit | type) == "string" and $m.unit != "") then empty else rf("app.blueprint-onboarding.refuse.usage-unit-required"; ($m | mp($i)); $l + ": unit is required.") end),
                     (if ($m.kind | IN("gauge", "capacity", "counter")) then empty else rf("app.blueprint-onboarding.refuse.usage-kind-invalid"; ($m | mp($i)); $l + ": kind must be gauge, capacity or counter.") end) end),
           (if $ms != null and ($list | length) < 1 then rf("app.blueprint-onboarding.refuse.usage-none"; {}; "Usage has no meters. Declare at least 1, or remove usage.") elif $ms != null and ($list | length) > 200 then rf("app.blueprint-onboarding.refuse.usage-too-many"; { count: ($list | length) }; "Usage has " + (($list | length) | tostring) + " meters. The most allowed is 200.") else empty end),
           ($objs[] | .key as $i | .value as $m | ($m | mlabel($i)) as $l
            | (if (($m.name | type) == "string" and ($m.name | length) > 128) then rf("app.blueprint-onboarding.refuse.usage-name-too-long"; ($m | mp($i)); $l + ": name must be at most 128 characters.") else empty end),
              (if (($m.unit | type) == "string" and ($m.unit | test("^[A-Za-z0-9._/%{}-]{1,32}$"))) then empty else rf("app.blueprint-onboarding.refuse.usage-unit-format"; (($m | mp($i)) + { chars: ". _ / % { } -" }); $l + ": unit must be 1 to 32 characters: letters, digits and . _ / % { } -.") end)),
           ([ $objs[] | .key as $i | .value.name as $n | select(($n | type) == "string") | ([ $objs[] | select(.value.name == $n) | .key ] | first) as $first | select($first < $i) | rf("app.blueprint-onboarding.refuse.usage-name-twice"; { first: ($first + 1), n: ($i + 1), name: ($n | shortText) }; "Usage meters " + (($first + 1) | tostring) + " and " + (($i + 1) | tostring) + " are both named " + ($n | shortText) + ". Each name can appear once.") ] | first // empty),
           (if $hasB and $hasS then rf("app.blueprint-onboarding.refuse.usage-both-contracts"; {}; "The chart has both blueprintContract and serviceContract. Keep blueprintContract (serviceContract is the older contract).") else empty end) ] | first // null);
    def usageString($v):
      ((($v.blueprintContract // null) | type == "object")) as $hasB
      | (if $hasB then $v.blueprintContract else ($v.serviceContract // null) end) as $c
      | (if ($c | type) == "object" and (($c.usage // null) | type) == "object" then ($c.usage.metrics // null) else null end) as $ms
      | if ($ms | type) != "array" then ""
        else "[" + ([ [ $ms[] | select(type == "object") ] | sort_by(.name | tostring)[] | "{\"name\":" + (.name | tojson) + ",\"unit\":" + (.unit | tojson) + ",\"kind\":" + (.kind | tojson) + "}" ] | join(",")) + "]" end;
    ((.url // "") | tostring) as $url
    | ((.version // "") | tostring) as $ver
    | (($url | test("^https://[^/ ]+/[^ ]*[^/ ]$")) and ($url | endswith(".tgz") | not)) as $isRepo
    | ((.name // "") | tostring | if . != "" then . else ($url | rtrimstr("/") | split("/") | (last // "") | split(":") | (.[0] // "")) end) as $name
    | ($name | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$") and (length <= 200)) as $nameOk
    | ([ (.record // empty) | [ . ] | flatten | .[] | objects | select(.kind == "ConfigMap" and .metadata.name == ("blueprint-record-" + $name)) ] | first // null) as $rec
    {{/* THE RECORD READ: `record` is a GET by name, so a 404 is "no record" (the registration form is right) and any other failure is "could not be read". Treating a failed read as "no record" would offer to register a blueprint that may already be registered, so it is its own state, `unread`, with no form and no request button. 403 says the role cannot read it; anything else offers Try again. */}}
    | ((.recordError | errCause) != "" and (notServed(.recordError) | not)) as $recUnread
    | ((.recordError | readCauseKind) == "denied") as $recDenied
    | ((.resolve // null) | if type == "object" then . else {} end) as $r
    | (($r.error // "") | str) as $svcErr
    | (if $svcErr != "" then $svcErr else failedSayService(.resolveError; "The chart service") end) as $err0
    {{/* The answer must carry the chart's values as an object ({} for a chart with no values.yaml); otherwise the look-up has failed. */}}
    | (if $err0 == "" and ($r | length) > 0 and (($r.values | type) != "object") then "The chart's values couldn't be read. Try again; if it stays like this, check the chart's values.yaml." else $err0 end) as $err
    | (if $isRepo then (($r.archiveDigest // "") | str | ascii_downcase | if test("^[a-f0-9]{64}$") then "sha256:" + . else . end | if test("^sha256:[a-f0-9]{64}$") then . else "" end) else (($r.digest // "") | str) end) as $digest
    | (($r.values // {}) | if type == "object" then . else {} end) as $vals
    | ((($r.metadata // {}).annotations // {}) | if type == "object" then . else {} end) as $ann
    | ($ann["krateo.io/metering"] // null) as $metRaw
    | (if $metRaw == null or $metRaw == "adapter" or $metRaw == "host" then null else rf("app.blueprint-onboarding.refuse.metering-annotation"; {}; "The chart's krateo.io/metering annotation must be adapter or host.") end) as $metErr
    | (usageRefusal($vals)) as $useErr
    | (gateModel($vals)) as $gm
    | (($r.plural // "") | str) as $gPlural
    | ((($r.crds // null) | type) == "array") as $gHasCrds
    | (gateGroupsOf($r.crds; "composition.krateo.io")) as $gGroups
    | (cm("approverSettings") | (.data // {}) | .gatedActionLevels // null | if type == "string" then (try fromjson catch null) else null end | if type == "array" and all(.[]; type == "string") then . else null end) as $gLevels
    | (if gateBadShape($vals) then rf("app.blueprint-onboarding.refuse.title-gate"; {}; "The chart declares a gate that is not valid")
       elif ($gm | length) == 0 then null
       elif ($gPlural == "" or ($gHasCrds | not)) then rf("app.blueprint-onboarding.refuse.gate-service-old"; {}; "The chart service did not report the blueprint's resource or the CRDs the chart ships (an older version), so the gate can't be checked. A chart without a gate is not affected.")
       else gateFirstRefusal($gm; $gLevels; $gPlural; $gGroups) end) as $gateErr
    | (if ($gm | length) > 0 and $gateErr == null then { gate: gateString($gm), resource: $gPlural, groups: gateGroupsNamed($gm; $gGroups) } else { gate: "", resource: "", groups: "" } end) as $gdecl
    | (if $metErr != null then { title: "The chart declares a metering that is not valid", titleKey: "app.blueprint-onboarding.refuse.title-metering", message: $metErr.t, messageKey: $metErr.k, messageParams: $metErr.p } elif $useErr != null then { title: "The chart declares a usage that is not valid", titleKey: "app.blueprint-onboarding.refuse.title-usage", message: $useErr.t, messageKey: $useErr.k, messageParams: $useErr.p } elif $gateErr != null then { title: "This chart cannot be registered", titleKey: "app.blueprint-onboarding.refuse.title-cannot-register", message: $gateErr.t, messageKey: $gateErr.k, messageParams: $gateErr.p } else null end) as $refuse
    | ($isRepo and (($url | capture("^https://(?<h>[^/ ]+)").h) | (test(":[0-9]+$") and (test(":443$") | not)))) as $portBad
    | ($url != "" and ($url | test("^oci://[^ ]+$") | not) and ($isRepo | not)) as $notOci
    | (if $rec != null then "registered"
       elif $recUnread then "unread"
       elif $url == "" and $ver == "" then "form"
       elif $notOci or $portBad or ($ver == "") or ($url == "") or ($nameOk | not) or $err != "" then "failed"
       elif $digest == "" then "failed"
       elif $refuse != null then "failed"
       else "resolved" end) as $state
    | ($err | test("unauthori[sz]ed|denied|authentication required|\\b40[13]\\b|forbidden|requires? auth"; "i")) as $private
    {{/* THE UPDATE (a new version of a registered blueprint): computed from the record, the answer of `resolveUpdate` and the typed `version`. It compares the NEW chart with the approved
         version (approved.*), never with chart.*, which holds what was last submitted. Rows on main: the usage meters and the metering (Removed first, then Changed, then Added: the order is the
         server's), each with what it was and what it is. Critical actions are compared on Approve (approved.gate), not here; kinds and inputs are not compared, see the test. `submit` is the data the write carries: chart.version, the digest, chart.by (the caller) and the usage, metering and critical actions (chart.gate, chart.resource, chart.groups) of the new chart; chart.at is added by the Form at
         click time. A key the record holds and the new chart no longer declares is written null (a merge-patch delete), because the guard cannot see a leftover (chart.gate is written `[]` instead where the guard wants it said, see $uNone), and so is every
         rejected.* key (a new submission removes the earlier rejection). */}}
    | (($rec.data // {}) as $ud
       | (($ud["chart.url"] // "") | str) as $uurl
       | (($uurl | test("^https://[^/ ]+/[^ ]*[^/ ]$")) and ($uurl | endswith(".tgz") | not)) as $uRepo
       | ((.resolveUpdate // null) | if type == "object" then . else {} end) as $ur
       | (($ur.error // "") | str) as $uSvc
       | (if $uSvc != "" then $uSvc else failedSayService(.resolveUpdateError; "The chart service") end) as $uErr0
       | (if $uErr0 == "" and ($ur | length) > 0 and (($ur.values | type) != "object") then "The chart's values couldn't be read, so nothing was submitted. Try again; if it stays like this, check the chart's values.yaml." else $uErr0 end) as $uErr
       | (if $uRepo then (($ur.archiveDigest // "") | str | ascii_downcase | if test("^[a-f0-9]{64}$") then "sha256:" + . else . end | if test("^sha256:[a-f0-9]{64}$") then . else "" end) else (($ur.digest // "") | str) end) as $uDigest
       | (($ur.values // {}) | if type == "object" then . else {} end) as $uVals
       | ((($ur.metadata // {}).annotations // {}) | if type == "object" then . else {} end) as $uAnn
       | ($uAnn["krateo.io/metering"] // null) as $uMetRaw
       | (if $uMetRaw == null or $uMetRaw == "adapter" or $uMetRaw == "host" then null else rf("app.blueprint-onboarding.refuse.metering-annotation"; {}; "The chart's krateo.io/metering annotation must be adapter or host.") end) as $uMetErr
       | (usageRefusal($uVals)) as $uUseErr
       | (gateModel($uVals)) as $uGm
       | (($ur.plural // "") | str) as $uPlural
       | ((($ur.crds // null) | type) == "array") as $uHasCrds
       | (gateGroupsOf($ur.crds; "composition.krateo.io")) as $uGroups
       | (cm("approverSettings") | (.data // {}) | .gatedActionLevels // null | if type == "string" then (try fromjson catch null) else null end | if type == "array" and all(.[]; type == "string") then . else null end) as $uLevels
       | (if gateBadShape($uVals) then rf("app.blueprint-onboarding.refuse.title-gate"; {}; "The chart declares a gate that is not valid")
          elif ($uGm | length) == 0 then null
          elif ($uPlural == "" or ($uHasCrds | not)) then rf("app.blueprint-onboarding.refuse.gate-service-old"; {}; "The chart service did not report the blueprint's resource or the CRDs the chart ships (an older version), so the gate can't be checked. A chart without a gate is not affected.")
          else gateFirstRefusal($uGm; $uLevels; $uPlural; $uGroups) end) as $uGateErr
       {{/* A VERSION WITHOUT CRITICAL ACTIONS SAYS SO: while approved.gate names an action, the record guard (its rule 74) wants chart.gate `[]` from a chart that declares none, and refuses the key left out.
            A guard before that rule refuses `[]` and wants the key gone. The guard's own chart says which one it is: it writes the key `activeRules` in its settings ConfigMap from the release that brought rule 74 on,
            whatever is switched on, and never before. Settings that could not be read say neither, so nothing is submitted and the page says why. `$uNone`: "" (the key goes, or was never there), say, unread. */}}
       | (cm("approverSettings")) as $uSet
       | (if ($uGm | length) > 0 or $uGateErr != null or (($ud["approved.gate"] // "") | str | IN("", "[]")) then ""
          elif $uSet == null then "unread"
          elif (($uSet.data // {}) | has("activeRules")) then "say"
          else "" end) as $uNone
       | (if ($uGm | length) > 0 and $uGateErr == null then { "chart.gate": gateString($uGm), "chart.resource": $uPlural, "chart.groups": gateGroupsNamed($uGm; $uGroups) } else { "chart.gate": (if $uNone == "say" then "[]" else "" end), "chart.resource": "", "chart.groups": "" } end) as $uDecl
       | (($ud["chart.digest"] // $ud["chart.archiveDigest"] // "") | str) as $curDigest
       | (if $uMetErr != null then { title: "The chart declares a metering that is not valid", message: $uMetErr.t } elif $uUseErr != null then { title: "The chart declares a usage that is not valid", message: $uUseErr.t } elif $uGateErr != null then { title: "The chart declares a gate that is not valid", message: $uGateErr.t, messageKey: $uGateErr.k, messageParams: $uGateErr.p }
          elif $uNone == "unread" and $uDigest != "" and $uDigest != $curDigest then { title: "", message: "The approved version has critical actions and this version has none. The platform’s approval settings couldn’t be read, so nothing was submitted. Try again, or ask a person who can approve blueprints to submit it.", messageKey: "app.blueprint-onboarding.newversion.no-actions-unread", messageParams: {} }
          else null end) as $uRefuse
       | (($ud["chart.version"] // "") | str) as $from
       | (($ud["approved.version"] // "") | str) as $av
       | (($ud["approved.digest"] // "") | str) as $ad
       | usageOf(($ud["approved.usage"] // "") | str) as $aUse
       | usageOf(usageString($uVals)) as $nUse
       | ((($ud["approved.metering"] // "") | str | if . == "" then "host" else . end)) as $aMet
       | ((if $uMetRaw == null then "host" else $uMetRaw end)) as $nMet
       | (if $ad == "" then [] else
            (($aUse | map({ key: .name, value: . }) | from_entries) as $o | ($nUse | map({ key: .name, value: . }) | from_entries) as $n
             | def both($m): $m.unit + " · " + $m.kind;
               def part($p; $m): if $p.unit != $m.unit and $p.kind != $m.kind then both($p) elif $p.unit != $m.unit then $p.unit else $p.kind end;
               def partNow($p; $m): if $p.unit != $m.unit and $p.kind != $m.kind then both($m) elif $p.unit != $m.unit then $m.unit else $m.kind end;
               [ $aUse[] | select($n[.name] == null) | { kind: "Removed", item: "meter", name: .name, was: both(.), now: null } ]
               + [ $nUse[] | . as $m | $o[$m.name] as $p | select($p != null and $p != $m) | { kind: "Changed", item: "meter", name: $m.name, was: part($p; $m), now: partNow($p; $m) } ]
               + (if $aMet != $nMet then [ { kind: "Changed", item: "metering", name: "", was: $aMet, now: $nMet } ] else [] end)
               + [ $nUse[] | select($o[.name] == null) | { kind: "Added", item: "meter", name: .name, was: null, now: both(.), note: "newMeter" } ]
             | sort_by(if .kind == "Removed" then 0 elif .kind == "Changed" then 1 else 2 end)) end) as $rows
       {{/* WHAT THE COMPARISON DOES NOT COVER, said on the page so that nobody reads "nothing else changed" into a table of meters: each further part is ONE line here, with the record key the approved side
            is read from (written when a version is approved) and `computed`, true once the rows for it exist in $rows above. A part is listed as not compared while the record has no key for it OR its rows
            are not built yet; it leaves the list by itself when both hold. The critical actions are the exception to "here": once approved.gate exists, Approve compares them row by row, so `gate` is not listed (the sentence says the approved version has no record of them, which would be false). The listed ids are in this order (gate, kinds, inputs): the sentence's catalog message selects on them in this form. */}}
       | ([ { id: "gate", key: "approved.gate", computed: ($ud["approved.gate"] != null) }, { id: "kinds", key: "approved.resource", computed: false }, { id: "inputs", key: "approved.inputs", computed: false } ]
          | map(select(($ud[.key] == null) or (.computed | not)) | .id)) as $notCompared
       | ($rec != null and ((.version // "") | tostring) != "" and (((.version // "") | tostring) != $from)) as $on
       | (if ($on | not) then "none"
          elif $uErr != "" or $uDigest == "" or $uRefuse != null then "failed"
          elif $uDigest == $curDigest then "same"
          else "resolved" end) as $uState
       | { show: $on,
           state: $uState,
           from: $from,
           to: ((.version // "") | tostring),
           digest: (if $uState == "resolved" then $uDigest else "" end),
           approved: { version: $av, digest: $ad },
           rows: (if $uState == "resolved" then $rows else [] end),
           count: (if $uState == "resolved" then ($rows | length) else 0 end),
           notCompared: (if $uState == "resolved" and $ad != "" then $notCompared else [] end),
           failure: (if $uState != "failed" then null
                     elif $uErr != "" then { title: "The chart could not be resolved", summary: "Nothing was submitted. Check the version, then try again.", detail: $uErr }
                     elif $uRefuse != null then { title: $uRefuse.title, summary: $uRefuse.message, detail: "" } + (if $uRefuse.messageKey then { summaryKey: $uRefuse.messageKey, summaryParams: $uRefuse.messageParams } else {} end)
                     else { title: "The chart has no digest to pin", summary: "The render service did not return the chart's digest, so it cannot be pinned. Nothing was submitted.", detail: "" } end),
           submit: (if $uState != "resolved" or ((.username // "") | str) == "" then null
                    else ( { "chart.version": ((.version // "") | tostring), (if $uRepo then "chart.archiveDigest" else "chart.digest" end): $uDigest, "chart.by": ((.username // "") | str) }
                           + (if $uMetRaw != null and $uMetRaw != "" then { "chart.metering": $uMetRaw } else (if $ud["chart.metering"] != null then { "chart.metering": null } else {} end) end)
                           + (if usageString($uVals) != "" then { "chart.usage": usageString($uVals) } else (if $ud["chart.usage"] != null then { "chart.usage": null } else {} end) end)
                           + ([ "chart.gate", "chart.groups", "chart.resource" ] | map(. as $k | if $uDecl[$k] != "" then { key: $k, value: $uDecl[$k] } elif $ud[$k] != null then { key: $k, value: null } else empty end) | from_entries)
                           + ([ "rejected.by", "rejected.at", "rejected.version", "rejected.digest", "rejected.reason" ] | map(select($ud[.] != null) | { key: ., value: null }) | from_entries) ) end),
           pending: (if ((($ud["chart.by"] // "") | str) != "") and ((($ud["chart.by"] // "") | str) != ((.username // "") | str)) and ((($ud["approved.digest"] // "") | str) != $curDigest) and ((($ud["rejected.digest"] // "") | str) != $curDigest) then { version: $from, by: (($ud["chart.by"] // "") | str) } else null end) }) as $update0
    {{/* Where the page goes once this version is submitted: the step it still needs, from the record as the write leaves it. */}}
    | ($update0 + { nextStep: (if $update0.submit == null then "" else nextStepOf($name; (($rec.data // {}) + $update0.submit) | with_entries(select(.value != null))) end) }) as $update
    | (($rec.data // {}) as $rd
       | ((.validate // null) | if type == "object" then . else {} end) as $v
       | (($v.error // "") | str) as $vsvc
       | (if $vsvc != "" then $vsvc else failedSayService(.validateError; "The chart service") end) as $verr0
       | ((.validateInspect // null) | if type == "object" then . else {} end) as $vi
       | (($vi.error // "") | str) as $isvc
       | (if $isvc != "" then $isvc else failedSayService(.validateInspectError; "The chart service") end) as $ierr
       | (($vi.sandboxValuesStatus // "") | str) as $sbxStatus
       | (if $sbxStatus | IN("oversize", "not-yaml", "not-a-map") then "sandbox-values.yaml: " + $sbxStatus + (if (($vi.sandboxValuesDetail // "") | str) != "" then " (" + (($vi.sandboxValuesDetail // "") | str) + ")" else "" end) else "" end) as $sbxRefusal
       | (if $ierr != "" then $ierr elif $sbxRefusal != "" then $sbxRefusal else $verr0 end) as $verr
       | ((($rd["chart.url"] // "") | str) | startswith("https://")) as $rrepo
       | (if $rrepo then (($v.archiveDigest // "") | str | ascii_downcase | if test("^[a-f0-9]{64}$") then "sha256:" + . else . end | if test("^sha256:[a-f0-9]{64}$") then . else "" end) else (($v.digest // "") | str) end) as $vdig
       | ((($rd["chart.digest"] // $rd["chart.archiveDigest"] // "")) | str) as $pinned
       | ($verr | test("don't meet the specifications of the schema"; "i")) as $schemaErr
       | (($sbxStatus | IN("present", "none")) and $isvc == "" and $ierr == "") as $inspected
       | (($vi.sandboxValues // {}) | if type == "object" then . else {} end) as $sbv
       | (if $inspected then [ phMissing($vi; $sbv)[] | "/" + (.path | map(tostring) | join("/")) + " [" + .pattern + "]" ] else [] end) as $missingText
       | (if $inspected and ($v | length) > 0 and $verr == "" then [ phStandIns($vi; $sbv)[] | "/" + (.path | map(tostring) | join("/")) ] else [] end) as $giveText
       | (if $sbxRefusal != "" then $sbxStatus elif ($missingText | length) > 0 and $verr == "" then "needs-values" elif $schemaErr and $sbxStatus == "none" then "needed" elif ($giveText | length) > 0 then "give-values" else "" end) as $sbxProblem
       | ([ $verr | split("\n")[] | gsub("^\\s+|\\s+$"; "") | select(startswith("- at ")) | ltrimstr("- ") ]) as $schemaLines
       | {
           state: (if ($rd["validated.digest"] // "") != "" and ($rd["validated.digest"] // "") == $pinned and ($rd["validated.version"] // "") == ($rd["chart.version"] // "") then "validated"
                   elif $verr != "" then "invalid"
                   elif $sbxProblem == "needs-values" then "needs"
                   elif $vdig == "" then "pending"
                   elif $vdig != $pinned then "moved"
                   else "valid" end),
           errors: (if $verr == "" then []
                    elif $schemaErr then (if ($schemaLines | length) > 0 then $schemaLines else [ $verr ] end)
                    else [ $verr ] end),
           checks: ([ { check: "Digest pin", checkKey: "app.blueprint-onboarding.validate.check-digest-pin", result: (if $vdig == "" and $verr == "" then "Not checked" elif $verr != "" then "Not checked" elif $vdig == $pinned then "Pass" else "The tag now points to another chart" end) },
                     { check: "Chart renders", checkKey: "app.blueprint-onboarding.validate.check-chart-renders", result: (if $verr == "" and $vdig != "" and $vdig == $pinned then "Pass" elif $schemaErr then "Pass" elif $verr != "" then "1 error" else "Not checked" end) },
                     { check: "Values match values.schema.json", checkKey: "app.blueprint-onboarding.validate.check-values-match-schema", result: (if $verr == "" and $vdig != "" and $vdig == $pinned then "Pass" elif $schemaErr then (($schemaLines | length | if . == 0 then 1 else . end | tostring) + (if (($schemaLines | length) | if . == 0 then 1 else . end) == 1 then " error" else " errors" end)) else "Not checked" end) } ] | map(vres)),
           placeholders: (if $inspected and ($v | length) > 0 then [ phStandIns($vi; $sbv)[] | "/" + (.path | map(tostring) | join("/")) ] else [] end),
           missing: (if $inspected then [ phMissing($vi; $sbv)[] | { path: ("/" + (.path | map(tostring) | join("/"))), pattern: .pattern } ] else [] end),
           sandbox: { status: $sbxStatus, problem: $sbxProblem, detail: (if $sbxProblem == "needs-values" then ($missingText | join(", ")) elif $sbxProblem == "give-values" then ($giveText | join(", ")) else (($vi.sandboxValuesDetail // "") | str) end) },
           objects: (($v.objects // []) | length),
           digest: $vdig,
           pinned: $pinned,
           tested: (((cm("rollout") | (.data // {})) as $ro | (($ro[$name + ".last-test"] // "") | str | startswith("Passed")) and (($ro[$name + ".tested-digest"] // "") | str) == $pinned and $pinned != "")),
           recorded: { version: (($rd["validated.version"] // "") | str), digest: (($rd["validated.digest"] // "") | str), at: (($rd["validated.at"] // "") | str), by: (($rd["validated.by"] // "") | str) }
         }) as $validation
    {{/* THE REJECTION: the record's five rejected.* keys, ALL five present and non-empty, and rejected.digest equal to the digest the record carries now (chart.digest, or chart.archiveDigest
         for an https chart). A stale rejection of an earlier digest is never shown for a newer one; a partial set (the guard writes all five together) shows nothing. The reason is plain text. WHO rejected it (`by`) stays in the answer only for a caller who may patch the records (the mayDecide access stage); for everyone else `by` is empty and the page says that and why, not who. */}}
    | (((.mayDecide // null) | if type == "object" then (.allowed == true) else false end)) as $mayDecide
    | (if $rec == null then null else
        (($rec.data // {}) as $rj
         | [ nextStepOf($name; $rj | with_entries(select(.key | startswith("rejected.") | not))) ] as $next
         | ((($rj["chart.digest"] // $rj["chart.archiveDigest"] // "")) | str) as $rcd
         | { by: (($rj["rejected.by"] // "") | str), at: (($rj["rejected.at"] // "") | str), version: (($rj["rejected.version"] // "") | str), digest: (($rj["rejected.digest"] // "") | str), reason: (($rj["rejected.reason"] // "") | str),
             approvedVersion: (($rj["approved.version"] // "") | str) }
         | select(.by != "" and .at != "" and .version != "" and .digest != "" and .reason != "" and .digest == $rcd)
         | (if $mayDecide then . else (. + { by: "" }) end)
         {{/* Where Submit again leads: the step this version still needs, from the record as it is without the rejection. */}}
         | . + { nextStep: $next[0] }) // null end) as $rejection
    | (if ((.step // "") | tostring) != "approve" or $rec == null then null else
        (($rec.data // {}) as $d
         | (cm("rollout") | (.data // {})) as $ro
         | (cm("approverSettings") | (.data // {})) as $set
         | (($d["chart.version"] // "") | str) as $cv
         | ((($d["chart.digest"] // $d["chart.archiveDigest"] // "")) | str) as $cd
         | (($d["chart.by"] // "") | str) as $cby
         | (($d["chart.metering"] // "") | str | if . == "" then "host" else . end) as $cm
         | (($d["validated.version"] // "") | str) as $vv
         | (($d["validated.digest"] // "") | str) as $vd
         | (($d["approved.digest"] // "") | str) as $ad
         | (($d["approved.version"] // "") | str) as $av
         | (($d["approved.metering"] // "") | str | if . == "" then "host" else . end) as $am
         | (($d["chart.usage"] // "") | str) as $cu
         | (($d["approved.usage"] // "") | str) as $au
         | usageOf($cu) as $ul
         | usageOf($au) as $aul
         | (($d["chart.gate"] // "") | str) as $cg
         | (($d["chart.resource"] // "") | str) as $cr
         | (($d["chart.groups"] // "") | str) as $cgr
         | (($d["approved.gate"] // "") | str) as $ag
         | (($d["approved.resource"] // "") | str) as $ar
         | (($d["approved.groups"] // "") | str) as $agr
         | gateOf($cg) as $gl
         | ((try (($set["gatedActionLevels"] // "") | fromjson) catch null) | if type == "array" and all(.[]; type == "string") then . else null end) as $lvl
         | gateOf($ag) as $agl
         | ((.username // "") | str) as $me
         | ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end) as $mine
         | ((try (($set["approverGroups"] // "") | fromjson) catch null) | if type == "array" then [ .[] | strings ] else [] end) as $approvers
         | (errmsg(.rolloutError) != "" and ((.rolloutError | [ .[]? | objects | .code // empty ] | index(404)) == null)) as $rolloutUnread
         | (($ro[$name + ".last-test"] // "") | str) as $ltRaw
         | (($ro[$name + ".tested-digest"] // "") | str) as $td
         | ($ltRaw | split(";")) as $lt
         | (($ltRaw | startswith("Passed")) and $td == $cd and $cd != "" and ($rolloutUnread | not)) as $tested
         | ((codes(.rolloutError) | index(404)) != null) as $rolloutAbsent
         | proofOf($d; $ro; $name; (errmsg(.rolloutError) != "")) as $proof
         | typedOf($ro; $name) as $tv
         | (($lt[3:] | join(";")) | .[0:200]) as $ltReason
         | (if $rolloutAbsent then "unavailable" elif $rolloutUnread then "unread"
            elif $tested and $tv.changed then "valuesChanged"
            elif $tested then (if $proof.opted and $proof.state != "proven" then "contractNever" else "open" end)
            elif $proof.state == "failed" and ($ltRaw | startswith("Failed")) then "contractFailed"
            elif ($ltRaw | startswith("Passed")) and $td != "" and $td != $cd then "older" else "none" end) as $gate
         | (($ad != "" and $ad == $cd and $av == $cv and $am == $cm and $au == $cu)) as $approved
         | ([ $approvers[] | select(. as $g | ($mine | map(select(. == $g)) | length) > 0) ] | length > 0) as $isApprover
         | ($cm | if . == "adapter" then "Blueprint reports its own usage" elif . == "host" then "Krateo meters its containers" else . end) as $meteringText
         | ($cd != "" and $vv == $cv and $vd == $cd) as $isValidated
         | ([ { id: "submitter", ok: ($cby != "" and $me != "" and $cby != $me),
                label: "You didn't submit this version", labelKey: "app.blueprint-onboarding.approve.check-submitter",
                reason: (if $cby == "" then "This version has no submitter on record, so it cannot be approved." else "You submitted this version. A second admin approves it." end),
                reasonKey: (if $cby == "" then "app.blueprint-onboarding.approve.check-submitter-none" else "app.blueprint-onboarding.approve.check-submitter-self" end) },
              { id: "validated", ok: $isValidated,
                label: "Validated version and digest match", labelKey: "app.blueprint-onboarding.approve.check-validated",
                reason: ($cv + " hasn't been validated yet. Validate it, run the test, then approve."),
                reasonKey: "app.blueprint-onboarding.approve.check-validated-reason", reasonParams: { version: $cv } } ]
            {{/* A version that is not validated is named first: nothing after it can be done before. */}}
            | if $isValidated then . else reverse end) as $checks
         | ([ $checks[] | select(.ok | not) ] | first // null) as $unmet
         | ([ $checks[] | .id ] | index($unmet.id // "")) as $unmetAt
         | { view: (if $approved then "approved"
                    elif ($approvers | length) == 0 then "unknown"
                    elif ($isApprover | not) then "waiting"
                    else "approve" end),
             waitingKey: (if $approved or $isApprover and ($approvers | length) > 0 then "" elif ($approvers | length) == 0 then "app.blueprint-onboarding.approve.waiting-unknown" else "app.blueprint-onboarding.approve.waiting" end),
             {{/* REJECT beside Approve, for an approver: `open` (the Reject button opens the reason panel) or `self` (greyed: the caller submitted this version). The button exists only while the
                  settings object carries decide.reject "true": that is blueprint-rollout's own statement that it enforces rejecting (nobody sets it by hand; from its next version on it publishes the key).
                  Missing, anything else or an unreadable settings object: `none`, no button and no error, so a platform that cannot enforce a rejection never offers one. */}}
             reject: (if $approved or $rejection != null or ($approvers | length) == 0 or ($isApprover | not) then "none"
                      elif ((($set["decide.reject"] // "") | str) != "true") then "none"
                      elif ($checks | map(select(.id == "submitter" and (.ok | not))) | length) > 0 then "self"
                      else "open" end),
             rejectBase: { "rejected.by": $me, "rejected.version": $cv, "rejected.digest": $cd },
             approved: $approved,
             name: $name,
             url: (($d["chart.url"] // "") | str),
             contract: (proofText($proof) // contractText(($d["contract.version"] // "") | str)),
             contractKey: (if proofText($proof) == null then contractKey(($d["contract.version"] // "" | str); false)[0] else "" end),
             contractParams: (if proofText($proof) == null then contractKey(($d["contract.version"] // "" | str); false)[1] else {} end),
             proof: $proof.state,
             opted: $proof.opted,
             version: $cv,
             digest: $cd,
             metering: $cm,
             usage: { declared: ($ul | length > 0),
                      count: ($ul | length),
                      lines: [ $ul[] | . as $m | { text: usageLine, added: ($ad != "" and (($aul | map(.name) | index($m.name)) == null)) } ],
                      shown: [ $ul[0:5][] | usageLine ],
                      more: [ $ul[5:][] | usageLine ],
                      moreLabel: (if ($ul | length) > 5 then "and " + (($ul | length) - 5 | tostring) + " more" else "" end),
                      reference: (if $cm == "host" and ($ul | length) > 0 then "Shown for reference: this blueprint is billed by Krateo's container meters, not by these meters." else "" end) },
             usageDiff: (if $ad == "" or $cu == $au then null
                         else (usageDiff($aul; $ul)) as $df
                              | if ($df | length) == 0 then null
                                else { title: ("Usage changed since the approved version " + $av), version: $av,
                                       shown: $df[0:5],
                                       more: $df[5:],
                                       moreLabel: (if ($df | length) > 5 then "and " + (($df | length) - 5 | tostring) + " more" else "" end) } end end),
             declaredGate: { declared: ($gl | length > 0),
                     actions: gateActions(gateStruct($cg); gateStruct($ag); ($ad != ""); $lvl),
                     warn: (gateActions(gateStruct($cg); gateStruct($ag); ($ad != ""); $lvl) as $ga | { unknown: (if $lvl == null and ($ga | length) > 0 then 1 else 0 end), weaker: ([ $ga[] | select(.diff == "weaker") ] | length), removed: ([ $ga[] | select(.diff == "removed") ] | length), unset: ([ $ga[] | select(.level == "unset" and .diff != "removed") ] | length) }),
                     compared: ($ad != "") },
             gateDiff: (if $ad == "" or ($cg == $ag and $cr == $ar and $cgr == $agr) then null
                        else (gateDiff($agl; $gl)) as $df
                             | if ($df | length) == 0 then null
                               else { title: ("Gate changed since the approved version " + $av), version: $av, shown: $df[0:5], more: $df[5:],
                                      moreLabel: (if ($df | length) > 5 then "and " + (($df | length) - 5 | tostring) + " more" else "" end),
                                      weakened: ([ $df[] | select(.note | startswith("Weakened")) ] | length > 0) } end end),
             meteringText: $meteringText,
             meteringKey: ($cm | if . == "adapter" then "app.blueprint-onboarding.value.metering-adapter" elif . == "host" then "app.blueprint-onboarding.value.metering-host" else "" end),
             approvers: $approvers,
             can: ($unmet == null and $gate == "open"),
             reason: ($unmet.reason // ""),
             staysKind: (if $ad != "" and ($approved | not) then (if $av == $cv then "same" else "later" end) else "none" end),
             staysParams: { approved: $av, current: $cv },
             stays: (if $ad != "" and ($approved | not) then (if $av == $cv then "The current approval of " + $av + " stays in force until this resubmission is approved." else ("Version " + $av + " stays approved until " + $cv + " is approved.") end) else "" end),
             staysKey: (if $ad != "" and ($approved | not) then (if $av == $cv then "app.blueprint-onboarding.approve.stays-resubmit" else "app.blueprint-onboarding.newversion.stays-until" end) else "" end),
             staysKeyParams: { version: $av, current: $av, next: $cv },
             rows: (( (if $gate == "open" then { label: "A sandbox test passed on this digest", labelKey: "app.blueprint-onboarding.approve.check-ok-test", ok: true }
                            else ((if $gate == "valuesChanged" then ["The test values changed after the pass.", "app.blueprint-onboarding.approve.beside-values-changed"]
                                   elif $gate == "older" then ["The passing test is for an older digest.", "app.blueprint-onboarding.approve.beside-older"]
                                   elif $gate == "contractNever" then ["The contract is not proven for this digest.", "app.blueprint-onboarding.approve.beside-contract-never"]
                                   elif $gate == "contractFailed" or (($ltRaw | startswith("Failed")) and $td == $cd) then ["The last test did not pass.", "app.blueprint-onboarding.approve.beside-failed"]
                                   elif $gate == "unread" then ["The sandbox test result could not be read. Check again in a moment.", "app.blueprint-onboarding.approve.test-unread"]
                                   elif $gate == "unavailable" then ["The sandbox test can't be used here: the blueprint-rollout component isn't installed.", "app.blueprint-onboarding.approve.test-unavailable"]
                                   else ["Run a sandbox test that passes first.", "app.blueprint-onboarding.approve.beside-none"] end) as $tr
                                  | { label: $tr[0], labelKey: $tr[1], ok: false }) end) ) as $testRow
                    | if $unmet == null
                      then [ { label: "The validated version and digest are the submitted ones", labelKey: "app.blueprint-onboarding.approve.check-ok-validated", ok: true }, { label: "You're a rollout approver, and you didn't submit this version", labelKey: "app.blueprint-onboarding.approve.check-ok-approver", ok: true }, $testRow ]
                      else [ $checks | to_entries[] | select(.key <= $unmetAt) | .value | { label: (if .ok then .label else .reason end), labelKey: (if .ok then .labelKey else .reasonKey end), labelParams: (if .ok then {} else (.reasonParams // {}) end), ok: .ok } ] + [ $testRow ] end),
             submitted: { by: $cby, at: (($d["chart.at"] // "") | str) },
             {{/* Who validated and when only for the version and digest submitted now: the record keeps the earlier version's until this one is validated. */}}
             validated: (if $isValidated then { by: (($d["validated.by"] // "") | str), at: (($d["validated.at"] // "") | str) } else { by: "", at: "" } end),
             isValidated: $isValidated,
             test: (if $ltRaw == "" and ($rolloutAbsent or $rolloutUnread) then "Not readable"
                    elif $ltRaw == "" then "none yet"
                    elif ($ltRaw | startswith("Passed")) and $td == $cd then ("Passed on " + ($cd | shortDigest) + (if ($lt[2] // "") != "" then " at {moment:" + $lt[2] + "}" else "" end))
                    elif ($ltRaw | startswith("Passed")) then ("Passed on " + ($td | shortDigest))
                    else ("Failed" + (if ($lt[2] // "") != "" then " at {moment:" + $lt[2] + "}" else "" end) + (if $td != "" then ", on " + ($td | shortDigest) else "" end)) end),
             testKey: (if $ltRaw == "" and ($rolloutAbsent or $rolloutUnread) then "app.blueprint-onboarding.rail.test-unread"
                       elif $ltRaw == "" then "app.blueprint-onboarding.value.test-none"
                       elif ($ltRaw | startswith("Passed")) and $td == $cd then (if ($lt[2] // "") != "" then "app.blueprint-onboarding.value.test-passed-at" else "app.blueprint-onboarding.value.test-passed" end)
                       elif ($ltRaw | startswith("Passed")) then "app.blueprint-onboarding.value.test-passed"
                       else (if ($lt[2] // "") != "" then (if $td != "" then "app.blueprint-onboarding.value.test-failed-at-on" else "app.blueprint-onboarding.value.test-failed-at" end) else (if $td != "" then "app.blueprint-onboarding.value.test-failed-on" else "app.blueprint-onboarding.value.test-failed" end) end) end),
             testValues: (if $ltRaw == "" or ($tv.used | not) and ($tested and $tv.changed | not) then null else { used: $tv.used, changed: ($tested and $tv.changed) } end),
             testParams: ({ digest: (if $td == $cd then ($cd | shortDigest) else ($td | shortDigest) end) } + (if ($lt[2] // "") != "" then { when: ("{moment:" + $lt[2] + "}") } else {} end)),
             contractFail: (if $approved and $proof.state == "failed" then { text: ($name + " " + $cv + " is still approved. The re-test failed on the contract; this does not change the approval or what {{ include "portal.tenancyText" (list . "tenants" "organizations") }} can use."), kind: "approved", textParams: { name: $name, version: $cv }, reason: $ltReason, explain: sbxGloss($ltReason) }
                            elif $gate == "contractFailed" and $unmet == null then { text: "Approve is not available. This blueprint has opted in to contract v2 and the last contract test failed. Fix the contract in a new version, then run the sandbox test again.", kind: "gate", reason: $ltReason, explain: sbxGloss($ltReason) }
                            else null end),
             contractInfo: (if $approved and $proof.opted and $proof.state == "never" then { text: ($name + " " + $cv + " is approved. Opting in to contract v2 changes nothing about that. A re-test on the same digest can prove the contract; it needs no new approval.") } else null end),
             testState: (if $tested and $tv.changed then "changed" elif $tested then "passed" elif $rolloutAbsent or $rolloutUnread then "unread" elif ($ltRaw | startswith("Failed")) and $td == $cd and $cd != "" then "failed" elif ($ltRaw | startswith("Passed")) and $td != "" and $td != $cd then "other" elif ($ltRaw | startswith("Failed")) and $td != "" and $td != $cd then "otherFailed" else "none" end),
             gate: { state: $gate,
                     alert: (if ($isValidated | not) then { type: "warning", text: ($cv + " hasn't been validated yet. Validate it, run the test, then approve."), textKey: "app.blueprint-onboarding.approve.check-validated-reason", params: { version: $cv } }
                            elif $gate == "open" and $unmet == null then null
                            elif $gate == "contractNever" and $unmet == null then { type: "warning", text: "Approve is not available. This blueprint has opted in to contract v2 and has never been tested with the contract. The last sandbox test passed without it. Run the sandbox test again.", textKey: "app.blueprint-onboarding.approve.test-contract-never", params: {} }
                             elif $gate == "valuesChanged" then { type: "warning", text: "Approve is not available. The test values were changed or deleted after the last sandbox test passed, so that pass no longer counts. Run the sandbox test again.", textKey: "app.blueprint-onboarding.approve.test-values-changed", params: {} }
                             elif $gate == "older" then { type: "warning", text: ("Approve is not available. The last sandbox test passed on another digest (" + ($td | shortDigest) + "), not on the digest you are approving (" + ($cd | shortDigest) + "). Run the sandbox test again."), textKey: "app.blueprint-onboarding.approve.test-older", params: { tested: ($td | shortDigest), current: ($cd | shortDigest) } }
                             elif $gate == "unavailable" then { type: "warning", text: "The sandbox test can't be used here: the blueprint-rollout component isn't installed.", textKey: "app.blueprint-onboarding.approve.test-unavailable", params: {} }
                             elif $gate == "unread" then { type: "warning", text: "The sandbox test result could not be read. Check again in a moment.", textKey: "app.blueprint-onboarding.approve.test-unread", params: {} }
                             elif $gate == "none" then { type: "warning", text: "Approve is not available yet. This blueprint has no passing sandbox test.", textKey: "app.blueprint-onboarding.approve.test-none", params: {} }
                             else null end),
                     beside: (if $unmet != null then "" elif $gate == "valuesChanged" then "The test values changed after the pass." elif $gate == "older" then "The passing test is for an older digest." elif $gate == "none" then "Run a sandbox test that passes first." elif $gate == "contractNever" then "The contract is not proven for this digest." elif $gate == "contractFailed" then "The last test did not pass." else "" end),
                     besideKey: (if $unmet != null then "" elif $gate == "valuesChanged" then "app.blueprint-onboarding.approve.beside-values-changed" elif $gate == "older" then "app.blueprint-onboarding.approve.beside-older" elif $gate == "none" then "app.blueprint-onboarding.approve.beside-none" elif $gate == "contractNever" then "app.blueprint-onboarding.approve.beside-contract-never" elif $gate == "contractFailed" then "app.blueprint-onboarding.approve.beside-failed" else "" end),
                     toValidate: ($isValidated | not),
                     toSandbox: ($isValidated and ($gate == "none" or $gate == "valuesChanged" or $gate == "older" or $gate == "contractNever" or $gate == "contractFailed")),
                     primary: (($isValidated | not) or $gate == "none" or $gate == "valuesChanged" or $gate == "older" or $gate == "contractNever" or $gate == "contractFailed") },
             approvedRecord: { by: (($d["approved.by"] // "") | str), at: (($d["approved.at"] // "") | str), version: $av, digest: $ad, metering: $am },
             payload: ({ "approved.by": $me, "approved.version": $vv, "approved.digest": $vd, "approved.metering": $cm } + (if $cu != "" then { "approved.usage": $cu } elif $au != "" then { "approved.usage": null } else {} end)
                       + (if $cg != "" then { "approved.gate": $cg } elif $ag != "" then { "approved.gate": null } else {} end)
                       + (if $cr != "" then { "approved.resource": $cr } elif $ar != "" then { "approved.resource": null } else {} end)
                       + (if $cgr != "" then { "approved.groups": $cgr } elif $agr != "" then { "approved.groups": null } else {} end)) }) end) as $approval
    | (if ((.step // "") | tostring) != "sandbox" or $rec == null then null else
        (($rec.data // {}) as $d
         | (($d["chart.version"] // "") | str) as $cv
         | ((($d["chart.digest"] // $d["chart.archiveDigest"] // "")) | str) as $cd
         | (cm("rollout") | (.data // {})) as $ro
         | (cm("approverSettings") | (.data // {})) as $set
         | ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end) as $mine
         | ((try (($set["approverGroups"] // "") | fromjson) catch null) | if type == "array" then [ .[] | strings ] else [] end) as $approvers
         | ([ $approvers[] | select(. as $g | ($mine | map(select(. == $g)) | length) > 0) ] | length > 0) as $isApprover
         | (codes(.approverSettingsError) | index(403) != null) as $settingsForbidden
         | ((if $isApprover then "approver" elif $settingsForbidden or ($approvers | length) > 0 then "other" else "unknown" end)) as $who
         | (kindOf("sbxRequest"; "ConfigMap")) as $req0
         | (if $req0 != null and (($req0.metadata.name // "") == ("run-" + $name)) then $req0 else null end) as $req
         | (kindOf("sbxJob"; "Job")) as $job
         | (listOf("sbxPod"; ["PodsList", "PodList"])) as $pods
         | (((.run // "") | tostring) | if test("^r[0-9a-f]{12}$") then . else "" end) as $urlRun
         | (if $req != null and (($req.metadata.uid // "") | str) != "" then "r" + (($req.metadata.uid | str | gsub("-"; "")) | .[0:12]) else $urlRun end) as $runId
         | ([ (($pods.items // [])[]? | select(((.metadata.labels // {})["krateo.io/sandbox-run-id"] // "") == $runId)) ] | first // null) as $pod
         | ((($pod.metadata.annotations // {})["krateo.io/sandbox-phase"] // "") | str) as $ph0
         | ((($pod.metadata.annotations // {})["krateo.io/sandbox-phase-at"] // "") | str) as $phAt
         | (if $runId != "" and ($ph0 == "installing" or $ph0 == "testing") and ($phAt | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")) then { name: $ph0, at: $phAt } else null end) as $rphase
         {{/* The run's own reads count the same way: a request or a Job that could not be read (not a 404 "no request / no Job yet", not a 403 "this role does not run tests") is "unread", never "none" (which offers a second run) or "expired". */}}
         | ((errmsg(.rolloutError) != "" and ((codes(.rolloutError) | map(select(. == 404 or . == 403)) | length) == 0))
            or (errmsg(.sbxRequestError) != "" and ((codes(.sbxRequestError) | map(select(. == 404 or . == 403)) | length) == 0))
            or (errmsg(.sbxJobError) != "" and ((codes(.sbxJobError) | map(select(. == 404 or . == 403)) | length) == 0))) as $unread
         | (($ro[$name + ".last-test"] // "") | str) as $ltRaw
         | (($ro[$name + ".tested-digest"] // "") | str) as $td
         | ($ltRaw | split(";")) as $lt
         | (($lt[0] // "") | if . == "Passed" then "passed" elif . == "Passed (install-only)" then "installOnly" elif . == "Failed" then "failed" else "" end) as $kind
         | (($lt[1] // "")) as $ltRun
         | (($lt[2] // "")) as $ltAt
         | ((($lt[3:] // []) | join(";")) | .[0:200]) as $reason
         | ($runId != "" and $ltRun == $runId) as $named
         | ((($job.status.startTime // "") | str) != "" or (($job.status.active // 0) > 0)) as $started
         | (codes(.rolloutError) | index(404) != null) as $absent
         | phaseOf($absent; $unread; $req; $named; $kind; $started; $runId; $td; $cd) as $phase
         | proofOf($d; $ro; $name; (errmsg(.rolloutError) != "")) as $proof
         | typedOf($ro; $name) as $tv
         | ($phase == "done" and ($kind == "passed" or $kind == "installOnly") and $tv.changed) as $vchanged
         | ($phase == "running" and $tv.present and ($tv.at != "") and ((($req.metadata.creationTimestamp // "") | str) != "") and $tv.at > (($req.metadata.creationTimestamp // "") | str)) as $vlater
         | ($proof.opted and $phase == "done" and ($kind == "passed" or $kind == "installOnly") and $proof.state != "proven" and ($vchanged | not)) as $unproven
         | (($job.spec.activeDeadlineSeconds // {{ .Values.sandboxDeadlineSeconds }}) | tonumber | floor) as $deadline
         | ($name + " " + $cv) as $what
         | ($reason == "deadline-exceeded") as $late
         | ($phase == "done" and $kind == "failed") as $failed
         | { phase: $phase,
             runId: $runId,
             kind: (if $phase == "done" then $kind else "" end),
             who: $who,
             notAllowed: ($who == "other" and $phase == "none"),
             alert: (if $phase == "queued" then { type: "info", id: "queued", params: {}, text: "Run requested. It is waiting for a runner; the namespace is created when the runner starts. Nothing is running yet." }
                     elif $phase == "running" then (
                              (if $rphase == null then (($job.status.startTime // "") | str) else $rphase.at end) as $since
                              | (if $rphase == null then "running" else $rphase.name end) as $stage
                              | (($job.spec.activeDeadlineSeconds // null) | if type == "number" and . > 0 then floor else null end) as $own
                              | (if $own == null then "" else (try ((($job.status.startTime // "") | str) | fromdateiso8601 | . + $own | todateiso8601) catch "") end) as $until
                              | if $since == "" or $until == "" then { type: "info", id: "running", params: { id: $runId }, text: ("Running in namespace bp-sbx-" + $runId + ". This page updates when the result is written.") }
                                else { type: "info", id: "running-started", params: { stage: $stage, started: ("{ago:" + $since + "}"), until: ("{moment:" + $until + "}") },
                                       text: ((if $stage == "installing" then "Installing" elif $stage == "testing" then "Testing" else "Running" end) + ", started {ago:" + $since + "}. It stops by {moment:" + $until + "} at the latest.") } end)
                                          elif $vchanged then { type: "warning", id: "values-changed", params: { what: $what }, text: ($what + " passed its sandbox test, but the test values were changed or deleted after it. The pass no longer counts. Run again to test with the current values.") }
                                          elif $phase == "done" and $kind == "passed" and $unproven then { type: "warning", id: "unproven", params: { what: $what }, text: ($what + " passed its sandbox test. Contract v2 not proven by the last test; run the test again.") }
                                          elif $phase == "done" and $kind == "installOnly" then { type: "warning", id: "install-only", params: { what: $what }, text: ($what + " passed as install only. This blueprint is metered by the host, so the run checked that it installs and becomes healthy. It did not check usage reporting, because there is none to check in the sandbox.") }
                     elif $failed then { type: "error", id: (if $late then "failed-late" else "failed" end), params: { what: $what, minutes: (($deadline / 60) | floor | tostring), seconds: ($deadline | tostring) }, text: ($what + " failed its sandbox test. " + (if $late then "The run did not finish within its " + (($deadline / 60) | floor | tostring) + " min (" + ($deadline | tostring) + " s) deadline. " else "" end) + "The sandbox namespace was deleted when the result was written.") }
                     elif $phase == "expired" then { type: "warning", id: "expired", params: { ttl: "{{ .Values.sandboxRequestTtl }}" }, text: "No result was recorded for this run. The request has expired (the {{ .Values.sandboxRequestTtl }} limit removed it) and the blueprint's last-test does not name it. Nothing is known about whether it passed. Run again to get a result." }
                     elif $phase == "unread" then { type: "warning", id: "unread", params: {}, text: "The sandbox test result could not be read. Check again in a moment." }
                     elif $phase == "unavailable" then { type: "warning", id: "unavailable", params: {}, text: "The sandbox test can't be used here: the blueprint-rollout component isn't installed." }
                     else null end),
             passedNote: ($phase == "done" and $kind == "passed"),
             reason: (if $failed and $reason != "" then $reason else "" end),
             gloss: (if $failed then sbxGloss($reason) else "" end),
             glossId: (if $failed then sbxGlossId($reason) else "" end),
             facts: (if $phase == "queued" then { title: "Run", items: [ { label: "Status", labelKey: "app.blueprint-onboarding.label.status", value: "Queued", valueKey: "app.blueprint-onboarding.sandbox.value-queued", valueStyle: "text" }, { label: "Run", labelKey: "app.blueprint-onboarding.label.run", value: $runId }, { label: "Requested by", labelKey: "app.blueprint-onboarding.label.requested-by", value: (($req.metadata.annotations["krateo.io/requested-by"] // "") | str) } ] }
                     elif $phase == "running" then { title: "Run", items: ((if (if $rphase == null then (($job.status.startTime // "") | str) else $rphase.at end) != "" and (($job.spec.activeDeadlineSeconds // null) | type == "number" and . > 0) then [ { label: "Run", labelKey: "app.blueprint-onboarding.label.run", value: $runId } ] else ([ { label: "Status", labelKey: "app.blueprint-onboarding.label.status", value: (if $rphase == null then "Running" elif $rphase.name == "installing" then "Installing" else "Testing" end), valueStyle: "text", valueKey: (if $rphase == null then "app.blueprint-onboarding.sandbox.status-running" elif $rphase.name == "installing" then "app.blueprint-onboarding.sandbox.status-installing" else "app.blueprint-onboarding.sandbox.status-testing" end) }, { label: "Run", labelKey: "app.blueprint-onboarding.label.run", value: $runId } ]
                                                      + (if (($job.status.startTime // "") | str) != "" then [ { label: "Elapsed", labelKey: "app.blueprint-onboarding.label.elapsed", value: (($job.status.startTime // "") | str), format: "age" } ] else [] end)
                                                      + (if $rphase != null then [ { label: "In this phase", labelKey: "app.blueprint-onboarding.sandbox.in-phase", value: $rphase.at, format: "age" } ] else [] end)
                                                      + [ { label: "Deadline", labelKey: "app.blueprint-onboarding.label.deadline", value: ((($deadline / 60) | floor | tostring) + " min (" + ($deadline | tostring) + " s) after the Job starts"), valueKey: "app.blueprint-onboarding.sandbox.value-deadline", valueParams: { minutes: (($deadline / 60) | floor | tostring), seconds: ($deadline | tostring) }, valueStyle: "text" } ]) end)
                                                      + (if $vlater then [ { label: "Test values", labelKey: "app.blueprint-onboarding.sandbox.row-values", valueStyle: "text", value: "This run uses the values saved before it started. A later save applies to the next run.", valueKey: "app.blueprint-onboarding.sandbox.value-values-earlier" } ] else [] end)) }
                     elif $phase == "done" then { title: "Result", items: ([ { label: "Result", labelKey: "app.blueprint-onboarding.label.result", value: (if $kind == "passed" then "Passed" elif $kind == "installOnly" then "Passed (install only)" else "Failed" end), valueKey: (if $kind == "passed" then "app.blueprint-onboarding.sandbox.value-passed" elif $kind == "installOnly" then "app.blueprint-onboarding.sandbox.value-passed-install-only" else "app.blueprint-onboarding.sandbox.value-failed" end), valueStyle: "text" }, { label: "Run", labelKey: "app.blueprint-onboarding.label.run", value: $ltRun } ]
                                                      + (if $ltAt != "" then [ { label: "Finished at", labelKey: "app.blueprint-onboarding.label.finished-at", value: $ltAt, format: "moment" } ] else [] end)
                                                      + (if $req != null and $ltAt != "" then [ { label: "Cleaning up for", labelKey: "app.blueprint-onboarding.sandbox.cleaning-up-for", value: $ltAt, format: "age" } ] else [] end)
                                                      + [ { label: "Tested digest", labelKey: "app.blueprint-onboarding.label.tested-digest", value: ($td | shortDigest) } ]
                                                      + (if $tv.used then [ { label: "Test values", labelKey: "app.blueprint-onboarding.sandbox.row-values", valueStyle: "text", value: "Typed values were used", valueKey: "app.blueprint-onboarding.sandbox.value-values-typed" } ] else [] end)
                                                      + (if $proof.opted and $proof.state == "failed" and $kind == "failed" then [ { label: "Contract", labelKey: "app.blueprint-onboarding.label.contract", value: "Not proven · the last contract test failed (tested-contract is empty)" } ]
                                                         elif $proof.opted and ($proof.state == "proven" or $proof.state == "never" or $proof.state == "failed") then [ { label: "Contract", labelKey: "app.blueprint-onboarding.label.contract", value: (if $proof.state == "proven" then proofText($proof) else proofText({ state: "never" }) end) } ] else [] end)) }
                     elif $phase == "expired" then { title: "Run", items: [ { label: "Status", labelKey: "app.blueprint-onboarding.label.status", value: "No result", valueKey: "app.blueprint-onboarding.sandbox.value-no-result", valueStyle: "text" }, { label: "Run", labelKey: "app.blueprint-onboarding.label.run", value: $runId }, { label: "Request", labelKey: "app.blueprint-onboarding.label.request", value: "gone", valueKey: "app.blueprint-onboarding.sandbox.value-gone", valueStyle: "text" }, { label: "last-test", value: "does not name this run", valueKey: "app.blueprint-onboarding.sandbox.value-does-not-name", valueStyle: "text" } ] }
                     else null end),
             run: (if $phase == "none" then { label: "Run in sandbox", labelId: "run", primary: true, can: ($who == "approver"), note: (if $who == "approver" then "" else "Needs membership of an approver group." end), noteId: (if $who == "approver" then "" else "need-approver" end) }
                   elif $phase == "queued" then { label: "Run in sandbox", labelId: "run", primary: true, can: false, note: "A run is already requested for this blueprint.", noteId: "requested" }
                   elif $phase == "running" then { label: "Run in sandbox", labelId: "run", primary: true, can: false, note: "A run is in progress.", noteId: "in-progress" }
                   elif $phase == "done" and ($kind == "passed" or $kind == "installOnly") then { label: "Run again", labelId: "run-again", primary: ($unproven or $vchanged), can: ($who == "approver"), note: (if $who == "approver" then "A new run replaces this result; if it fails, Approve turns off." else "Needs membership of an approver group." end), noteId: (if $who == "approver" then "rerun" else "need-approver" end) }
                   elif $phase == "done" or $phase == "expired" then { label: "Run again", labelId: "run-again", primary: true, can: ($who == "approver"), note: (if $who == "approver" then "" else "Needs membership of an approver group." end), noteId: (if $who == "approver" then "" else "need-approver" end) }
                   else null end),
             stage: (if $phase == "queued" then { name: "queued", since: "" }
                     elif $phase == "running" then (if $rphase == null then { name: "running", since: (($job.status.startTime // "") | str) } else $rphase + { since: $rphase.at } end)
                     elif $phase == "done" and $req != null and $ltAt != "" then { name: "cleaning-up", since: $ltAt }
                     else null end),
             next: ($phase == "done" and ($kind == "passed" or $kind == "installOnly") and ($vchanged | not)),
             contractUnproven: $unproven,
             valuesChanged: $vchanged,
             railStatus: (if $phase == "done" and ($kind == "passed" or $kind == "installOnly") then "finish" elif $failed or $phase == "expired" then "error" else "process" end),
             payload: { apiVersion: "v1", kind: "ConfigMap", metadata: { name: ("run-" + $name), namespace: "{{ .Values.sandboxNamespace }}" }, data: { blueprint: $name } } }) end) as $sandbox
    | (if $rec == null then null else
        (($rec.data // {}) as $d
         | ($d["contract.version"] // "" | str) as $cv0
         | approverRole as $who
         | (cm("rollout") | (.data // {})) as $ro
         | proofOf($d; $ro; $name; (errmsg(.rolloutError) != "")) as $pr
         | { value: $cv0,
             optedIn: ($cv0 == "v2"),
             proof: $pr.state,
             text: (if $cv0 == "v2" and $pr.state == "never" then "Opted in to v2 · not proven yet, the sandbox test proves it" else contractText($cv0) end),
             textKey: contractKey($cv0; ($pr.state == "never"))[0],
             textParams: contractKey($cv0; ($pr.state == "never"))[1],
             retest: { can: ($who == "approver"), payload: { apiVersion: "v1", kind: "ConfigMap", metadata: { name: ("run-" + $name), namespace: "{{ .Values.sandboxNamespace }}" }, data: { blueprint: $name } } },
             who: $who,
             can: ($who == "approver"),
             note: (if $who == "approver" then "" elif $who == "other" then "Only approvers can change this. You are signed in as " + ((.username // "") | str) + "." else "Only approvers can change this." end),
             noteKey: (if $who == "approver" then "" elif $who == "other" then "app.blueprint-onboarding.contract.note-other" else "app.blueprint-onboarding.contract.note-generic" end),
             noteParams: { user: ((.username // "") | str) },
             label: (if $cv0 == "v2" then "Switch off" else "Opt in to the platform contract (v2)" end),
             labelKey: (if $cv0 == "v2" then "app.blueprint-onboarding.contract.switch-off" else "app.blueprint-onboarding.contract.opt-in-words" end),
             optInPatch: { data: { "contract.version": "v2" } },
             offPatch: { data: { "contract.version": null } },
             offMessageKey: "app.blueprint-onboarding.contract.off-message",
             optInTitleKey: "app.blueprint-onboarding.contract.optin-title-named",
             optInMessageKey: "app.blueprint-onboarding.contract.optin-message" }) end) as $contract
    {{/* The start state's rows (ONB-2): installed blueprints with no onboarding record. A row is offered Onboard only when its chart is an OCI
         reference with a plain version (the page pins by digest and puts both in the address unencoded); any other source says so, with no action. */}}
    | ((.startInstalled | if type == "array" then . else null end)) as $inst
    | ((.startRecords | if type == "array" then . else null end)) as $recNames
    | ([ ($inst // [])[] | select(.name != "" and (.name as $nn | (($recNames // []) | map(.name) | index($nn)) == null))
         | (.url | test("^oci://[A-Za-z0-9._/-]+$")) as $ociUrl
         | (.version | test("^[0-9A-Za-z][0-9A-Za-z._-]*$")) as $vok
         | (.repo | test("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")) as $repoOk
         | ((.url | test("^https://[A-Za-z0-9._~:/-]+$")) and $repoOk and $vok) as $repoPinnable
         | ((.url | test("^https://[^/ ]+/")) and ((.url | capture("^https://(?<h>[^/ ]+)").h) | (test(":[0-9]+$") and (test(":443$") | not)))) as $badPort
         | (($ociUrl or $repoPinnable) and ($badPort | not)) as $oci
         | { name: .name, namespace: .namespace, version: .version, url: (if $repoPinnable then ((.url | rtrimstr("/")) + "/" + .repo) else .url end), created: .created,
             state: (if .ready == "True" then "Ready" else "Not ready" end),
             stateKey: (if .ready == "True" then "app.blueprints.ready.label" else "app.blueprints.notready.label" end),
             color: (if .ready == "True" then "green" else "orange" end),
             onboardable: (if $oci and $vok then "true" else "false" end),
             detail: (if $oci and $vok then (if (.created // "") == "" then "" else "Installed {date:" + .created + "}" end) elif $badPort then "Onboarding reaches repositories on port 443 only." else "Its chart source is not an OCI reference or a Helm repository with a chart name, so it cannot be onboarded here." end),
             {{/* Since when it is installed here: the definition's own creation time. Who installed it is recorded nowhere, so no name is given. */}}
             detailParams: (if $oci and $vok and (.created // "") != "" then { at: ("{date:" + .created + "}") } else {} end),
             detailKey: (if $oci and $vok then (if (.created // "") == "" then "" else "app.blueprint-onboarding.start.installed-at" end) elif $badPort then "app.blueprint-onboarding.start.port-443" else "app.blueprint-onboarding.start.not-oci" end) } ]
       | sort_by(.name)) as $startRows
    | (((.startInstalledError | errCause) != "") or ((.startRecordsError | errCause) != "")) as $startUnread
    | (cm("startRollout") | (.data // {})) as $sro
    | (errmsg(.startRolloutError) != "" and ((.startRolloutError | [ .[]? | objects | .code // empty ] | index(404)) == null)) as $testsUnread
    | unfinishedOf($recNames; $sro; $testsUnread; ((.username // "") | str)) as $unfinished
    | prereqOf as $prereq
    | { state: $state,
        recordRv: (if $rec == null then "" else (($rec.metadata.resourceVersion // "") | tostring) end),
        recordRead: { unread: ($state == "unread"), denied: ($state == "unread" and $recDenied) },
        start: { show: ($state == "form" and ((.url // "") | tostring) == "" and ((.name // "") | tostring) == ""),
                 unread: $startUnread,
                 denied: ((([ .startInstalledError, .startRecordsError ] | readCauseKind) == "denied")),
                 rows: (if $startUnread then [] else $startRows end),
                 count: (if $startUnread then 0 else ($startRows | length) end),
                 unfinished: (if $startUnread then { rows: [], count: 0, testsUnread: false }
                              else { rows: $unfinished, count: ($unfinished | length), testsUnread: ([ $unfinished[] | select(.stateKey == "") ] | length > 0) } end),
                 criteria: [ { title: "Validated here", titleKey: "app.blueprint-onboarding.start.crit-validated", detail: "Digest pinned, chart renders, values match the schema.", detailKey: "app.blueprint-onboarding.start.crit-validated-detail" },
                             { title: "Sandbox-tested at this digest", titleKey: "app.blueprint-onboarding.start.crit-sandbox", detail: "A fresh locked-down namespace, installed and tested.", detailKey: "app.blueprint-onboarding.start.crit-sandbox-detail" },
                             { title: "Approved by a second person", titleKey: "app.blueprint-onboarding.start.crit-second", detail: "Not the person who submitted this version.", detailKey: "app.blueprint-onboarding.start.crit-second-detail" } ] },
        name: $name,
        nameOk: $nameOk,
        url: $url,
        version: $ver,
        recordsNamespace: "{{ .Values.recordsNamespace }}",
        username: ((.username // "") | str),
        notAllowedKey: "app.blueprint-onboarding.sandbox.not-allowed-text",
        step: ((.step // "") | tostring),
        validation: (if $rec == null or (((.step // "") | tostring) != "validate") then null else $validation end),
        failure: (if $state != "failed" then null
                  elif $url == "" or $ver == "" then { title: "A chart URL and a version are needed", summary: "Type both, then register again.", detail: "", private: false }
                  elif $portBad then { title: "Onboarding reaches repositories on port 443 only", summary: "The sandbox runner reaches repositories only on port 443, so a repository on another port cannot be onboarded here. Nothing was registered.", detail: "", private: false }
                  elif $notOci then { title: "Only OCI and https Helm-repository charts can be registered", summary: "Only an OCI chart (oci://) or a Helm-repository chart (https://<host>/<path>/<chart name>, not a .tgz) can be registered: their digest pins the version.", detail: $url, private: false }
                  elif ($nameOk | not) then { title: "The chart name is not a valid blueprint name", summary: "The blueprint is named after the last part of the URL, which must be a lowercase name (letters, digits and dashes).", detail: $name, private: false }
                  elif $err != "" then (if $private then { title: "The chart could not be resolved", summary: "Private registries aren't supported yet. Only charts in a public registry can be registered. Nothing was registered.", detail: $err, private: true }
                                        else { title: "The chart could not be resolved", summary: "Nothing was registered. Check the URL and the version, then register again.", detail: $err, private: false } end)
                  elif $digest != "" and $refuse != null then { title: $refuse.title, titleKey: $refuse.titleKey, summary: $refuse.message, summaryKey: $refuse.messageKey, summaryParams: $refuse.messageParams, detail: "", private: false }
                  else { title: "The chart has no digest to pin", summary: (if $isRepo then "The render service did not return the chart archive's digest, so it cannot be pinned. Nothing was registered." else "The render service did not return the chart's digest, so it cannot be pinned. Nothing was registered." end), detail: "", private: false } end),
        pin: ((if $state == "resolved" then { url: $url, version: $ver, digest: $digest, metering: (if $metRaw == null then "" else $metRaw end), usage: usageString($vals), gate: $gdecl.gate, resource: $gdecl.resource, groups: $gdecl.groups } + (($gm | map(.acr | capture(":loa:(?<n>[0-9]+)$")? | .n | tonumber) | unique | map(tostring) | join(", ")) as $lvNums | if ($gm | length) > 0 and $gLevels == null and $gateErr == null and $lvNums != "" then { gateNote: { text: ("Whether sign-in level " + $lvNums + " is set up on this platform could not be read, so it wasn’t checked. The platform checks it when you register."), key: "app.blueprint-onboarding.register.gate-levels-unknown", params: { levels: $lvNums } } } else {} end)
              elif $state == "registered" then { url: (($rec.data["chart.url"] // "") | str), version: (($rec.data["chart.version"] // "") | str), digest: ((($rec.data["chart.digest"] // $rec.data["chart.archiveDigest"] // "")) | str) }
              else null end) | if type == "object" then . else . end),
        groups: ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end),
        history: (($rec.data // {}) as $h
                  | (cm("rollout") | (.data // {})) as $hro
                  | ((($h["chart.digest"] // $h["chart.archiveDigest"] // "") | str)) as $hd
                  {{/* Evidence is for the version AND the digest submitted now; an earlier version's person and time are not this one's. Step 1 is the submission of this version. */}}
                  | (($hro[$name + ".last-test"] // "") | str | split(";")) as $hlt
                  | (($hro[$name + ".tested-digest"] // "") | str) as $htd
                  | def mine($k): ($h[$k + ".digest"] // "") != "" and ($h[$k + ".digest"] // "") == $hd and ($h[$k + ".version"] // "") == ($h["chart.version"] // "");
                    def who($k): (($h[$k + ".by"] // "") | str);
                    def when($k): (($h[$k + ".at"] // "") | str | if test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$") then . else "" end);
                    { registered: (if who("chart") != "" or when("chart") != "" then { by: who("chart"), at: when("chart") } else { by: who("registered"), at: when("registered") } end),
                      validated: { by: (if mine("validated") then who("validated") else "" end), at: (if mine("validated") then when("validated") else "" end) },
                      tested: { by: "", at: (if $hd != "" and $htd == $hd and ($hlt[0] // "" | startswith("Passed")) then (($hlt[2] // "") | if test("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$") then . else "" end) else "" end) },
                      approved: { by: (if mine("approved") then who("approved") else "" end), at: (if mine("approved") then when("approved") else "" end) } }),
        update: $update,
        denied: { create: clearNo(.mayCreateRecord), patch: clearNo(.mayDecide) },
        {{/* "Ask Agentiko →" in the header: this page again with an ?ask seed the rail consumes on mount, the person's own first message, built here so the click is a plain navigate. */}}
        askHref: ("/blueprints/onboard?" + (if $name != "" then "name=" + ($name | @uri) + "&" else "" end) + "ask=" + ((if $name != "" then "Where is " + $name + " in onboarding, and what does it still need before I can expose it?" else "Which installed blueprints still need onboarding, and what does each one need?" end) | @uri)),
        approval: $approval,
        rejection: $rejection,
        {{/* THE OTHER PERSON WAS FASTER: after a refused Approve or Reject (the record guard, or a 409) the Form sets the page extra lostRace (reject | approve) and every widget reads again. When the record now
             holds a decision (a rejection of the digest it carries, or an approval of it) the page says who decided it and when; with none, nothing is said here (the Form's own error stands). */}}
        lost: ((((.lostRace // "") | tostring)) as $lr
               | if $lr != "approve" and $lr != "reject" then null
                 elif $rejection != null then { which: ($lr[0:1] + "r"), by: $rejection.by, at: $rejection.at, version: $rejection.version }
                 elif $approval != null and $approval.approved == true then { which: ($lr[0:1] + "a"), by: $approval.approvedRecord.by, at: $approval.approvedRecord.at, version: $approval.approvedRecord.version }
                 else null end),
        sandbox: $sandbox,
        prereq: $prereq,
        contract: $contract,
        {{/* WHAT COMES NEXT for a registered blueprint: the state is unfinishedOf's, the one the start page's list shows, so the two cannot disagree. No row from it means approved. */}}
        next: (if $state != "registered" then null
               else (cm("rollout") | (.data // {})) as $nro
                 | (errmsg(.rolloutError) != "" and ((.rolloutError | [ .[]? | objects | .code // empty ] | index(404)) == null)) as $nun
                 | ([ unfinishedOf([ { name: $name, data: ($rec.data // {}) } ]; $nro; $nun; ((.username // "") | str))[] ] | first) as $r
                 | (if $r == null then "approved" elif $r.stateKey == "" then "unread" else ($r.stateKey | split(".progress.state-") | last) end) as $recorded
                 {{/* A run asked for and not yet answered is newer than the recorded result, as on the Sandbox step. Approved and rejected are decisions and stay. */}}
                 | (kindOf("sbxRequest"; "ConfigMap") | if . != null and ((.metadata.name // "") == ("run-" + $name)) then . else null end) as $nreq
                 | (if $nreq != null and (($nreq.metadata.uid // "") | str) != "" then "r" + (($nreq.metadata.uid | str | gsub("-"; "")) | .[0:12]) else "" end) as $nrun
                 | (($nro[$name + ".last-test"] // "") | str | split(";")) as $nlt
                 | ($nreq != null and (phaseOf(false; $nun; $nreq; ($nrun != "" and ($nlt[1] // "") == $nrun); ""; (kindOf("sbxJob"; "Job") | ((.status.startTime // "") != "") or ((.status.active // 0) > 0)); $nrun; ""; "") | . == "running" or . == "queued")) as $running
                 {{/* A clear no, and only that: the access review refuses, or the approver groups were read and none is the caller's. */}}
                 | ((try ((cm("approverSettings") | (.data // {}))["approverGroups"] // "" | fromjson) catch null) | if type == "array" then [ .[] | strings ] else [] end) as $napp
                 | ((.groups // []) | if type == "array" then [ .[] | strings ] else [] end) as $nmine
                 | (((.mayDecide | type) == "object" and .mayDecide.allowed == false and .mayDecide.evaluated != false) or (($napp | length) > 0 and ([ $napp[] | select(. as $g | ($nmine | map(select(. == $g)) | length) > 0) ] | length) == 0)) as $mayNot
                 | (if $running and ($recorded | . == "sandbox" or . == "failed" or . == "approve" or . == "approve-mine") then "running"
                    elif $recorded == "approve" and $mayNot then "approve-mine"
                    else $recorded end) as $code
                 | ({ validate: [ "Pinned. Next: validate.", "app.blueprint-onboarding.register.pinned-next", "Continue to validate", "app.blueprint-onboarding.register.continue", "validate" ],
                      sandbox: [ "Validated. Next: sandbox test.", "app.blueprint-onboarding.register.next-sandbox", "Continue to Sandbox test", "app.blueprint-onboarding.validate.continue", "sandbox" ],
                      approve: [ "The sandbox test passed. Next: approval by a second person.", "app.blueprint-onboarding.register.next-approve", "Continue to Approve", "app.blueprint-onboarding.sandbox.continue", "approve" ],
                      running: [ "The sandbox test is running.", "app.blueprint-onboarding.register.next-running", "Open", "app.blueprint-onboarding.approve-only.open", "sandbox" ],
                      "approve-mine": [ "The sandbox test passed. Someone else has to approve it.", "app.blueprint-onboarding.register.next-approve-mine", "Open", "app.blueprint-onboarding.approve-only.open", "approve" ],
                      failed: [ "The sandbox test failed.", "app.blueprint-onboarding.register.next-failed", "See why", "app.blueprint-onboarding.progress.why", "sandbox" ],
                      rejected: [ "Rejected. Next: a new version.", "app.blueprint-onboarding.register.next-rejected", "See why", "app.blueprint-onboarding.progress.why", "approve" ],
                      approved: [ "Approved.", "app.blueprint-onboarding.register.next-approved", "Open", "app.blueprint-onboarding.approve-only.open", "approve" ],
                      unread: [ "Validated. The test results could not be read.", "app.blueprint-onboarding.register.next-tests-unread", "", "", "" ] }[$code]) as $n
                 | { code: $code, text: $n[0], textKey: $n[1], label: $n[2], labelKey: $n[3],
                     path: (if $n[4] == "" then "" else "/blueprints/onboard?name=" + ($name | @uri) + "&step=" + $n[4] end) }
               end),
        registered: (if $state == "registered" then { by: (($rec.data["registered.by"] // "") | str), at: (($rec.data["registered.at"] // "") | str) } else null end) }
{{- end }}
{{/* THE KEYS THE RENDER STAGES LEAVE IN THE DICT, read from the render stages themselves (their names and their errorKeys), so a fourth render stage updates this with no one remembering to.
     blueprint-onboard-state declares none of those stages, so nothing there produces these keys: whatever the request dict carries under them would be an extra the caller sent, and the shared
     filter would read it as a render answer. The GET-only RESTAction therefore starts by deleting exactly these keys (`del(...) |`), which makes "the filter sees no render result" true by
     construction and not only for the inputs a test generates. blueprint-onboard-render has no such prelude. */}}
{{- define "blueprint-onboarding.onboardStatePrelude" -}}
{{- $keys := list -}}
{{- range (include "blueprint-onboarding.onboardRenderStages" . | fromYamlArray) -}}
{{- $keys = append $keys (printf ".%s" .name) -}}
{{- if .errorKey }}{{- $keys = append $keys (printf ".%s" .errorKey) -}}{{- end -}}
{{- end -}}
del({{ join ", " $keys }})
{{- end }}
{{- define "blueprint-onboarding.onboardState" -}}
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: {{ .name }}
  namespace: {{ .root.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  api:
{{ include "blueprint-onboarding.onboardStateStages" .root | trimPrefix "\n" }}
{{- if .render }}
{{ include "blueprint-onboarding.onboardRenderStages" .root | trimPrefix "\n" }}
{{- end }}
  filter: |
{{- if not .render }}
    {{ include "blueprint-onboarding.onboardStatePrelude" .root }} |
{{- end }}
{{ include "blueprint-onboarding.onboardStateFilter" .root | trimPrefix "\n" }}
{{- end }}

{{/* The version a record write carries: the resourceVersion the page READ the record at (the state's recordRv). The apiserver then refuses the write with 409 when the record changed since, so
     the last writer does not win. Absent when the state has none (no record read, or a read that gave none): the write is then as it was, a missing answer never blocks. A jq object to add to a payload. */}}
{{- define "blueprint.rvMeta" -}}
(if ((.recordRv // "") | tostring) != "" then { metadata: { resourceVersion: (.recordRv | tostring) } } else {} end)
{{- end -}}
