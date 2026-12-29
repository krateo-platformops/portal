{{/* THE REGISTER CARD AND THE PIN, each written once and rendered as TWO widgets that differ only in their name and the RESTAction they read (see _onboard-state.tpl for why there are two RESTActions;
     the steps rail, _onboard-rail.tpl, is the same case). What they show depends on a render result (the chart lookup) only while there is NO record: the form, the failure, the resolved pin and Register.
     Once a record exists the registered view (Registered, the pin, the contract box, Continue to validate) depends on no render result, so it is placed from the GET-only RESTAction and follows the record in place:
       blueprint-onboard-register       reads blueprint-onboard-render;  blueprint-onboard-pin       reads blueprint-onboard-render
       blueprint-onboard-register-live  reads blueprint-onboard-state;   blueprint-onboard-pin-live  reads blueprint-onboard-state
     The page places the first pair while there is no record and the card places its pin by the card's own resourcesRefs (`pin` below): the live card holds the live pin. The live card carries the same
     resourcesRefs as the other so that the two are one definition; the ids a record never selects (the failure, the forms) are never placed by it. */}}
{{- define "blueprint-onboarding.registerCard" }}
kind: Card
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
    {{/* No title: the step rail above already says "Step N · name", and a card eyebrow saying it again put the
         step on screen twice (audit #89). */}}
    variant: outlined
    allowedResources:
    - forms
    - alerts
    - paragraphs
    - descriptions
    - buttons
    - flexes
    items: []
  widgetDataTemplate:
  - forPath: items
    expression: '${ if .state == "registered" then [ { resourceRefId: "blueprint-onboard-registered" }, { resourceRefId: "blueprint-onboard-pin" }, { resourceRefId: "blueprint-contract-box" } ] + (if (.next.path // "") != "" then [ { resourceRefId: "blueprint-onboard-continue-validate" } ] else [] end) elif .state == "resolved" then [ { resourceRefId: "blueprint-onboard-pin" }, { resourceRefId: "blueprint-register-form" } ] elif .state == "failed" then [ { resourceRefId: "blueprint-onboard-failed" }, { resourceRefId: "blueprint-resolve-form" } ] else [ { resourceRefId: "blueprint-resolve-form" } ] end }'
  resourcesRefs:
    items:
    - id: blueprint-onboard-registered
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-onboard-registered
      namespace: {{ .root.Values.namespace }}
      resource: paragraphs
      verb: GET
    - id: blueprint-onboard-pin
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: {{ .pin }}
      namespace: {{ .root.Values.namespace }}
      resource: descriptions
      verb: GET
    - id: blueprint-onboard-failed
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-onboard-failed
      namespace: {{ .root.Values.namespace }}
      resource: alerts
      verb: GET
    - id: blueprint-resolve-form
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-resolve-form
      namespace: {{ .root.Values.namespace }}
      resource: forms
      verb: GET
    - id: blueprint-register-form
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-register-form
      namespace: {{ .root.Values.namespace }}
      resource: forms
      verb: GET
    - id: blueprint-contract-box
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-contract-box
      namespace: {{ .root.Values.namespace }}
      resource: flexes
      verb: GET
    - id: blueprint-onboard-continue-validate
      apiVersion: widgets.templates.krateo.io/v1beta1
      name: blueprint-onboard-continue-validate
      namespace: {{ .root.Values.namespace }}
      resource: buttons
      verb: GET
{{- end }}
{{- define "blueprint-onboarding.registerPin" }}
kind: Descriptions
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
    title: The pin
    titleKey: app.blueprint-onboarding.register.pin-title
    variant: form
    column: 2
    items: []
  widgetDataTemplate:
  - forPath: items
    expression: '${ if .pin == null then [] else [ { label: "Chart", labelKey: "app.blueprint-onboarding.label.chart", value: .pin.url }, { label: "Version", labelKey: "app.blueprint-onboarding.label.version", value: .pin.version }, { label: "Digest", labelKey: "app.blueprint-onboarding.label.digest", value: .pin.digest } ] + (if (.pin.gateNote // null) != null then [ { label: "Critical actions", labelKey: "app.blueprint-onboarding.approve.gate-title", valueStyle: "text", value: .pin.gateNote.text, valueKey: .pin.gateNote.key, valueParams: .pin.gateNote.params } ] else [] end) + (if .contract != null and .registered != null then [ ({ label: "Contract", labelKey: "app.blueprint-onboarding.label.contract", valueStyle: "text", value: .contract.text } + (if (.contract.textKey // "") != "" then { valueKey: .contract.textKey, valueParams: (.contract.textParams // {}) } else {} end)) ] else [] end) end }'
  resourcesRefs:
    items: []
{{- end }}
