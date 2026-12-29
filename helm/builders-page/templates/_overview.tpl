{{/* THE THREE BUILDER DASHBOARDS (/portal-builder, /blueprint-builder, /controller-builder), in the
     layout /incidents and /compositions have (mockup A4). One entry per builder; every template that
     draws a dashboard ranges over this, so the three pages are one design with three vocabularies.

       source     the define (builders.<source>Api / builders.<source>Filter) that reads what this
                  builder published: the same steps and the same jq its deliverables RESTAction runs,
                  so the dashboard and that RESTAction cannot disagree about a row's status;
       draftKind  the draft records it owns (portal.draftBuilders, restaction.my-drafts);
       route      the page, the base of every chip's route;
       noun       one thing it builds, for the sentences;
       live       what its last, green state is called;
       views      the list card's views past Summary and Full list, each a chip and a ?view= value
                  (the Controller Builder's RestDefinitions: every one on the cluster, what the old
                  registry card listed);
       tiles      the five figures, in order: a title, the states it counts, a tone, and a caption
                  (a fixed sentence, or one of the computed captions the RESTAction names: oldest,
                  readyDrafts, merged, approved, kinds). A figure links to the chip of its state, or to
                  Needs attention when it counts several that are all in it, else to All; one that
                  names a link goes there instead (the Blueprint Builder's To onboard: the onboarding
                  start page, where the blueprints waiting for approval are listed).

     THE STATES, one lifecycle and one colour each (builders.stateColors; builder-overview sends the
     colour with every row, figure and slice, so cards, table, figures and donut cannot disagree):
       failed  red    a publish that failed, or a controller whose RestDefinition is failing;
       action  orange a person's step is due: install, register, or configure credentials;
       onboard orange a registered blueprint nobody approved here yet: validate, test, approve (Blueprint Builder);
       ready   olive  a draft previewed and not yet published;
       draft   gray   a draft not previewed yet;
       review  blue   a change request open (on screen "Change request open", never PR: GitLab
                      has merge requests), a branch pushed, a publish still committing;
       merged  violet merged, and what is left is the platform's: reconciling, registering,
                      installing;
       live    green  registered (blueprint), Ready (controller): green is for health only;
       closed  magenta closed without merging (an end, not a failure: a warm colour here would read as the red Failed slice, and gray is the draft's).
     Needs attention, the default chip, is the first four. */}}
{{- define "builders.overviews" -}}
portal:
  source: builderPrs
  draftKind: page
  route: /portal-builder
  title: Portal Builder
  noun: page
  review: Change request open
  live: Live
  cardTitle: Pages
  tiles:
    - { title: Publish failed, states: [failed], tone: failed, caption: "no change request opened" }
    - { title: Needs a step, states: [action], tone: action, caption: "tag a release, then install" }
    - { title: Change request open, states: [review], tone: review, caption: "oldest" }
    - { title: Drafts, states: [draft, ready], tone: draft, caption: "readyDrafts" }
    - { title: Merged, states: [merged], tone: merged, caption: "merged" }
blueprint:
  source: blueprintDeliverables
  draftKind: blueprint
  route: /blueprint-builder
  title: Blueprint Builder
  noun: blueprint
  review: In review
  live: Registered
  cardTitle: Blueprints
  tiles:
    - { title: Failed, states: [failed], tone: failed, caption: "the publish failed" }
    - { title: To onboard, states: [onboard], tone: onboard, caption: "merged, installed, not approved", link: /blueprints/onboard }
    - { title: Change request open, states: [review], tone: review, caption: "oldest" }
    - { title: Drafts, states: [draft, ready], tone: draft, caption: "readyDrafts" }
    - { title: Registered, states: [live], tone: live, caption: "approved" }
controller:
  source: controllerDeliverables
  draftKind: controller
  route: /controller-builder
  title: Controller Builder
  noun: controller
  review: Change request open
  live: Ready
  cardTitle: Controllers
  views:
    - { key: restdefs, label: RestDefinitions }
  tiles:
    - { title: Failed, states: [failed], tone: failed, caption: "a definition or the publish failed" }
    - { title: Needs a step, states: [action], tone: action, caption: "register, install or credentials" }
    - { title: Change request open, states: [review], tone: review, caption: "oldest" }
    - { title: Drafts, states: [draft, ready], tone: draft, caption: "readyDrafts" }
    - { title: Ready, states: [live], tone: live, caption: "kinds" }
{{- end -}}

{{/* One colour per state (see THE STATES above), and the colour of a figure that could not be read. */}}
{{- define "builders.stateColors" -}}
{failed: red, action: orange, onboard: orange, ready: olive, draft: gray, publishing: blue, review: blue, merged: violet, live: green, closed: magenta, unread: orange}
{{- end -}}

{{/* The keys every widget of a builder dashboard declares: the page's filter params
     (krateo.io/filter-keys on its root). One it does not declare makes snowplow decline to cache it
     (F6, scripts/lint-keyextras.py). */}}
{{- define "builders.overviewKeys" -}}
[state, range, view, q]
{{- end -}}

{{/* A dashboard widget's spec head: its keys, the caller's identity (the drafts are the caller's
     own, so every reader of builder-overview asks as the same person, and its cache cell is
     theirs), and the overview it reads. Call with (dict "ctx" $ "key" $key). */}}
{{- define "builders.overviewReader" -}}
keyExtras: {{ include "builders.overviewKeys" .ctx }}
identityContext: [username]
apiRef:
  name: {{ .key }}-builder-overview
  namespace: {{ .ctx.Values.namespace }}
{{- end -}}

{{/* A widget ref in resourcesRefs. Call with (dict "ctx" $ "id" "x" "resource" "cards"). */}}
{{- define "builders.ref" -}}
- id: {{ .id }}
  apiVersion: widgets.templates.krateo.io/v1beta1
  name: {{ .id }}
  namespace: {{ .ctx.Values.namespace }}
  resource: {{ .resource }}
  verb: GET
{{- end -}}

{{/* The table a builder's own view shows (builders.overviews views). */}}
{{- define "builders.viewWidget" -}}
{{- if eq . "restdefs" }}kog-restdefinitions{{ else }}{{ fail (printf "builders.viewWidget: no table for the view %q" .) }}{{ end }}
{{- end -}}

{{/* The onboarding records the Blueprint Builder hub reads to say which registered blueprints were approved
     here (BLD-2): the ConfigMaps `blueprint-record-<name>` of the records namespace, which the
     blueprint-rollout chart creates and guards. Read as the CALLER, whole ConfigMaps never leave the
     RESTAction: the filter keeps the name and one boolean (the record carries approved.digest, which Approve writes
     with approved.by, at, version and metering together). continueOnError: a caller who may not list them,
     or a namespace that is not there, is "not known", never "nobody approved" (the overview's $recsKnown). */}}
{{- define "builders.blueprintRecordsApi" -}}
- name: blueprintRecords
  path: /api/v1/namespaces/{{ .Values.recordsNamespace }}/configmaps
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: blueprintRecordsError
  filter: >
    [ (.blueprintRecords.items // [])[]
      | select((.metadata.name // "") | startswith("blueprint-record-"))
      | { name: (.metadata.name | sub("^blueprint-record-"; "")),
          approved: (((.data["approved.digest"] // "") | tostring) != "") } ]
{{- end -}}

{{/* The shared docs links the portal chart publishes (ConfigMap `portal-docs-links`, the installer sets docs.*): the Blueprint Builder's
     first-use state links `builderGuideUrl` from it. Read as the CALLER (every signed-in person may get it by name); continueOnError, so a
     missing ConfigMap or a refusal is "no link", never an error. Only the one key is kept, and the RESTAction draws it only when it starts
     with http:// or https://. */}}
{{- define "builders.docsLinksApi" -}}
- name: docsLinks
  path: /api/v1/namespaces/{{ .Values.docsNamespace }}/configmaps/portal-docs-links
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: docsLinksError
  filter: '{ builderGuideUrl: ((.docsLinks.data.builderGuideUrl // "") | tostring) }'
{{- end -}}
