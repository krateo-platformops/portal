{{/* COPIED FROM helm/incidents-page/templates/_composition-link.tpl so alerts-page can include portal.compositionLinkDefs (a define lives in the chart that declares it). Keep it byte-identical below this header: scripts/test-copied-helpers.py. */}}
{{/*
  portal.compositionLinkDefs — the composition an Alert or an Incident is about, as a link to its page.

  ONE rule for both pages (an incident links as its alert does): the five krateo.io/composition-{namespace,name,kind,group,resource}
  labels alert-provider writes (>= 0.2.96) are ALL there or the object has no link at all, and a link is built only to a composition in
  the OBJECT'S OWN namespace (a tenant's page never links across namespaces). The version in the link is one in which
  the composition's RESOURCE is really served, never just the group's preferred one (each chart brings its own version into the same
  group, so the preferred version may not know the kind at all): the page reads the group's discovery document (/apis/<group>) and,
  for each version it lists, that version's own document (/apis/<group>/<version>); both are readable by every authenticated caller.
  `compVersion` takes the group document, the version documents and the resource's plural, and gives the preferred version when it
  serves the resource, otherwise the last version in the group's order that does; "" when none does or discovery was not served,
  and the link then goes to the composition without a version it cannot name (the page finds it by group and kind).

    compLabels($o)            the five labels of an object as {namespace, name, kind, group, resource}, or null unless all five are set;
    compVersion($g; $vs; $res)  the version of the group in which $res is served (see above), "" if there is none;
    aboutNo($a)               true when the Alert carries observability.krateo.io/about-composition with exactly the value "false" (the composition that
                              brings the alert is not what the alert is about, so NO link is drawn, neither from the incident's labels nor from the
                              alert's); a missing annotation, any other value or an Alert that was not read is false, as before;
    compLink($cl; $ns; $ver)  {label, route, params} for labels $cl (compLabels, or null) of an object in namespace $ns, or all-empty
                              ("" route: the page draws no link, never a broken one).
  Free of single quotes, so it can sit in a single-quoted `${ ... }` expression; include it with
  `{{- include "portal.compositionLinkDefs" . | nindent N }}`.
*/}}
{{- define "portal.compositionLinkDefs" -}}
def compLabels($o): ($o.metadata.labels // {}) as $l | (["namespace", "name", "kind", "group", "resource"] | map($l["krateo.io/composition-" + .] // "")) as $v | if all($v[]; . != "") then { namespace: $v[0], name: $v[1], kind: $v[2], group: $v[3], resource: $v[4] } else null end;
def aboutNo($a): ((($a // {}) | objects | (.metadata.annotations // {})) | .["observability.krateo.io/about-composition"] // "") == "false";
def compVersion($g; $vs; $res): ($g // null) | if type == "object" then . as $gd | ([ ($vs // []) | [ . ] | flatten | .[] | objects | select(.kind == "APIResourceList" and ([ (.resources // [])[] | .name ] | index($res)) != null) | ((.groupVersion // "") | split("/")[1] // "") ] | map(select(. != ""))) as $served | ([ ($gd.versions // [])[] | .version | select(. as $v | $served | index($v) != null) ]) as $ord | ($gd.preferredVersion.version // "") as $p | (if ($ord | index($p)) != null then $p else ($ord | last // "") end) else "" end;
def compLink($cl; $ns; $ver): (if $cl != null and $cl.namespace == $ns then $cl else null end) as $c | if $c == null then { label: "", route: "", params: { kind: "", name: "" } } else { label: ($c.kind + " " + $c.name), route: ("/compositions/" + $c.namespace + "/" + $c.name + (if $ver != "" then "?apiVersion=" + (($c.group + "/" + $ver) | @uri) + "&kind=" + ($c.kind | @uri) else "" end)), params: { kind: $c.kind, name: $c.name } } end;
{{- end }}
