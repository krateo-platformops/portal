{{/*
  groups.errorCases: what a refused change says, for every change this chart sends to the groups service: ONE list, so no action can forget a
  refusal and the sentences never differ between actions. The service's code is the start of the Status message ("in_use: ..."); `reason` is shared
  between several codes (Conflict for in_use, already_exists, people_changed and membership_changed), so the case is chosen on the code, never on the reason. A 409 whose code is not listed here has no case: the action says its own sentence. The service's
  own text is never shown: the sentences are the catalog's. The second factor is not here (its refusal carries the platform's own marker, not a code): the portal's verification window opens by itself, and a
  failed or cancelled one says so itself. Retry-After is shown by the action. What a refused delete leaves standing (in_use) and the new number of people (people_changed) are NOT said here: the delete button sets a page extra, the page rereads, and the page says them from fresh data, so each of these two is one short sentence.
  Included with `nindent` under an action's `errorMessageCases:`.
*/}}
{{- define "groups.errorCases" -}}
- status: "409"
  when: '${ (.response.message // "") | startswith("too_many_people:") }'
  key: app.groups.refusal.too-many-people
  fallback: This group is too large to delete here.
- status: "503"
  when: '${ ((.response.details.causes // []) | map(select(.reason == "OutcomeUnknown")) | length) > 0 }'
  key: app.groups.refusal.outcome-unknown
  fallback: It’s not clear whether this was done. Look at the group again.
- status: "409"
  when: '${ (.response.message // "") | startswith("in_use:") }'
  key: app.groups.refusal.in-use
  fallback: This group can’t be deleted yet. What still uses it is listed on the page.
- status: "409"
  when: '${ (.response.message // "") | startswith("people_changed:") }'
  key: app.groups.refusal.people-changed
  fallback: The group’s people changed. Nothing was deleted. Check the new number, then delete again.
- status: "409"
  when: '${ (.response.message // "") | startswith("membership_changed:") }'
  key: app.groups.refusal.membership-changed
  fallback: This person’s membership was changed in the meantime. Nothing was changed. Look at the group again.
- status: "409"
  when: '${ (.response.message // "") | startswith("already_exists:") }'
  key: app.groups.refusal.already-exists
  fallback: A group with this name already exists here. Choose another name, or open the existing group.
- status: "403"
  when: '${ (.response.message // "") | startswith("protected_group:") }'
  key: app.groups.refusal.protected
  fallback: This group is protected. It gives rights over the whole platform, so it can’t be changed here.
- status: "403"
  when: '${ (.response.message // "") | startswith("from_installation_settings:") }'
  key: app.groups.refusal.from-settings
  fallback: This is set in the installation’s settings, so it can’t be changed here. The installation would put it back.
- status: "403"
  when: '${ (.response.message // "") | startswith("reserved_group:") }'
  key: app.groups.refusal.reserved
  fallback: "People can’t be added to this group: its name is reserved for the platform, and nobody in it could sign in."
- status: "403"
  when: '${ (.response.message // "") | startswith("full_names_needed:") }'
  key: app.groups.refusal.full-names
  fallback: "Groups can’t be changed here yet: this installation’s sign-in sends short group names."
- status: "403"
  when: '${ (.response.message // "") | startswith("wrong_origin:") }'
  key: app.groups.refusal.wrong-origin
  fallback: The change was refused because it did not come from this portal. Reload the page and try again. Nothing was changed.
- status: "403"
  when: '${ (.response.message // "") | (startswith("krateo:step-up-required") or startswith("second_factor_needed:")) }'
  key: app.groups.refusal.step-up
  fallback: This change needs additional verification, which wasn’t completed. Nothing was changed. Try again and confirm your identity.
- status: "403"
  when: '${ ((.response.message // "") | startswith("not_an_administrator:")) or ((.response.message // "") == "") }'
  key: app.groups.refusal.not-admin
  fallback: Only platform administrators can change groups.
- status: "404"
  when: '${ (.response.message // "") | startswith("person_not_found:") }'
  key: app.groups.refusal.person-not-found
  fallback: There is no person with that username in the sign-in system. Nothing was changed.
- status: "404"
  key: app.groups.refusal.not-found
  fallback: This group no longer exists. Go back to the list of groups.
- status: "422"
  key: app.groups.refusal.invalid-name-or-depth
  fallback: "This group can’t be created like this. A name uses lowercase letters, digits and hyphens, starts and ends with a letter or a digit and has at most 63 characters, for example orders-team. Groups go at most 5 levels deep."
- status: "400"
  key: app.groups.refusal.bad-request
  fallback: The change was not understood. Nothing was changed. Reload the page and try again.
- status: "401"
  key: app.groups.refusal.not-signed-in
  fallback: Your sign-in has ended. Sign in again, then repeat the change.
- status: "429"
  key: app.groups.refusal.too-many
  fallback: Too many changes in a short time. Try again in a moment.
- status: "503"
  key: app.groups.refusal.unavailable
  fallback: The sign-in system didn’t answer. Nothing was changed. Try again in a moment.
{{- end }}

{{/* Where a refusal's causes link to when the cause is an object the installation declares (reason = the object's kind, field = namespace/name): one entry per
     kind in `declaredKinds`, to the resources page. A kind with no entry is shown as text by the frontend. The items alone, and the same under `causeLinks:`
     (nothing at all when no kind is listed). */}}
{{- define "groups.declaredCauseLinkItems" -}}
{{- range (.Values.declaredKinds | default list) }}
- reason: {{ .kind | quote }}
  split: /
  parts: [namespace, name]
  label: Declared by ${name} in ${namespace}
  labelKey: app.groups.group-banner-declared.item
  labelParams:
    name: ${name}
    namespace: ${namespace}
  path: {{ printf "/resources/${namespace}/%s/%s/${name}" .apiVersion .plural | quote }}
{{- end }}
{{- end -}}
{{- define "groups.declaredCauseLinks" -}}
{{- if (.Values.declaredKinds | default list) }}
causeLinks:
  {{- include "groups.declaredCauseLinkItems" . | nindent 2 }}
{{- end }}
{{- end -}}
