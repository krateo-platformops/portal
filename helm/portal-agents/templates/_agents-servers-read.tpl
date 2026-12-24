{{/* The reads and the join the Tool servers section and its drawer share. restaction.agents-servers (the page: figures, lists,
     matrix, bindings) and restaction.agents-server-detail (the drawer of the ONE picked server) include the same four steps and the same
     gateway join, so the two cannot disagree about a server; the drawer is a RESTAction of its own so that the page's widgets do not read
     the drawer's extras (rowServer, rowNamespace). Every step is a userAccessFilter list, so the caller's own rights decide, as before. */}}
{{- define "portal.agentsServersApi" }}
  - name: servers
    path: /apis/kagent.dev/v1alpha2/remotemcpservers
    verb: GET
    userAccessFilter:
      verb: list
      group: kagent.dev
      resource: remotemcpservers
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: serversError
  - name: agents
    path: /apis/kagent.dev/v1alpha2/agents
    verb: GET
    userAccessFilter:
      verb: list
      group: kagent.dev
      resource: agents
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: agentsError
  - name: backends
    path: /apis/agentgateway.dev/v1alpha1/agentgatewaybackends
    verb: GET
    userAccessFilter:
      verb: list
      group: agentgateway.dev
      resource: agentgatewaybackends
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: backendsError
  - name: routes
    path: /apis/gateway.networking.k8s.io/v1/httproutes
    verb: GET
    userAccessFilter:
      verb: list
      group: gateway.networking.k8s.io
      resource: httproutes
      namespaceFrom: .metadata.namespace
    continueOnError: true
    errorKey: routesError
{{- end }}
{{/* The jq every reader of those four steps starts with: the failed reads, the gateway join, the bindings, and serverFacts($s), what is
     known about ONE server (its namespace, endpoint, bindings, condition words, and the gateway word). It ends in `;` of a `def`: the
     expression that follows it is written without a leading pipe. */}}
{{- define "portal.agentsServersRead" }}
    . as $in
    | ( [ { k: "servers",  what: "Tool servers (remotemcpservers.kagent.dev)",             e: .serversError  },
        { k: "agents",   what: "Agents (agents.kagent.dev)",                             e: .agentsError   },
        { k: "backends", what: "Gateway backends (agentgatewaybackends.agentgateway.dev)", e: .backendsError },
        { k: "routes",   what: "HTTPRoutes (gateway.networking.k8s.io)",                 e: .routesError   } ]
      | map( ( if (.e | type) == "array" then (.e[0] // null) else .e end ) as $v
             | . + { failed: (.e != null),
                     why: ( if ($v | type) != "object" then "could not be read"
                            elif (($v.reason // "") == "NotFound") or (($v.code // 0) == 404) then "are not installed on this cluster"
                            elif (($v.reason // "") == "Forbidden") or (($v.code // 0) == 403) then "could not be read (permission denied)"
                            else ( "could not be read (" + ( ($v.reason // "") | if . == "" then (($v.code // 0) | tostring) else . end ) + ")" ) end ) } )
      | reduce .[] as $x ({}; .[$x.k] = $x) ) as $err
    | ( $err.servers.failed ) as $serversDenied
    | ( $err.agents.failed ) as $agentsDenied
    | ( ($err.backends.failed) or ($err.routes.failed) ) as $gwDenied
    | ( [ ((.servers.items // [])[].metadata.namespace),
          ((.agents.items // [])[].metadata.namespace),
          ((.backends.items // [])[].metadata.namespace),
          ((.routes.items // [])[].metadata.namespace) ] | map(select(. != null)) | unique ) as $knownNs
    | ( [ (.routes.items // [])[] | .metadata.namespace as $rns | (.spec.rules // [])[] | (.backendRefs // [])[]
          | select((.kind // "") == "AgentgatewayBackend") | ($rns + "/" + .name) ] | unique ) as $routed
    | ( [ (.backends.items // [])[] | select(.spec.mcp != null)
          | .metadata.namespace as $bns
          | select( ($bns + "/" + .metadata.name) as $k | $routed | any(. == $k) )
          | (.spec.mcp.targets // [])[] | { t: ., bns: $bns } ] ) as $mcpTargets
    | ( [ $mcpTargets[] | .bns as $bns | .t as $t
          | ( if (($t.static.backendRef.name) // "") != "" then ($bns + "/" + $t.static.backendRef.name)
              elif (($t.static.host) // "") != "" then
                ( ($t.static.host | split(":") | .[0] | split(".")) as $hp
                  | ( if ($hp | length) > 1 and ($hp[1] != "svc") then $hp[1] else $bns end ) + "/" + $hp[0] )
              else empty end ) ] | unique ) as $exposed
    | ( [ $mcpTargets[] | select( ((.t.static.backendRef.name // "") == "") and ((.t.static.host // "") == "") ) ] | length > 0 ) as $gwOpaque
    | ( ( [ (.backends.items // [])[] | select(.spec.mcp != null) ] | length ) > 0 ) as $gwSeen
    | ( ($gwDenied | not) and $gwSeen and ($gwOpaque | not) ) as $gwKnown
    | ( reduce ((.servers.items // [])[]) as $s ({};
          .[$s.metadata.namespace + "/" + $s.metadata.name] = [ ($s.status.discoveredTools // [])[] | .name ]) ) as $discovered
    | ( [ (.agents.items // [])[]
          | .metadata.name as $an | .metadata.namespace as $ans
          | ( (.spec.declarative.tools // [])
              | map(select((.type == "McpServer") and ((.mcpServer.name // "") != ""))) ) as $ts
          | ( [ $ts[] | { ns:   (.mcpServer.namespace // $ans),
                          n:    .mcpServer.name,
                          kind: (.mcpServer.kind // "RemoteMCPServer"),
                          grp:  (.mcpServer.apiGroup // "kagent.dev") } ] | unique )[] as $ref
          | ( [ $ts[] | select( ((.mcpServer.namespace // $ans) == $ref.ns)
                                and (.mcpServer.name == $ref.n)
                                and ((.mcpServer.kind // "RemoteMCPServer") == $ref.kind)
                                and ((.mcpServer.apiGroup // "kagent.dev") == $ref.grp) ) ] ) as $refs
          | ( ($ref.kind == "RemoteMCPServer") and ($ref.grp == "kagent.dev") ) as $isRemote
          | ( [ $refs[] | (.mcpServer.toolNames // [])[] ] | unique ) as $bound
          | ( [ $refs[] | (.mcpServer.requireApproval // [])[] ] | unique ) as $appr
          | ( if $isRemote then ($discovered[$ref.ns + "/" + $ref.n]) else null end ) as $disc
          | { agent: $an, ans: $ans, name: $ref.n, ns: $ref.ns, kind: $ref.kind, isRemote: $isRemote,
              key: ( if $isRemote then ($ref.ns + "/" + $ref.n) else "" end ),
              bound: $bound, approvals: $appr,
              served: ( if ($isRemote | not) or $disc == null or ($disc | length) == 0 then null
                        else [ $bound[] | select( . as $t | $disc | any(. == $t) ) ] end ) } ] ) as $bindings
    | ( ( [ ((.agents.items // [])[].metadata.namespace),
            ((.servers.items // [])[].metadata.namespace),
            ($bindings[].ns) ] | map(select(. != null)) | unique | length ) > 1 ) as $multiNs
    | def serverFacts($s):
            ( $s.metadata.namespace ) as $ns
          | ( $s.spec.url // "" ) as $url
          | ( if $url == "" then "" else ($url | split("://") | (if length > 1 then .[1] else .[0] end) | split("/") | .[0] | split(":") | .[0]) end ) as $host
          | ( $host | split(".") ) as $hp
          | ( $hp[0] // "" ) as $svc
          | ( if ($hp | length) > 1 and ($hp[1] != "svc") then $hp[1] else $ns end ) as $hns
          | ( ($hp | length) == 1
              or ($host | endswith(".svc"))
              or ($host | endswith(".svc.cluster.local"))
              or ($host | endswith(".cluster.local"))
              or ( ($hp | length) == 2 and ($knownNs | any(. == $hp[1])) ) ) as $inCluster
          | ( ($inCluster | not)
              and ( (($hp | length) == 2) or ( [ ($hp | last) | tonumber? ] | length > 0 ) ) ) as $hostUnsure
          | ( [ $bindings[] | select(.isRemote and (.key == ($ns + "/" + $s.metadata.name))) ] ) as $cons
          | ( [ ($s.status.conditions // [])[]
                | select( ((.type == "Ready" or .type == "Accepted") and .status == "True") | not )
                | { label: ( if .status == "True" then .type
                             elif .status == "False" then ("Not" + .type)
                             else (.type + "Unknown") end ),
                    bad: (.status == "False") } ] ) as $exc
          | ( if $url == "" then null
              elif $hostUnsure then null
              elif ($inCluster | not) then "external endpoint"
              elif ($gwKnown | not) then null
              elif ( ($hns + "/" + $svc) as $x | $exposed | any(. == $x) ) then null
              else "no gateway route" end ) as $gw
          | { ns: $ns, url: $url, cons: $cons, exc: $exc, gw: $gw, acc: ([ ($s.status.conditions // [])[] | select(.type == "Accepted" and .status == "True") ] | length > 0) };
{{- end }}
