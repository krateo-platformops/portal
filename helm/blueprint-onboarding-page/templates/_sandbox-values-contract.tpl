{{/* THE CONTRACT BETWEEN THIS PAGE AND THE PLATFORM'S SANDBOX, in one place. Everything the page assumes about the values a person types for a sandbox test is named here and nowhere else:
     a change agreed with the sandbox's owner (the blueprint-sandbox chart, its guard and its runner) touches this file. The agreed text on the platform's side is the sandbox values contract
     (draft 2, agreed); the numbers of its sections are given as "contract s<N>".

     THE OBJECT (s2). One ConfigMap per blueprint, `blueprint-sandbox-values-<blueprint>`, in the records namespace (recordsNamespace, beside `blueprint-record-<blueprint>`: the same name scheme, so the same
     <blueprint> and the same length limit), holding ONE data key, `values.yaml`, no binaryData: a YAML map, written by this page as JSON (JSON is YAML), of at most 4800 BYTES (contract s2; the chart's
     own sandbox-values.yaml keeps 65536). It holds ONLY WHAT DIFFERS FROM THE CHART (s3): the chart's values.yaml merged with its own sandbox-values.yaml is the base, and the page saves only the leaves
     that are not equal to it (a map is compared key by key, a list as a whole). The runner merges what is saved OVER the chart's own file by Helm's rules (s4): maps merge, a list is replaced whole,
     nothing is templated (`{{ ... }}` typed in a value stays text). The values are kept per blueprint and reused by the next run; a new version keeps them and the next run checks them again.

     WHO WRITES (s5). An approver (approverGroups of blueprint-rollout-settings), as the caller, AND with the second factor: a write on the installer's gated list opens the portal's own verification
     window before it is sent, and a refusal that starts with `krateo:step-up-required` starts the same flow, so the page has no text of its own for it and its error cases must not catch it. Create (POST),
     update (a merge PATCH here) are by name. CLEAR is a merge PATCH that writes an EMPTY document into `values.yaml` (the guard requires exactly that one key; an empty document counts as "no typed values";
     no delete right is needed). Everyone else reads.

     WHAT THE SERVER STAMPS (s5), never the page: the annotations `krateo.io/values-set-by` (who), `krateo.io/values-set-at` (when, RFC 3339) and `krateo.io/values-sha256` (the hash of the exact bytes of
     `values.yaml`). The page WRITES NO annotation or label under `krateo.io/` (the guard refuses a stamp it did not set: `stamp-forged`); it only reads these three.

     WHAT A WRITE CAN BE REFUSED FOR (s5). The refusal carries `blueprint-sandbox-values[<code>]:` after the policy's own prefix; the codes are the closed list below, the page translates by code and never shows
     the sentence. `step-up` is the exception: it has no bracket and is left to the portal's step-up flow. A credential: the server refuses a value that LOOKS like one (a guard against pasting, not a
     guarantee: a short low-entropy secret under a weak key name passes, and so does a credential under a key with no such word), and the page says so.

     WHAT THE VERDICT SAYS (s6, s7). The rollout ConfigMap carries `<blueprint>.tested-values-typed`: the `values-sha256` of the typed values the test used, or `none` when there were none (an absent key counts as
     `none`). A pass counts only while it equals the current stamp (`values-sha256` of the object, or `none` when the object is absent or its document is empty); a change or a deletion after the pass makes them differ,
     and the server refuses the approval. The page shows that, offers Run again and disables Approve with the reason. A failed test may name `typed-missing` or `typed-schema` as its reason.

     DURING A RUN (s4, s9). The runner reads the typed values ONCE, at the start, from its own copy: a save made while a run is going applies to the next run, and the page says the run used the earlier values.

     DETECTION (s11). A sandbox whose runner does not read this ConfigMap would run a test that ignores the values. The page therefore offers the form only when the platform says it reads them: a read-only
     ConfigMap `blueprint-sandbox-capabilities` in the sandbox namespace whose key `sandboxValues` is `v1` (rendered last, by the release that installs the guard, the copy and the rollout rule). Absent,
     unreadable or any other value, the page says the platform's sandbox does not read saved values yet and offers the chart's sandbox-values.yaml as the only way.

     WHAT IS NEVER OFFERED. A property the chart's schema marks `format: password` or `writeOnly`, or a list or map of them, or one inside a combinator, is not a field of the form (the server's check is by value, the
     page's is by the schema, and each catches what the other cannot). A password can only come from the chart's own file.

     WHAT IS PUT IN THE PAGE. Only the chart's values for the fields the form offers (the `base` the payload is compared with): a value of the chart's own sandbox-values.yaml that the form does not offer, a password above
     all, never reaches the page. When that base is larger than maxBase bytes the form is not offered, and the page says why and points to the chart's sandbox-values.yaml. */}}
{{- define "blueprint-onboarding.sv.prefix" -}}blueprint-sandbox-values-{{- end -}}
{{- define "blueprint-onboarding.sv.ns" -}}{{ .Values.sandboxValuesNamespace | default .Values.recordsNamespace }}{{- end -}}
{{- define "blueprint-onboarding.sv.key" -}}values.yaml{{- end -}}
{{- define "blueprint-onboarding.sv.maxBytes" -}}4800{{- end -}}
{{- define "blueprint-onboarding.sv.maxBase" -}}65536{{- end -}}
{{- define "blueprint-onboarding.sv.annSetBy" -}}krateo.io/values-set-by{{- end -}}
{{- define "blueprint-onboarding.sv.annSetAt" -}}krateo.io/values-set-at{{- end -}}
{{- define "blueprint-onboarding.sv.annSha" -}}krateo.io/values-sha256{{- end -}}
{{- define "blueprint-onboarding.sv.testedKey" -}}.tested-values-typed{{- end -}}
{{- define "blueprint-onboarding.sv.none" -}}none{{- end -}}
{{- define "blueprint-onboarding.sv.codePrefix" -}}blueprint-sandbox-values[{{- end -}}
{{- define "blueprint-onboarding.sv.capName" -}}blueprint-sandbox-capabilities{{- end -}}
{{- define "blueprint-onboarding.sv.capKey" -}}sandboxValues{{- end -}}
{{- define "blueprint-onboarding.sv.capValue" -}}v1{{- end -}}
