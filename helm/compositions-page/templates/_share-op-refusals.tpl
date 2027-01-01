{{/* COPIED FROM helm/settings-page/templates/_share-op-refusals.tpl so this chart can include the share defines (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* WHAT A REFUSED WRITE OF THE SHARE FORM SAYS. A form submit that writes a SET (a Role, then its RoleBinding) is run by the frontend as an
     ordered set, and the op that fails says its own words: its errorMessage and errorMessageCases (frontend hooks/runRestSet.ts opFailureWords).
     The same words on the action itself are never read for a set, so a 409 (the Role is already there) used to show the apiserver's English
     sentence and a 403 (a level the person does not hold) the generic set notice.
     Every sentence says what was written: a refused Role means that no binding was written yet, so nobody was given anything (Roles of the compositions before it may stand, without
     effect); a refused binding means that the Roles are there and some bindings may be. `.json` is the submitted answers (frontend hooks/runRestOps.ts). */}}
{{/* Only a refusal (4xx) has a sentence here. With no answer, or a server error, nobody knows whether the write was made: an op with cases and no general sentence lets the frontend say exactly that. */}}
{{- define "settings.shareRoleRefusals" -}}
errorMessageCases:
  - status: '403'
    key: app.settings.access-share.refused-none
    fallback: "No access was given. Either you may not create roles there, or you don’t have the level you chose for one of these compositions. Choose a lower one, pick other compositions, or ask an administrator. Roles that were already written have no effect; whoever may see the list below finds them there."
  {{/* Where the list could be read the name was free when the button was pressed (share.readFirst); a person who may not read it learns here that the share is there. */}}
  - status: '409'
    key: app.settings.access-share.raced
    fallback: "No new access was given: one of these shares is there already, or was created in the meantime. Reload the page and look at the list below. If you can’t see the list, ask an administrator."
  - status: '4xx'
    key: app.settings.access-share.role-failed
    fallback: "No access was given: a role could not be created. Roles that were already written have no effect; whoever may see the list below finds them there."
{{- end }}
{{- define "settings.shareBindingRefusals" -}}
errorMessageCases:
  - status: '4xx'
    key: app.settings.access-share.error
    fallback: "Sharing did not finish. Part of it may be written: open the list below, it shows what is left to finish."
{{- end }}
