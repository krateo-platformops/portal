{{/*
  blueprints.controllerDefs: how a filter reads the controller of a blueprint (core-provider's spec.controller, status.controller and
  status.appliedControllerProfile, and the Deployment and ConfigMaps the controller runs with). Shared by blueprint-controller (the card and the
  settings form) and controller-pool (the pool's page), so that a value and its origin are worked out in one place.

    cFailed                   a step's error key holds an error (which one is not said here, so the words of portal.readFailureDefs are not needed);
    cNotServed($e)            every error of a step is a 404: the cluster does not serve that kind;
    cOne                      the first object of a step's answer, or null (one call answers an object, several a list);
    cSecs, cDur               a Go duration ("1h30m0s") as seconds, and as {count, unit} in the largest whole unit; null when it is neither;
    cMem                      a Kubernetes memory quantity as people read it ("660Mi" is "660 MiB");
    cManaged                  the definition belongs to the installation: Helm, Argo CD or Flux wrote it, so a change made here would be put back;
    cTargeted, cRemote        it names a target (the CRD then refuses a pool and scale to zero); its controller runs on another cluster;
    cPinned                   its chart is pinned to a digest: core-provider then always gives it a controller of its own;
    cDeploy                   what the page needs of the controller's Deployment, nothing else;
    cConfig                   the settings of a controller's ConfigMap this page names, nothing else;
    cRead($dep; $cfg; $flag; $key)  the value the controller runs with: {known, value}. An argument wins over the environment. known is false
                              when something it could stand in was not read; known with a null value is the controller's own built-in value;
    cBase($dep; $cfg; $key)   the same, of the environment alone: the installation's value;
    cMember                   one CompositionDefinition as a row of a pool;
    cPoolOf                   the pool a cMember runs in, or has named and will move into; "" for none;
    cHeldPools                of a list of cMember, the pools that run a blueprint of the installation (cManaged): no page offers them as a place to move to.
*/}}
{{- define "blueprints.controllerDefs" -}}
def cFailed: ([ [.] | flatten[] | select(. != null and . != "") ] | length) > 0;
def cNotServed($e): if $e == null then false else ([ $e | if type == "array" then .[] else . end ]) as $l | ($l | length) > 0 and all($l[]; type == "object" and .code == 404) end;
def cOne: [ . ] | flatten | map(objects) | .[0] // null;
def cUnits: { h: 3600, m: 60, s: 1, ms: 0.001, us: 0.000001, "µs": 0.000001, ns: 0.000000001 };
def cSecs: ((. // "") | tostring) as $t | if ($t | test("^([0-9]+([.][0-9]+)?(ns|us|µs|ms|s|m|h))+$")) then ([ $t | match("([0-9]+(?:[.][0-9]+)?)(ns|us|µs|ms|s|m|h)"; "g") | .captures | ((.[0].string | tonumber) * cUnits[.[1].string]) ] | add) else null end;
def cDur: cSecs as $s | if $s == null or $s <= 0 then null elif (($s / 3600) | floor) * 3600 == $s then { count: (($s / 3600) | floor), unit: "hours" } elif (($s / 60) | floor) * 60 == $s then { count: (($s / 60) | floor), unit: "minutes" } elif ($s | floor) == $s then { count: ($s | floor), unit: "seconds" } else null end;
def cDurWords: (.count | tostring) + " " + (if .count == 1 then (.unit | rtrimstr("s")) else .unit end);
def cMem: ((. // "") | tostring) as $t | if ($t | test("^[0-9]+([.][0-9]+)?(Ki|Mi|Gi|Ti|k|M|G|T)?$")) then ($t | capture("^(?<n>[0-9]+([.][0-9]+)?)(?<u>[A-Za-z]*)$")) as $q | ($q.n | tonumber) as $n | if $q.u == "" and $n >= 1048576 and (($n / 1048576) | floor) * 1048576 == $n then ((($n / 1048576) | tostring) + "Mi" | cMem) elif $q.u == "Mi" and $n >= 1024 and (($n / 1024) | floor) * 1024 == $n then ((($n / 1024) | tostring) + " GiB") else ($q.n + " " + ({ Ki: "KiB", Mi: "MiB", Gi: "GiB", Ti: "TiB", k: "kB", M: "MB", G: "GB", T: "TB" }[$q.u] // "B")) end else $t end;
def cManaged: (.metadata.labels // {}) as $l | (.metadata.annotations // {}) as $a | (($l["app.kubernetes.io/managed-by"] // "") == "Helm") or (($a["meta.helm.sh/release-name"] // "") != "") or (($a["argocd.argoproj.io/tracking-id"] // "") != "") or (($l["kustomize.toolkit.fluxcd.io/name"] // "") != "") or (($l["helm.toolkit.fluxcd.io/name"] // "") != "");
def cTargeted: (.spec.deploy.targetRef.name // "") != "";
def cRemote: (.status.target.mode // "Local") == "Remote";
def cPinned: (.spec.chart.digest // "") != "";
def cKeys: [ "COMPOSITION_CONTROLLER_WORKERS", "COMPOSITION_CONTROLLER_RESYNC_INTERVAL", "COMPOSITION_CONTROLLER_HELM_TIMEOUT", "COMPOSITION_CONTROLLER_SATURATION_ENABLED", "COMPOSITION_CONTROLLER_POOL_WORKERS" ];
def cDeploy: if (.metadata.name // "") == "" then empty else (.spec.template.spec.containers[0]? // {}) as $c | { name: .metadata.name, desired: (.spec.replicas // 1), ready: (.status.readyReplicas // 0), args: [ ($c.args // [])[] | strings | select(test("^--?(workers|resync-interval)=")) ], env: ([ ($c.env // [])[] | objects | select((.name as $n | cKeys | index($n)) != null and (.value | type) == "string") | { key: .name, value: .value } ] | from_entries), from: [ ($c.envFrom // [])[] | (.configMapRef.name // "") | select(test("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")) ], memReq: ($c.resources.requests.memory // ""), memLim: ($c.resources.limits.memory // "") } end;
def cConfig: { metadata: { name: (.metadata.name // "") }, data: ((.data // {}) | with_entries(select(.key as $k | (cKeys | index($k)) != null))) };
def cAllRead($dep; $cfg): $dep != null and ([ $dep.from[] as $n | any($cfg[]; .metadata.name == $n) ] | all);
def cEnv($dep; $cfg; $key): ($dep.env[$key] // ([ $dep.from[] as $n | $cfg[] | select(.metadata.name == $n) | .data[$key] // empty ] | last)) // null;
def cBase($dep; $cfg; $key): if $dep == null then { known: false } elif ($dep.env[$key] // null) != null then { known: true, value: $dep.env[$key] } elif (cAllRead($dep; $cfg) | not) then { known: false } else { known: true, value: cEnv($dep; $cfg; $key) } end;
def cRead($dep; $cfg; $flag; $key): (if $dep == null then null else ([ $dep.args[] | capture("^--?(?<f>[a-z-]+)=(?<v>.*)$") | select(.f == $flag) | .v ] | last) end) as $arg | if $arg != null then { known: true, value: $arg } else cBase($dep; $cfg; $key) end;
def cMember: { name: (.metadata.name // ""), ns: (.metadata.namespace // ""), managed: cManaged, targeted: cTargeted, pinned: cPinned, follower: ((.status.owner.name // "") != ""), reported: ((.status.controller // null) != null), specPool: (.spec.controller.pool // ""), pool: (if (.status.controller.mode // "") == "Pool" then (.status.controller.pool // "") else "" end), poolNs: (if (.status.controller.mode // "") == "Pool" then (.status.controller.namespace // "") else "" end), deployment: (if (.status.controller.mode // "") == "Pool" then (.status.controller.deployment // "") else "" end), workers: (.spec.controller.workers // null), interval: (.spec.controller.resyncInterval // ""), profile: (.spec.controller.profile // ""), zero: (.spec.controller.scaleToZero == true), applied: { name: (.status.appliedControllerProfile.name // ""), interval: (.status.appliedControllerProfile.resyncInterval // "") }, conds: [ (.status.conditions // [])[] | { type, status, reason } ] };
def cPoolOf: if .pool != "" then .pool elif (.pinned or .targeted) then "" else .specPool end;
def cHeldPools: [ .[] | select(.managed) | cPoolOf | select(. != "") ] | unique;
def cInPool($ns; $pool): (.pool == $pool and .poolNs == $ns) or (.pool == "" and .specPool == $pool and (.pinned | not) and (.targeted | not));
def cDurCell($raw): ($raw | cDur) as $d | if $d == null then { value: ($raw | tostring) } else { value: ($d | cDurWords), valueKey: "app.blueprints.controller.duration", valueParams: { count: $d.count, unit: $d.unit } } end;
def cUnreadCell: { value: "Not readable", valueKey: "app.blueprints.controller.not-readable" };
def cBuiltinCell: { value: "The controller’s built-in value", valueKey: "app.blueprints.controller.built-in" };
{{- end -}}
