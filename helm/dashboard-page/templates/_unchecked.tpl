{{/* WHICH SOURCES WERE NOT CHECKED, on dashboard-inbox's output. A source the caller can open whose read failed, and the agent gateway when its registration is not known
     (the "not checked" tile). One definition for the calm line and its second sentence (card.dashboard-needs-calm.yaml). */}}
{{- define "dashboard.uncheckedFlags" -}}
(.sources // []) as $src | ([ $src[] | select(.inView and .failed) | .key ]) as $bad
| (($src | map(select(.key == "agents" and .inView)) | length) > 0 and (($bad | index("agents")) != null or ((.agents.gatewayKnown // false) | not))) as $gw
| { incidents: (if ($bad | index("incidents")) != null then "yes" else "no" end), alerts: (if ($bad | index("alerts")) != null then "yes" else "no" end),
    gateway: (if $gw then "yes" else "no" end), reviews: (if ($bad | index("reviews")) != null then "yes" else "no" end),
    compositions: (if ($bad | index("compositions")) != null then "yes" else "no" end), clusters: (if ($bad | index("clusters")) != null then "yes" else "no" end) }
{{- end -}}
{{- define "dashboard.uncheckedAny" -}}
({{ include "dashboard.uncheckedFlags" . }}) | any(.[]; . == "yes")
{{- end -}}
