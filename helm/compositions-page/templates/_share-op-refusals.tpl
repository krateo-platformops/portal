{{/* COPIED FROM helm/settings-page/templates/_share-op-refusals.tpl so this chart can include the share defines (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/* WHAT A REFUSED WRITE OF THE SHARE FORM SAYS. A form submit that writes a SET (a Role, then its RoleBinding) is run by the frontend as an
     ordered set, and the op that fails says its own words: its errorMessage and errorMessageCases (frontend hooks/runRestSet.ts opFailureWords).
     The same words on the action itself are never read for a set, so a 409 (the Role is already there) used to show the apiserver's English
     sentence and a 403 (a level the person does not hold) the generic set notice. `.json` is the submitted answers (frontend hooks/runRestOps.ts). */}}
{{- define "settings.shareOpRefusals" -}}
errorMessage: "Sharing did not finish. Part of it may be written: open the list below, it shows what is left to finish."
errorMessageKey: app.settings.access-share.error
errorMessageCases:
  - status: '403'
    key: app.settings.access-share.refused
    fallback: "You can't give more than you hold. For one of these compositions you don't hold the level you chose. Choose a lower one, or pick other compositions."
  - status: '409'
    key: app.settings.access-share.conflict-restart
    params:
      subject: '${ if .json.subjectKind == "Group" then (((.json.group // "") | split("~")) as $g | if ($g | length) >= 3 then ($g[2:] | join("~")) else (.json.subjectName // "") end) else (.json.subjectName // "") end }'
    fallback: "{subject} already has access to this composition. To change what they can do, stop that share in the list below, then share again."
{{- end }}
