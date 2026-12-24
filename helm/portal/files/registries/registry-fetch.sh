#!/bin/sh
# Marketplace registry fetcher. Reads Helm repository indexes, records what happened on each
# MarketplaceRegistry / RegistryProbe, and keeps the aggregated index ConfigMap the catalog reads.
#
#   MODE=all            every MarketplaceRegistry: fetch the enabled ones, prune the ConfigMap of the rest
#   MODE=one  NAME=x    the MarketplaceRegistry x
#   MODE=probe NAME=x   the RegistryProbe x (a test fetch: nothing is written to the ConfigMap)
#
# Environment: NAMESPACE, INDEX_CONFIGMAP, CREDENTIALS_CONFIGMAP, BUILTIN_CONFIGMAP, CREDENTIALS_NAMESPACE (empty = no
# private registries), LISTED_ANNOTATION and LISTED_VALUE (a chart whose newest version carries that
# annotation with that value is one the Marketplace lists), MAX_INDEX_BYTES.
#
# A registry's credentials are read from ONE Secret in CREDENTIALS_NAMESPACE, named by credentialsRef:
# `token` (sent as a bearer token), or `username` and `password` (basic auth), and optionally
# `certificate-authority-data` (a base64 PEM). The secret never reaches a command line or the log.
# A Secret is sent ONLY if it carries the label krateo.io/registry-credentials=true and the annotation krateo.io/registry-url, whose
# scheme (https), host and port equal the registry's and whose path the registry's is under; over https only, redirects included.
# Otherwise nothing is fetched and the registry or probe fails with the reason CredentialsNotForThisAddress.
set -eu

API=marketplace.krateo.io
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
MAX_INDEX_BYTES=${MAX_INDEX_BYTES:-900000}   # the whole aggregated ConfigMap, shared by every registry

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

reason() {
  case "$1" in
    400) echo "400 Bad Request" ;; 401) echo "401 Unauthorized" ;; 403) echo "403 Forbidden" ;;
    404) echo "404 Not Found" ;; 429) echo "429 Too Many Requests" ;;
    500) echo "500 Internal Server Error" ;; 502) echo "502 Bad Gateway" ;;
    503) echo "503 Service Unavailable" ;; 504) echo "504 Gateway Timeout" ;;
    *) echo "HTTP $1" ;;
  esac
}

# url_parts URL -> one JSON line {scheme, host, port, segs, url} for an http(s) URL whose authority is a plain host (letters, digits, dots,
# dashes) with an optional port and NO userinfo; prints nothing and exits non-zero (jq -e) for anything else: `user@host`, an IPv6
# literal, a backslash, a space or any control character (a line break included), a `?` or a `#` (a query or a fragment is not part of a
# registry's address), a `%` or a dot segment in the path. Compared as PARTS, never as a string prefix, so
# https://charts.acme.example.evil.com and https://charts.acme.example@evil.com are not https://charts.acme.example. `url` is the
# address REBUILT from the parts: it is what curl is given, never the typed text.
url_parts() {
  jq -ecn --arg u "$1" '
    ($u | select(test("[\u0001-\u001f\u007f]") | not)
        | capture("\\A(?<scheme>[hH][tT][tT][pP][sS]?)://(?<auth>[^/?#@\\\\\\s]+)(?<path>/[^?#\\\\\\s]*)?\\z")) as $m
    | ($m.auth | capture("\\A(?<host>[A-Za-z0-9.-]+)(?::(?<port>[0-9]{1,5}))?\\z")) as $a
    | ($m.scheme | ascii_downcase) as $s
    | (($m.path // "/") | split("/") | map(select(. != ""))) as $segs
    | ($a.host | ascii_downcase) as $h
    | (($a.port // (if $s == "https" then "443" else "80" end)) | tonumber) as $port
    | if ($segs | map(select(. == "." or . == ".." or contains("%"))) | length) > 0 then empty
      else { scheme: $s, host: $h, port: $port, segs: $segs,
             url: ($s + "://" + $h + ":" + ($port | tostring) + (if ($segs | length) > 0 then "/" + ($segs | join("/")) else "" end)) } end' 2> /dev/null
}

# credentials_match REGISTRY_URL SECRET_JSON_FILE -> 0 when the Secret may be sent to REGISTRY_URL; sets FETCH_MSG/FETCH_REASON otherwise.
# A Secret is a registry credential only if it carries the label krateo.io/registry-credentials=true AND the annotation
# krateo.io/registry-url naming the address it is for: the same scheme (https), host and port as the registry, and a path the
# registry's path is under. Anyone who may create a registry could otherwise name any Secret of the credentials namespace beside their
# own URL and have the fetcher send it there.
credentials_match() {
  url=$1 file=$2 cred=$3
  FETCH_REASON=CredentialsNotForThisAddress
  if [ "$(jq -r '.metadata.labels["krateo.io/registry-credentials"] // ""' "$file")" != true ]; then
    FETCH_MSG="The Secret $cred is not marked as a registry credential (label krateo.io/registry-credentials=true), so it is not sent."
    return 1
  fi
  want=$(jq -r '.metadata.annotations["krateo.io/registry-url"] // ""' "$file")
  if [ -z "$want" ]; then
    FETCH_MSG="The Secret $cred does not say which address it is for (annotation krateo.io/registry-url), so it is not sent."
    return 1
  fi
  have_p=$(url_parts "$url") || have_p=""
  want_p=$(url_parts "$want") || want_p=""
  if [ -z "$have_p" ] || [ -z "$want_p" ]; then
    FETCH_MSG="The registry address or the Secret's address is not a plain https address, so the Secret is not sent."
    return 1
  fi
  if ! jq -en --argjson h "$have_p" --argjson w "$want_p" \
    '$h.scheme == "https" and $w.scheme == "https" and $h.host == $w.host and $h.port == $w.port and ($h.segs[0:($w.segs | length)] == $w.segs)' > /dev/null 2>&1; then
    FETCH_MSG="The Secret $cred is for another address (or the registry is not https), so it is not sent."
    return 1
  fi
  FETCH_REASON=""
  return 0
}

# fetch URL CREDENTIALS_NAME -> $WORK/index.json (the trimmed index). Prints nothing; the outcome
# is in FETCH_OK (true|false), FETCH_MSG (the registry's own refusal, or OK) and FETCH_REASON (the cause when it failed:
# Unauthorized, Forbidden, NotFound, NotAnIndex, Unreachable, Redirected (with a credential), InvalidAddress, CredentialsMissing,
# CredentialsNotForThisAddress, HTTPError;
# IndexTooLarge is set by record_registry).
fetch() {
  url=$1 cred=$2
  FETCH_OK=false FETCH_MSG="" FETCH_REASON="" FETCH_MS=""
  : > "$WORK/curl.cfg"
  rm -f "$WORK/ca.pem"
  # curl is given the address REBUILT from its parsed parts, never the typed text.
  if ! have_p=$(url_parts "$url"); then
    FETCH_REASON=InvalidAddress
    FETCH_MSG="The address is not a plain web address: it must be http or https, with a host, an optional port and a path, and no user name, query (?), fragment (#), space or line break."
    return 0
  fi
  clean=$(printf '%s' "$have_p" | jq -r .url)
  proto='=http,https' redir='=http,https'
  follow=-L
  if [ -n "$cred" ]; then
    if [ -z "$CREDENTIALS_NAMESPACE" ]; then
      FETCH_REASON=CredentialsMissing
      FETCH_MSG="Credentials are not enabled on this installation (marketplace.registries.credentialsNamespace is not set)."
      return 0
    fi
    if ! kubectl get secret "$cred" -n "$CREDENTIALS_NAMESPACE" -o json > "$WORK/secret.json" 2> "$WORK/err"; then
      FETCH_REASON=CredentialsMissing
      FETCH_MSG="The Secret $cred was not found in $CREDENTIALS_NAMESPACE, or this fetcher may not read it."
      return 0
    fi
    # The decision is on the Secret's labels and annotations and the registry's address, BEFORE any value is read.
    if ! credentials_match "$url" "$WORK/secret.json" "$cred"; then
      rm -f "$WORK/secret.json"
      return 0
    fi
    # A value with a double quote, a backslash or a line break could add lines to the curl config (and so send the credential
    # elsewhere or change what is asked): such a Secret is refused before anything is written.
    if jq -e '[ .data.token, .data.username, .data.password | select(. != null) | @base64d | test("[\"\\\\\r\n]") ] | any' "$WORK/secret.json" > /dev/null 2>&1; then
      rm -f "$WORK/secret.json"
      FETCH_REASON=CredentialsMissing
      FETCH_MSG="The Secret $cred holds a token, user name or password with a double quote, a backslash or a line break, which cannot be sent safely. Use a value without them."
      return 0
    fi
    token=$(jq -r '.data.token // empty | @base64d' "$WORK/secret.json")
    user=$(jq -r '.data.username // empty | @base64d' "$WORK/secret.json")
    pass=$(jq -r '.data.password // empty | @base64d' "$WORK/secret.json")
    jq -r '.data["certificate-authority-data"] // empty | @base64d' "$WORK/secret.json" > "$WORK/ca.pem"
    [ -s "$WORK/ca.pem" ] || rm -f "$WORK/ca.pem"
    rm -f "$WORK/secret.json"
    if [ -n "$token" ]; then
      printf 'header = "Authorization: Bearer %s"\n' "$token" > "$WORK/curl.cfg"
    elif [ -n "$user" ]; then
      printf 'user = "%s:%s"\n' "$user" "$pass" > "$WORK/curl.cfg"
    else
      FETCH_REASON=CredentialsMissing
      FETCH_MSG="The Secret $cred holds neither a token nor a username and password."
      return 0
    fi
    # Credentials never travel over http and a redirect is NOT followed with one: the target may be the same host outside the path the
    # Secret is for. The fetch fails and says where it points, so the person can correct the address.
    proto='=https' redir='=https' follow=
  fi
  set -- -sS -g $follow --max-redirs 5 --proto "$proto" --proto-redir "$redir" --max-time 60 --max-filesize 50000000 -o "$WORK/index.yaml" -w '%{http_code} %{time_total} %{redirect_url}' -K "$WORK/curl.cfg"
  [ -f "$WORK/ca.pem" ] && set -- "$@" --cacert "$WORK/ca.pem"
  if ! out=$(curl "$@" "$clean/index.yaml" 2> "$WORK/err"); then
    FETCH_REASON=Unreachable
    FETCH_MSG=$(head -c 300 "$WORK/err" | tr '\n' ' ')
    return 0
  fi
  code=${out%% *}
  rest=${out#* }
  # curl's own time for the index file, whole request (every redirect followed included), as whole milliseconds. Left empty when curl wrote
  # no usable number: no value is better than a wrong one. A fetch faster than half a millisecond counts as 1, it was measured.
  secs=${rest%% *}
  where=$(printf '%s' "${rest#* }" | tr -d '[:cntrl:]' | head -c 300)
  case "$code" in
    2??) ;;
    3??) FETCH_REASON=Redirected; FETCH_MSG="$(reason "$code") to ${where:-another address}"; return 0 ;;
    401) FETCH_REASON=Unauthorized; FETCH_MSG=$(reason "$code"); return 0 ;;
    403) FETCH_REASON=Forbidden; FETCH_MSG=$(reason "$code"); return 0 ;;
    404) FETCH_REASON=NotFound; FETCH_MSG=$(reason "$code"); return 0 ;;
    *) FETCH_REASON=HTTPError; FETCH_MSG=$(reason "$code"); return 0 ;;
  esac
  if ! yq -o=json '.' "$WORK/index.yaml" > "$WORK/raw.json" 2> "$WORK/err"; then
    FETCH_REASON=NotAnIndex
    FETCH_MSG="The response is not valid YAML, so it is not a Helm index."
    return 0
  fi
  if ! jq -e '(.entries | type) == "object"' "$WORK/raw.json" > /dev/null 2>&1; then
    FETCH_REASON=NotAnIndex
    FETCH_MSG="The response has no entries, so it is not a Helm index."
    return 0
  fi
  # Only what the catalog readers use, so a real registry fits one ConfigMap (1 MiB): the NEWEST version of a chart in full
  # (krateo.io/* annotations only; `deprecated` only when it is the boolean true, Helm's own mark for a chart that is no longer maintained), every older version as its number alone (enough to offer and install it). Measured on a registry of
  # 819 charts and 3698 versions: 4.0 MB as served, 0.6 MB trimmed this way. A registry that is still too big is refused below,
  # with the size in the message, not cut.
  # A hand-made or broken index must be a result, never the end of the script. Helm skips an entry it cannot use and loads the rest, and so
  # does this: a chart whose value is not a list of versions, or whose versions have no name or no version, is left out and COUNTED
  # (SKIPPED, shown in the status). An index with no usable chart at all, or with no `entries` object, is NotAnIndex.
  # The NEWEST version of a chart is the highest STABLE semantic version (pre-releases only when there is no stable one; their parts compare as
  # numbers when numeric, so rc.10 > rc.2). Helm writes versions sorted, a hand-made index need not. A version that is not semver sorts below
  # every one that is.
  SKIPPED=0
  if ! jq -c 'def vkey: (.version | tostring | ltrimstr("v")) as $v
                | ($v | capture("^(?<a>[0-9]+)(\\.(?<b>[0-9]+))?(\\.(?<c>[0-9]+))?(-(?<pre>[0-9A-Za-z.-]+))?(\\+.*)?$")) as $m
                | if $m == null then [0, 0, 0, 0, 0, []]
                  else [1, (if $m.pre == null then 1 else 0 end), ($m.a | tonumber), (($m.b // "0") | tonumber), (($m.c // "0") | tonumber),
                        (($m.pre // "") | split(".") | map(if test("^[0-9]+$") then [0, tonumber, ""] else [1, 0, .] end))] end;
           def usable: type == "object" and ((.name | type) == "string") and (.name != "") and ((.version | type) | IN("string", "number")) and ((.version | tostring) != "");
           def newest: { name, version, appVersion, description, icon, keywords, sources, urls, created, deprecated: (if .deprecated == true then true else null end),
                       annotations: ((.annotations | if type == "object" then . else {} end) | with_entries(select(.key | startswith("krateo.io/")))) }
                     | with_entries(select(.value != null and .value != {}));
           def slim: { version };
           (.entries | if type == "object" then . else error("no entries") end) as $e
           | ($e | map_values(if type == "array" then [ .[] | select(usable) ] else [] end)) as $u
           | ($u | with_entries(select(.value | length > 0))) as $kept
           | if ($kept | length) == 0 then error("no usable chart") else . end
           | { skipped: (($e | length) - ($kept | length)),
               index: { apiVersion: (.apiVersion | if type == "string" then . else "v1" end),
                        generated: (.generated | if type == "string" then . else "" end),
                        entries: ($kept | map_values(sort_by(vkey) | reverse | [ (.[0] | newest) ] + [ .[1:][] | slim ])) } }' "$WORK/raw.json" > "$WORK/trim.json" 2> "$WORK/err"; then
    FETCH_REASON=NotAnIndex
    FETCH_MSG="The index is not in the form Helm writes."
    return 0
  fi
  jq -c '.index' "$WORK/trim.json" > "$WORK/index.json"
  SKIPPED=$(jq -r '.skipped' "$WORK/trim.json")
  FETCH_MS=$(jq -n --arg t "$secs" '$t | tonumber | select(. > 0) | [(. * 1000 | round), 1] | max' 2> /dev/null || true)
  FETCH_OK=true FETCH_MSG=OK
}

# listed_count FILE: the charts whose newest version carries $LISTED_ANNOTATION = "true".
listed_names() {
  jq -r --arg a "$LISTED_ANNOTATION" --arg v "$LISTED_VALUE" '
    .entries | to_entries[]
    | select((.value[0].annotations // {})[$a] == $v) | .key' "$1"
}

# A patch goes by --patch-file, never as an argument: a real registry's index is hundreds of KB and a Linux argument is capped at 128 KB
# (proved on kind: `kubectl: Argument list too long`).
patch_cm() { # JSON merge patch of the data keys, on the index ConfigMap
  printf '%s' "$1" > "$WORK/patch.json"
  kubectl patch configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$WORK/patch.json" > /dev/null
}

record_registry() { # NAME GENERATION  (uses FETCH_OK / FETCH_MSG and $WORK/index.json)
  name=$1 gen=$2
  if [ "$FETCH_OK" = true ]; then
    total=$(jq '.entries | length' "$WORK/index.json")
    generated=$(jq -r '.generated' "$WORK/index.json")
    bytes=$(wc -c < "$WORK/index.json" | tr -d " ")
    # Every registry shares ONE ConfigMap (1 MiB), so the guard is on the whole: this index plus every OTHER registry's key. Over it, the
    # write is not attempted and the registry says why (reason IndexTooLarge); the last good index, if any, stays where it is.
    others=$(kubectl get configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" -o json 2> /dev/null \
      | jq --arg k "$name.json" '[(.data // {}) | to_entries[] | select(.key != $k) | .value | length] | add // 0' 2> /dev/null || echo 0)
    if [ $((bytes + others)) -gt "$MAX_INDEX_BYTES" ]; then
      FETCH_OK=false FETCH_REASON=IndexTooLarge
      FETCH_MSG="Index too large: this registry's index is $bytes bytes and the other registries already use $others of the $MAX_INDEX_BYTES the shared catalog index can carry."
    fi
  fi
  if [ "$FETCH_OK" = true ]; then
    jq -n --arg t "$(now)" --arg r OK --arg g "$generated" --argjson n "$total" --argjson gen "$gen" --argjson sk "${SKIPPED:-0}" \
      '{status: {ok: true, reason: "", result: $r, lastFetchTime: $t, entriesTotal: $n, entriesSkipped: $sk, indexGenerated: $g, observedGeneration: $gen}}' > "$WORK/status.json"
    jq -n --arg k "$name.json" --rawfile v "$WORK/index.json" '{data: {($k): $v}}' > "$WORK/cm.json"
    kubectl patch configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$WORK/cm.json" > /dev/null
  else
    # A failed fetch keeps the last good index in the ConfigMap, and says why it is stale.
    jq -n --arg t "$(now)" --arg r "$FETCH_MSG" --arg why "${FETCH_REASON:-}" --argjson gen "$gen" \
      '{status: {ok: false, reason: ($why | if test("^[A-Za-z]{1,40}$") then . else "FetchFailed" end), result: $r, lastFetchTime: $t, observedGeneration: $gen}}' > "$WORK/status.json"
  fi
  kubectl patch "marketplaceregistries.$API" "$name" -n "$NAMESPACE" --subresource=status --type merge --patch-file "$WORK/status.json" > /dev/null
}

# publish_status: the five facts the catalog needs about each registry, and nothing else, in ONE key of the index ConfigMap, which every
# signed-in person may read. `result` is one of a fixed set of words (OK, Disabled, a failure reason of this script, Failed, or empty
# for a registry not fetched yet), never text that came from the registry. The registry objects themselves are for administrators.
# The address rides along because every installable version carries it (repoBase); nothing about credentials or who added it does.
STATUS_KEY="_registries.json"
publish_status() {
  kubectl get "marketplaceregistries.$API" -n "$NAMESPACE" -o json > "$WORK/status-list.json" 2> /dev/null || return 0
  jq -c '[.items[] | { name: .metadata.name, enabled: (.spec.enabled != false),
           ok: (.status.ok == true),
           result: (if .spec.enabled == false then "Disabled"
                    elif .status.ok == true then "OK"
                    elif ((.status.reason // "") | test("^[A-Za-z]{1,40}$")) and ((.status.reason // "") != "") then .status.reason
                    elif (.status.lastFetchTime // "") != "" then "Failed"
                    else "" end),
           lastFetch: (.status.lastFetchTime // ""),
           url: ((.spec.url // "") | sub("/+$"; "")) }]' "$WORK/status-list.json" > "$WORK/status-value.json" || return 0
  jq -n --arg k "$STATUS_KEY" --rawfile v "$WORK/status-value.json" '{data: {($k): ($v | rtrimstr("\n"))}}' > "$WORK/status-patch.json"
  kubectl patch configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$WORK/status-patch.json" > /dev/null
}

do_registry() { # JSON of one MarketplaceRegistry
  obj=$1
  name=$(printf '%s' "$obj" | jq -r '.metadata.name')
  gen=$(printf '%s' "$obj" | jq -r '.metadata.generation // 0')
  url=$(printf '%s' "$obj" | jq -r '.spec.url')
  cred=$(printf '%s' "$obj" | jq -r '.spec.credentialsRef.name // ""')
  # `// true` would turn an explicit false into true: jq's alternative operator treats false as absent.
  enabled=$(printf '%s' "$obj" | jq -r 'if .spec.enabled == false then "false" else "true" end')
  if [ "$enabled" != true ]; then
    jq -n --argjson gen "$gen" '{status: {ok: false, result: "Disabled", observedGeneration: $gen}}' > "$WORK/status.json"
    kubectl patch "marketplaceregistries.$API" "$name" -n "$NAMESPACE" --subresource=status --type merge --patch-file "$WORK/status.json" > /dev/null
    patch_cm "$(jq -n --arg k "$name.json" '{data: {($k): null}}')"
    echo "registry $name: disabled"
    return 0
  fi
  fetch "$url" "$cred"
  record_registry "$name" "$gen"
  echo "registry $name: $FETCH_MSG"
}

do_probe() {
  name=$NAME
  obj=$(kubectl get "registryprobes.$API" "$name" -n "$NAMESPACE" -o json)
  gen=$(printf '%s' "$obj" | jq -r '.metadata.generation // 0')
  url=$(printf '%s' "$obj" | jq -r '.spec.url')
  cred=$(printf '%s' "$obj" | jq -r '.spec.credentialsRef.name // ""')
  fetch "$url" "$cred"
  if [ "$FETCH_OK" = true ]; then
    : > "$WORK/others"
    kubectl get configmap "$BUILTIN_CONFIGMAP" -n "$NAMESPACE" -o json 2> /dev/null \
      | jq -r '[.data // {} | to_entries[] | select(.key | endswith("-index.json")) | .value | fromjson | .entries // {} | keys[]] | .[]' >> "$WORK/others" 2> /dev/null || true
    kubectl get configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" -o json 2> /dev/null \
      | jq -r '[.data // {} | to_entries[] | select(.key != "_registries.json") | .value | fromjson | .entries // {} | keys[]] | .[]' >> "$WORK/others" 2> /dev/null || true
    listed_names "$WORK/index.json" > "$WORK/listed"
    jq -n --arg t "$(now)" --argjson gen "$gen" --argjson sk "${SKIPPED:-0}" --arg ms "${FETCH_MS:-}" \
      --rawfile listed "$WORK/listed" --rawfile others "$WORK/others" \
      --slurpfile idx "$WORK/index.json" '
      ($idx[0].entries | keys) as $names
      | ($listed | split("\n") | map(select(. != ""))) as $l
      | ($others | split("\n") | map(select(. != "")) | unique) as $o
      | {status: ({phase: "Succeeded", message: "OK", observedGeneration: $gen, observedAt: $t,
          chartsFound: ($names | length), chartsSkipped: $sk, indexGenerated: ($idx[0].generated // ""),
          listedCount: ($l | length), notListedCount: (($names | length) - ($l | length)),
          clashes: ([$names[] | select(. as $n | $o | index($n))]),
          listed: ($l[:20])}
        # The time of the fetch, only when it was measured: an older or unmeasured test has no value, never 0.
        + (if $ms == "" then {} else {fetchMilliseconds: ($ms | tonumber)} end))}' > "$WORK/status.json"
  else
    jq -n --arg t "$(now)" --arg m "$FETCH_MSG" --arg why "${FETCH_REASON:-HTTPError}" --argjson gen "$gen" \
      '{status: {phase: "Failed", reason: ($why | if test("^[A-Za-z]{1,40}$") then . else "FetchFailed" end), message: $m, observedGeneration: $gen, observedAt: $t}}' > "$WORK/status.json"
  fi
  kubectl patch "registryprobes.$API" "$name" -n "$NAMESPACE" --subresource=status --type merge --patch-file "$WORK/status.json" > /dev/null
  echo "probe $name: $FETCH_MSG"
}

# The NAMES of the Secrets labelled krateo.io/registry-credentials=true in the credentials namespace, for the Add page's picker.
# jsonpath on metadata.name: no Secret data is parsed, kept or written. Without a credentials namespace the list is empty.
publish_credential_names() {
  [ -n "${CREDENTIALS_CONFIGMAP:-}" ] || return 0
  names='[]'
  if [ -n "$CREDENTIALS_NAMESPACE" ]; then
    if kubectl get secrets -n "$CREDENTIALS_NAMESPACE" -l krateo.io/registry-credentials=true -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' > "$WORK/names" 2> "$WORK/err"; then
      names=$(jq -R -s -c 'split("\n") | map(select(. != "")) | sort' "$WORK/names")
    else
      echo "credential names: $(head -c 200 "$WORK/err")" >&2
      return 0
    fi
  fi
  jq -n -c --arg n "$names" '{data: {names: $n}}' > "$WORK/names.patch.json"
  kubectl patch configmap "$CREDENTIALS_CONFIGMAP" -n "$NAMESPACE" --type merge --patch-file "$WORK/names.patch.json" > /dev/null
}

# One registry's failure, whatever its cause, must not end the run for the others: each registry runs in its own subshell with `set -e` on
# (a command in an `if` or `||` would switch it off), and a non-zero exit is recorded ON THAT REGISTRY as a failed fetch. The run itself
# goes on and ends 0: a Job that fails would be retried and would say nothing about which registry is the broken one.
guarded_registry() {
  obj=$1
  gname=$(printf '%s' "$obj" | jq -r '.metadata.name' 2> /dev/null || true)
  ggen=$(printf '%s' "$obj" | jq -r '.metadata.generation // 0' 2> /dev/null || echo 0)
  set +e
  ( set -e; do_registry "$obj" )
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "registry $gname: the fetcher failed ($rc)" >&2
    [ -n "$gname" ] || return 0
    jq -n --arg t "$(now)" --argjson gen "${ggen:-0}" '{status: {ok: false, reason: "FetchFailed", result: "The fetcher could not process this registry.", lastFetchTime: $t, observedGeneration: $gen}}' > "$WORK/status.json" 2> /dev/null || return 0
    kubectl patch "marketplaceregistries.$API" "$gname" -n "$NAMESPACE" --subresource=status --type merge --patch-file "$WORK/status.json" > /dev/null 2>&1 || true
  fi
  return 0
}

guarded_probe() {
  pgen=$(kubectl get "registryprobes.$API" "$NAME" -n "$NAMESPACE" -o json 2> /dev/null | jq -r '.metadata.generation // 0' 2> /dev/null || echo 0)
  set +e
  ( set -e; do_probe )
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "probe $NAME: the fetcher failed ($rc)" >&2
    jq -n --arg t "$(now)" --argjson gen "${pgen:-0}" '{status: {phase: "Failed", reason: "FetchFailed", message: "The fetcher could not process this address.", observedGeneration: $gen, observedAt: $t}}' > "$WORK/status.json" 2> /dev/null || return 0
    kubectl patch "registryprobes.$API" "$NAME" -n "$NAMESPACE" --subresource=status --type merge --patch-file "$WORK/status.json" > /dev/null 2>&1 || true
  fi
  return 0
}

case "${MODE:?MODE is required}" in
  all)
    publish_credential_names
    kubectl get "marketplaceregistries.$API" -n "$NAMESPACE" -o json > "$WORK/list.json"
    # Prune FIRST the keys of a registry that no longer exists or is disabled, so the size guard below counts only live registries.
    keep=$(jq -c '[.items[] | select(.spec.enabled != false) | .metadata.name + ".json"] + ["_registries.json"]' "$WORK/list.json")
    kubectl get configmap "$INDEX_CONFIGMAP" -n "$NAMESPACE" -o json \
      | jq -c --argjson keep "$keep" '{data: ([(.data // {}) | keys[] | select(. as $k | $keep | index($k) | not) | {key: ., value: null}] | from_entries)}' > "$WORK/prune.json"
    if [ "$(jq '.data | length' "$WORK/prune.json")" -gt 0 ]; then patch_cm "$(cat "$WORK/prune.json")"; fi
    n=$(jq '.items | length' "$WORK/list.json")
    i=0
    while [ "$i" -lt "$n" ]; do
      guarded_registry "$(jq -c ".items[$i]" "$WORK/list.json")"
      i=$((i + 1))
    done
    publish_status || true
    ;;
  one)
    guarded_registry "$(kubectl get "marketplaceregistries.$API" "${NAME:?NAME is required}" -n "$NAMESPACE" -o json | jq -c .)"
    publish_status || true
    ;;
  probe)
    : "${NAME:?NAME is required}"
    guarded_probe
    ;;
  *) echo "unknown MODE" >&2; exit 2 ;;
esac
