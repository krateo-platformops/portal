{{/*
  THE SPARSE CASE OF THE BLUEPRINT PAGE'S TWO COLUMNS, written once so the two Flex widgets (blueprint-detail-col-left and
  blueprint-detail-col-right) cannot drift apart: a jq boolean over the blueprint-detail answer. True when the wide left column would
  otherwise hold one short card (no running composition, no migrated-values alert, no input table, nothing it creates, no About beside
  it, no Deployed on) AND something stays on the right column when the Conditions card leaves it: the certification evidence, or About
  (a failed definition has no evidence, so About goes to the right). Then the Conditions card stands on the left, directly above Versions.
*/}}
{{- define "blueprints.detailSparse" -}}
(.rollup.state // "list") == "none" and ((.evidence.show // false) or ((.about.show // false) and ((.definitionAlert // null) != null))) and ((.migratedValues.alert // null) == null) and (((.inputsView.count // 0) > 0 or (.inputsView.denied // false) or (.inputsView.unread // false)) | not) and ((.contents.state // "none") == "none") and (((.about.show // false) and ((.definitionAlert // null) == null)) | not) and ((.deployedOn.show // false) | not)
{{- end }}
