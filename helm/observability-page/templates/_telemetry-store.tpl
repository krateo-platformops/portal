{{/* COPIED FROM helm/portal/templates/_telemetry-store.tpl so this chart can include portal.telemetryStoreStages and portal.telemetryStoreDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  THE TELEMETRY STORE IS INSTALLED, in ONE place: a RESTAction that reads ClickHouse through the endpointRef Secret
  clickhouse-portal-endpoint fails that step on a platform where krateo-observability is not installed (the Secret is not there), and
  snowplow then stops the resolution at that step: every step after it in the running order is lost. The sign that it is installed is an
  object the same chart always creates and an administrator may read, which a Secret is not: the Service `krateo-clickstack-api` in the
  release namespace (krateo-observability, since 0.1.11; the Secret comes from the same chart, since 0.1.57). Its name is written ONCE, here.
  Nothing renames it without this file.

    portal.telemetryStoreStages two stages. (a) `telemetryStoreMay`, an `access` stage: may THIS caller list Services in the release namespace? (b)
                                `telemetryStore`, asked only after a yes: the list of that Service (a list, so a missing object is an empty list,
                                never a 404 that cannot be told from an object the caller may not see). It runs with the caller's own rights, and
                                a caller without the right may get an EMPTY list where the Service is there: an empty list proves nothing by itself,
                                which is why (a) exists. Arguments: ctx (the chart's root), after (the name of the LAST Kubernetes stage of the
                                RESTAction in its RUNNING order: the stages wait for it, so that the ClickHouse step is always last), gate (a jq
                                `select(...)` over the stages already read: who may reach the store at all; nothing is asked for anyone else).
                                The filter also selects by name: snowplow may serve a list from its own memory and ignore the fieldSelector.
    portal.telemetryStoreDefs   `telemetryStoreMayList` (the caller may list Services there) and `telemetryStoreAbsent`: true ONLY when the caller may
                                list AND the list came back, without an error, and holds no such Service. No answer, denied, a list that failed and
                                a stage that did not run are all "not known": the caller then tries the ClickHouse step as before, and the existing
                                error path says what happened.

  The ClickHouse step then waits for the list stage (dependsOn name telemetryStore) and skips itself with
  `select(telemetryStoreAbsent | not)` in its iterator. This says the chart is installed, not that ClickHouse is up: a store that is
  installed and down still fails the step, which is a real failure.
*/}}
{{- define "portal.telemetryStoreServiceName" -}}krateo-clickstack-api{{- end -}}
{{- define "portal.telemetryStoreStages" -}}
- name: telemetryStoreMay
  dependsOn:
    name: {{ .after }}
    iterator: '[ {{ .gate }} | {} ]'
  continueOnError: true
  errorKey: telemetryStoreMayError
  access:
    verb: list
    group: ""
    resource: services
    namespace: {{ .ctx.Release.Namespace }}
- name: telemetryStore
  dependsOn:
    name: telemetryStoreMay
    iterator: '{{ include "portal.telemetryStoreDefs" . }} [ {{ .gate }} | select(telemetryStoreMayList) | {} ]'
  path: /api/v1/namespaces/{{ .ctx.Release.Namespace }}/services?fieldSelector=metadata.name%3D{{ include "portal.telemetryStoreServiceName" . }}
  verb: GET
  headers:
    - 'Accept: application/json'
  continueOnError: true
  errorKey: telemetryStoreError
  filter: '[ .telemetryStore.items[]? | select(.metadata.name == "{{ include "portal.telemetryStoreServiceName" . }}") | .metadata.name ]'
{{- end -}}
{{- define "portal.telemetryStoreDefs" -}}
def telemetryStoreMayList: ((((.telemetryStoreMay // [])[0] // {}).allowed // false) == true); def telemetryStoreAbsent: telemetryStoreMayList and ((.telemetryStoreError // null) == null) and (((.telemetryStore // null) | type) == "array") and ((.telemetryStore | length) == 0);
{{- end -}}
