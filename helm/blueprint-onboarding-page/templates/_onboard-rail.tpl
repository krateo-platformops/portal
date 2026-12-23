{{/* THE STEPS RAIL, written once and rendered as TWO widgets that differ only in their name and the RESTAction they read (see _onboard-state.tpl for why there are two RESTActions).
     The rail is on every step. Its only dependence on a render-service result is Step 1's status (`.state`: "failed" says "Not registered", resolved/form say "process"), which comes from
     the chart lookup (`resolve`), and that lookup is made only while there is NO record. Once a record exists the rail depends on no render result in any state, and its Step 3 and
     Step 4 statuses (the sandbox verdict, the approval) must change in place when the platform writes them. So:
       blueprint-onboard-rail-register  reads blueprint-onboard-render; the page places it while there is no record.
       blueprint-onboard-rail           reads blueprint-onboard-state (GET-only, so snowplow can push it); the page places it once a record exists.
     `.state == "registered"` is "a record exists" (a Kubernetes read), the same on both RESTActions. scripts/test-blueprint-onboard.py holds both halves. */}}
{{- define "blueprint-onboarding.railSteps" }}
kind: Steps
apiVersion: widgets.templates.krateo.io/v1beta1
metadata:
  name: {{ .name }}
  namespace: {{ .root.Values.namespace }}
  annotations:
    "krateo.io/verbose": "true"
spec:
  keyExtras: [lostRace, name, run, step, url, version]
  identityContext: [username, groups]
  apiRef:
    name: {{ .ra }}
    namespace: {{ .root.Values.namespace }}
  widgetData:
    orientation: horizontal
    size: small
    current: 0
    items:
    - { eyebrow: Step 1, eyebrowKey: app.blueprint-onboarding.rail.step-1, title: Register, titleKey: app.blueprint-onboarding.rail.register }
    - { eyebrow: Step 2, eyebrowKey: app.blueprint-onboarding.rail.step-2, title: Validate, titleKey: app.blueprint-onboarding.rail.validate }
    - { eyebrow: Step 3, eyebrowKey: app.blueprint-onboarding.rail.step-3, title: Sandbox test, titleKey: app.blueprint-onboarding.sandbox.title }
    - { eyebrow: Step 4, eyebrowKey: app.blueprint-onboarding.rail.step-4, title: Approve, titleKey: app.blueprint-onboarding.approve.title }
    - { eyebrow: Step 5, eyebrowKey: app.blueprint-onboarding.rail.step-5, title: {{ include "portal.tenancyText" (list .root "Expose to tenants" "Expose to organizations") | quote }}, titleKey: {{ include "portal.tenancyKey" (list .root "app.blueprint-onboarding.rail.expose") }} }
  widgetDataTemplate:
  - forPath: current
    expression: '${ if .step == "sandbox" then 2 elif .step == "approve" then 3 else 0 end }'
  - forPath: items
    expression: >-
      ${ def rec($h): (if ($h.by // "") != "" and ($h.at // "") != "" then { description: ($h.by + " · {moment:" + $h.at + "}") }
                      elif ($h.by // "") != "" then { description: $h.by }
                      elif ($h.at // "") != "" then { time: { value: $h.at, format: "moment" } } else {} end);
         (.history // {}) as $h
         | [ ({ eyebrow: "Step 1", eyebrowKey: "app.blueprint-onboarding.rail.step-1", title: "Register", titleKey: "app.blueprint-onboarding.rail.register",
                status: (if .state == "registered" then "finish" elif .state == "failed" then "error" else "process" end) }
              + (if .state == "failed" then { description: "Not registered", descriptionKey: "app.blueprint-onboarding.rail.register-failed" } else rec($h.registered) end)),
             ({ eyebrow: "Step 2", eyebrowKey: "app.blueprint-onboarding.rail.step-2", title: "Validate", titleKey: "app.blueprint-onboarding.rail.validate",
                status: (if .step == "sandbox" or .step == "approve" then "finish" else "wait" end) } + rec($h.validated)),
             ({ eyebrow: "Step 3", eyebrowKey: "app.blueprint-onboarding.rail.step-3", title: "Sandbox test", titleKey: "app.blueprint-onboarding.sandbox.title",
                status: (if .step == "sandbox" then (.sandbox.railStatus // "process") elif .step == "approve" then "finish" else "wait" end) } + rec($h.tested)),
             ({ eyebrow: "Step 4", eyebrowKey: "app.blueprint-onboarding.rail.step-4", title: "Approve", titleKey: "app.blueprint-onboarding.approve.title",
                status: (if .rejection != null then "wait" elif .approval.approved == true then "finish" elif .step == "approve" then "process" else "wait" end) }
                + (if .rejection != null then ({ by: (.rejection.by // ""), at: (.rejection.at // "") } as $r | if $r.by != "" and $r.at != "" then { description: ("Rejected by " + $r.by + " · {moment:" + $r.at + "}"), descriptionKey: "app.blueprint-onboarding.reject.rail-rejected", descriptionParams: { by: $r.by, at: ("{moment:" + $r.at + "}") } } else {} end) else rec($h.approved) end)),
             { eyebrow: "Step 5", eyebrowKey: "app.blueprint-onboarding.rail.step-5", title: {{ include "portal.tenancyText" (list .root "Expose to tenants" "Expose to organizations") | quote }}, titleKey: "{{ include "portal.tenancyKey" (list .root "app.blueprint-onboarding.rail.expose") }}",
               status: (if .step == "expose" then "process" else "wait" end) } ] }
  resourcesRefs:
    items: []
{{- end }}
