{{/* COPIED FROM helm/portal/templates/_alert-state.tpl so this chart can include portal.alertWords (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.alertWords: the words of an Alert's state, ONE definition for every page that says it (the Alerts list, cards and
  table, and the pill beside the alert on an incident), so a state never reads "ALERT" on one page and "Firing" on another.

  `alertWords($state; $evaluated; $paused)` takes the Alert's status.state ("ALERT", "PENDING", "OK"), whether HyperDX holds an
  alert for it (status.hyperdxAlertId set) and whether it is paused (krateo.io/paused), and returns
  { key, label, labelKey, color }:
    - paused: "Paused", gray (a state of its own: a paused alert is still evaluated and only its notification is held back, but the page says Paused and not the state it evaluates to);
    - not evaluated (no HyperDX alert behind it): "Not evaluated", gray, whatever status.state last said;
    - ALERT "Firing" red, PENDING "Pending" orange (also when nothing is set), OK "OK" green; any other word as it is, gray.
  `key` is the lower-case state (alert, pending, ok, not-evaluated, paused); `labelKey` the catalog message of the label.

  ONE DEFINITION, copied byte-for-byte into each page chart that uses it (a define lives in the chart that declares it);
  scripts/test-copied-helpers.py fails if a copy drifts. Emits a def (ends in `;`) on ONE line with no single quote, so it can
  sit at the head of a RESTAction filter or of a single-quoted `${ … }` widgetDataTemplate expression.
*/}}
{{- define "portal.alertWords" -}}
def alertWords($state; $evaluated; $paused): (if $paused then "paused" elif ($evaluated | not) then "not-evaluated" else (($state // "PENDING") | tostring | ascii_downcase) end) as $k | { key: $k, label: ({ alert: "Firing", pending: "Pending", ok: "OK", "not-evaluated": "Not evaluated", paused: "Paused" }[$k] // ($state | tostring)), labelKey: ({ alert: "app.alerts.state.firing", pending: "app.alerts.state.pending", ok: "app.alerts.state.ok", "not-evaluated": "app.alerts.state.not-evaluated-one", paused: "app.alerts.detail.tag-paused" }[$k] // ""), color: ({ alert: "red", pending: "orange", ok: "green" }[$k] // "gray") };
{{- end }}
