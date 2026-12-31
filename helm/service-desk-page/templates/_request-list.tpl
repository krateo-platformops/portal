{{/*
  ALL REQUESTS OF THE ORGANIZATION. Beside the ZendeskRequests (one per request raised in the portal), zendesk-kog can serve ONE read-only
  object per organization (kind ZendeskRequestOverview), in the organization's namespace: the organization's requests as its support contact may see them, whatever
  channel they came in by. The queue merges the two. Where the kind is not installed, or the reader has no right on it, the page is as without it.

  servicedesk.requestListPlural      the kind's name in a path and in a right. THE ONE PLACE that names it for the chart.
  servicedesk.requestListAPIVersion  where it is served.
  servicedesk.listDefs               the jq that reads one list object.

  WHO READS A LIST: whoever may `list` that kind in its namespace (zendesk-organisations' listReaderGroups). Not the right on
  zendeskrequests: a list also holds requests sent by mail. This chart grants neither.

  NOT READ IS NEVER NONE. A list's state comes from whether it has items and from the STATUS of its Ready condition, never from a message:
    no status.items               not-checked   it was never read (`items: []` is a list that was read and is empty)
    items, and Ready is True      ok
    items, and Ready is not True  stale         the last list that could be read, and since when (Ready's lastTransitionTime)
  `truncated` is true when the service desk holds more than the items, which are then the ones that changed last; `total` is how many it holds, null or
  missing when it did not say.
*/}}
{{- define "servicedesk.requestListPlural" -}}zendeskrequestoverviews{{- end -}}
{{- define "servicedesk.requestListAPIVersion" -}}{{ include "servicedesk.zendeskGroup" . }}/v1alpha1{{- end -}}

{{- define "servicedesk.listDefs" -}}
def listReady: [ (((.status | obj).conditions // []) | if type == "array" then .[] else empty end) | select(type == "object" and .type == "Ready") ] | .[0] // {};
def listState:
  if ((.status | obj).items | type) != "array" then "not-checked"
  elif listReady.status == "True" then "ok"
  else "stale" end;
def listOrg: ((((.metadata | obj).annotations | obj)["zendesk.krateo.io/organization"] | str) as $n | if $n != "" then $n else ((.metadata | obj).namespace | str) end);
def asId: if . == null then "" else tostring end;
# One item of a list as a row of the queue. It has no object here, so it has no page, no raiser and no kind.
def listRow($ns):
  (.status | str) as $zd
  | (.priority | str) as $p
  | ([ zdStatuses[] | select(.key == $zd) ] | .[0]) as $known
  | { name: "", namespace: $ns, subject: ((.subject | str) as $s | if $s != "" then $s else "—" end), description: "", priority: $p, kind: "", priorityText: ($p | priorityLabel), kindText: ("" | kindLabel),
      priorityKey: ($p | priorityKey), kindKey: "", id: (.id | asId), zendeskStatus: $zd, state: "filed",
      label: (if $known != null then $known.label elif $zd != "" then $zd else "—" end), labelKey: (if $known != null then $known.labelKey else "" end),
      statusCode: (if $known != null then $known.key else "" end), color: (if $known != null then $known.color else "gray" end), lastKnown: false,
      org: { namespace: $ns, name: "" }, raisedBy: "", raisedBySlug: "", created: (.createdAt | str), updated: (.updatedAt | str), portalCreated: "",
      source: "list", origin: (if .fromPortal == true then "portal" else "other" end) };
# The items of the lists, without those a ZendeskRequest of the SAME namespace already is: by request number, else by the portal's reference
# (items[].reference = spec.krateo_reference, exactly). The reference is asked only for a ZendeskRequest that has no number yet: it is filed, but its
# number is not written back. An empty or missing reference is nobody's, and one that several items carry says nothing about which of them it is. Without
# the field such a request is two rows until its number arrives. The same number or reference in another namespace is another request.
def listRows($requests):
  ([ $requests[] | select(type == "object") | { ns: ((.metadata | obj).namespace | str), id: ((.status | obj).id | asId), ref: ((.spec | obj).krateo_reference | str) } ]) as $all
  | ([ $all[] | select(.id != "") ]) as $mine
  | ([ $all[] | select(.id == "" and .ref != "") ]) as $unnumbered
  | [ .[] | ((.metadata | obj).namespace | str) as $ns | select(listState != "not-checked")
      | ([ .status.items[] | objects | (.reference | str) | select(. != "") ]) as $refs
      | (.status.items[] | objects)
      | (.id | asId) as $id | (.reference | str) as $ref
      | select([ $mine[] | select(.ns == $ns and .id == $id) ] | length == 0)
      | select($ref == "" or ([ $unnumbered[] | select(.ns == $ns and .ref == $ref) ] | length) == 0 or ([ $refs[] | select(. == $ref) ] | length) > 1)
      | listRow($ns) ]
  | [ .[] | select(.id == "") ] + ([ .[] | select(.id != "") ] | unique_by([.namespace, .id]));
{{- end -}}
