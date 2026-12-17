{{/* The catalog key of each KNOWN word a request shows: a Zendesk status (or the portal's own state), a priority, a
     kind. One key per word, shared by the list, its filters, the pill, the timeline, the facts and the raise form's
     selects. A value the portal does not know is shown as Zendesk sends it, through `status-other` ("{status}"), and
     a priority or kind it does not know has no key. These live here and not in _zendesk.tpl, which the incident
     page carries byte for byte and whose keys are `app.incidents.`. */}}
{{- define "servicedesk.keyDefs" -}}
def statusKey($k): ({ "new": "app.service-desk.status-new.label", "open": "app.service-desk.status-open.label", "pending": "app.service-desk.status-pending.label", "hold": "app.service-desk.status-hold.label", "solved": "app.service-desk.status-solved.label", "closed": "app.service-desk.status-closed.label", "filed": "app.service-desk.status-filed.label", "not-filed": "app.service-desk.status-not-filed.label", "filing": "app.service-desk.status-filing.label", "refused": "app.service-desk.status-refused.label", "attention": "app.service-desk.status-attention.label", "held": "app.service-desk.status-held.label", "other": "app.service-desk.status-other.label" }[$k] // "");
def statusCodeOf: ({ "New": "new", "Open": "open", "Pending": "pending", "On-hold": "hold", "Solved": "solved", "Closed": "closed", "Filed": "filed", "Not filed": "not-filed", "Filing…": "filing", "Refused by Zendesk": "refused", "Needs attention": "attention", "Held": "held" }[.] // "other");
def priorityKey: str as $p | ({ "low": "app.service-desk.priority-low.label", "normal": "app.service-desk.priority-normal.label", "high": "app.service-desk.priority-high.label", "urgent": "app.service-desk.priority-urgent.label" }[$p] // "");
def kindKey: str as $k | ({ "Bug": "app.service-desk.kind-bug.label", "FeatureRequest": "app.service-desk.kind-feature-request.label", "question": "app.service-desk.kind-question.label", "incident": "app.service-desk.kind-incident.label", "problem": "app.service-desk.kind-problem.label", "task": "app.service-desk.kind-task.label" }[$k] // "");
def withKeys: . + { statusCode: (.label | statusCodeOf), labelKey: (.label | statusCodeOf | statusKey(.)), labelParams: { status: .label }, priorityKey: (.priority | priorityKey), kindKey: (.kind | kindKey) };
{{- end -}}
