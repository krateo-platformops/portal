{{/* The part both rules of the admins-read policy share: the discovery context, the one target and the foreach that
     writes the rules. Two rules take it so that they cannot drift apart: they differ only in WHAT TRIGGERS them
     (see rbac.admins-read.yaml). Called with: role, denyCore, denyGroups, rerun (the rule's mutateExistingOnPolicyUpdate). */}}
{{- define "portal.adminsRead.rule" -}}
context:
  # core group: names of the /api/v1 resources, no subresource (`pods/exec`), nothing in the deny-list, readable.
  - name: coreResources
    apiCall:
      urlPath: /api/v1
      jmesPath: |-
        resources[?!contains(name, '/') && (contains(verbs, 'get') || contains(verbs, 'list')) && !contains(`{{ .denyCore | toJson }}`, name)].name | sort(@)
  # every version of every other group the cluster serves, minus the deny-list: [{groupVersion: "<group>/<version>"}].
  - name: servedGroupVersions
    apiCall:
      urlPath: /apis
      jmesPath: |-
        groups[?!contains(`{{ .denyGroups | toJson }}`, name)].versions[].{groupVersion: groupVersion} | sort_by(@, &groupVersion)
mutate:
  mutateExistingOnPolicyUpdate: {{ .rerun }}
  targets:
    - apiVersion: rbac.authorization.k8s.io/v1
      kind: ClusterRole
      name: {{ .role }}
  # One update of the role: the first step REPLACES the rules with the core rule, each later step appends one group version.
  foreach:
    - list: "`[1]`"
      patchesJson6902: |-
        - op: add
          path: /rules
          value:
            - apiGroups: [""]
              resources: {{ "{{" }} coreResources {{ "}}" }}
              verbs: [get, list, watch]
    - list: servedGroupVersions
      context:
        # that group version's resources: top-level only (no subresource, so no `pods/exec`-like get), readable.
        - name: groupResources
          apiCall:
            urlPath: "/apis/{{ "{{" }} element.groupVersion {{ "}}" }}"
            jmesPath: |-
              resources[?!contains(name, '/') && (contains(verbs, 'get') || contains(verbs, 'list'))].name | sort(@)
            default: []
      preconditions:
        all:
          - key: "{{ "{{" }} length(groupResources) {{ "}}" }}"
            operator: GreaterThan
            value: 0
      patchesJson6902: |-
        - op: add
          path: /rules/-
          value:
            apiGroups: ["{{ "{{" }} split(element.groupVersion, '/')[0] {{ "}}" }}"]
            resources: {{ "{{" }} groupResources {{ "}}" }}
            verbs: [get, list, watch]
{{- end -}}
