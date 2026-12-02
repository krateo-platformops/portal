{{/*
  THE ONE PLACE A STAGE IS CHANGED (S10 step 4).

  Every write of the rollout, from every control on the step-4 page, is a merge PATCH of the ConfigMap
  `service-rollout` in `serviceNamespace`, setting flat keys `<svc>.stage` (platform | selected | all) and, for
  Stage 2, `<svc>.tenants` (a comma list of krateo.io/tenant-user values). The portal writes those two; Kyverno
  writes `<svc>.last-test` and `<svc>.tested-rv` (acmp, A2).

  ROLLOUT IS RAISE-ONLY today: platform -> selected -> all. Lowering a stage, or taking a tenant off the Stage 2
  list, is a WITHDRAW, and acmp denies it because withdrawing a service can prune the child's CompositionDefinition,
  CRD and instances. So nothing here writes a lower stage: the Stage 2 form can only ADD tenants (the tenants already
  on the list are re-sent with the new ones), and the page says "Withdrawing a service is not supported yet".

  WHERE A WITHDRAW GOES, when acmp has designed a safe one: next to `services.rolloutRef`, one more control that
  writes through the same ref, and its three states (refused with N instances, pending, done) are answers of
  `service-rollout-state`, which already carries the stage and the lists they would read. The raise controls
  (services-rollout-stage2, services-rollout-enable-all) keep their own confirm words; a withdraw adds its own.
*/}}
{{/* The ref every stage change writes through: a PATCH of service-rollout (as the caller, the admin). */}}
{{- define "services.rolloutRef" -}}
resourcesRefsTemplate:
- iterator: '${ [ select((.service // "") != "") ] }'
  template:
    id: rollout-cm
    apiVersion: v1
    resource: configmaps
    namespace: {{ .Values.serviceNamespace }}
    name: service-rollout
    verb: PATCH
{{- end -}}
