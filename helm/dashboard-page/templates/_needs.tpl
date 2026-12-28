{{/*
  dashboard.needsDefs: "Open issues" as data, jq defs the dashboard-inbox RESTAction ends with.

  THE SAME LIST AS EVERY OTHER OVERVIEW PAGE. /compositions, /incidents, /alerts and the others draw
  their items as a card that carries state chips and "Summary | Full list", with the cards in Summary
  and the table in Full list, and a donut on the right. "Open issues" is drawn the same way, from this
  one block, so the chips, the cards, the table and the donut can never count differently.

  AN ITEM IS ONE SOURCE'S AGGREGATE, as the cards have always been (decided 2026-12-02): "56 open
  incidents", "1 alert firing". Each opens its page, and that page carries the per-object table.
  The words are the ones the "Needs you" panel used to build (collapse.dashboard-needs-you.yaml
  before 2026-12-02), moved here unchanged.

  THE STATE of an item is its tone, named:
    fault      (tone bad, red)     something is wrong: open incidents, firing alerts, agents the
                                   gateway cannot reach, tool servers not Accepted, compositions not
                                   Ready
    warning    (tone warn, orange) a read that failed or a gateway that could not be checked (never
                                   allowed to look like nothing waiting), a remote cluster degraded
                                   or not seeded yet
    todo       (no tone, blue)     work waiting for someone: proposals to decide, drifted compositions
  ?state= picks one (anything else, or nothing, is All, the default: everything here needs someone,
  so there is no narrower default as /compositions has). ?view=table is the Full list. Each route
  keeps every other param of the page.

  `count` is how many things an item stands for (56 for "56 open incidents", 1 for a failed read);
  the chips count ITEMS (what the list shows), the donut counts THINGS by source.

  needsBlock($params; $sel; $table) reads the RESTAction's answer as its input (`sources` with
  `inView`, and the per-source objects) and returns:
    { cards, rows, state, table, chips, viewChips, bySource, count, status }
  `rows` are the cards in the picked state; `status` is the section header's colour ("error" when
  any item is a fault, "warning" when any is a warning, "" otherwise).
*/}}
{{- define "dashboard.needsDefs" -}}
def nd_n($k; $one; $many): ($k | tostring) + " " + (if $k == 1 then $one else $many end);
def nd_names($l): ($l | .[0:3] | join(", ")) + (if ($l | length) > 3 then " and " + ((($l | length) - 3) | tostring) + " more" else "" end);
# A TEXT WITH ITS CATALOG KEY: { l: the English literal, k: the key, p: its arguments }. nd_f writes it as the three sibling fields the frontend
# reads (`<field>`, `<field>Key`, `<field>Params`); a plain string stays a literal (a platform's own words, a Clusters row's text).
def nd_k($l; $k; $p): { l: $l, k: $k, p: $p };
def nd_f($n; $v): if ($v | type) == "object" and ($v | has("k")) then { ($n): $v.l, ($n + "Key"): $v.k, ($n + "Params"): $v.p } else { ($n): $v } end;
# A Clusters row's field with the key its builder named beside it (`<field>Key`, `<field>Params`); a field with no key stays the plain string it is.
def nd_w($w; $f): if $w[$f + "Key"] != null then nd_k($w[$f]; $w[$f + "Key"]; ($w[$f + "Params"] // {})) else $w[$f] end;
def nd_yn($b): if $b then "yes" else "no" end;
def nd_namesk($l): nd_k(nd_names($l); "app.dashboard.needs.names"; { names: ($l | .[0:3] | join(", ")), more: (if ($l | length) > 3 then ($l | length) - 3 else 0 end) });
def nd_cta($s; $cta; $count):
  if $cta != "Open" and $cta != "Triage" and $cta != "Review" then nd_f("cardCta"; $cta)
  elif $s.failed then { cardCta: "Open", cardCtaKey: "app.dashboard.needs.cta-open" }
  elif $s.key == "incidents" then { cardCta: ("Open " + nd_n($count; "incident"; "incidents")), cardCtaKey: "app.dashboard.needs.cta-incidents", cardCtaParams: { count: $count } }
  elif $s.key == "alerts" then { cardCta: ("Open " + nd_n($count; "alert"; "alerts")), cardCtaKey: "app.dashboard.needs.cta-alerts", cardCtaParams: { count: $count } }
  elif $s.key == "reviews" then { cardCta: ("Review " + nd_n($count; "proposal"; "proposals")), cardCtaKey: "app.dashboard.needs.cta-reviews", cardCtaParams: { count: $count } }
  elif $s.key == "compositions" then { cardCta: (if $count == 1 then "Open composition" else "Open " + nd_n($count; "composition"; "compositions") end), cardCtaKey: "app.dashboard.needs.cta-compositions", cardCtaParams: { count: $count } }
  elif $s.key == "agents" then { cardCta: "Open agents", cardCtaKey: "app.dashboard.needs.cta-agents" }
  else { cardCta: $cta } end;
# The card's fields: title, tag, detail (the line under the title) and body are texts (a plain string or nd_k); `text` is the source's name, a
# message of its own (the field names are the ones the frontend translates: `meta` and `page` are not, so the detail is `detail`).
def nd_card($t; $tag; $tone; $meta; $body; $s; $cta; $count):
  nd_f("title"; $t) + nd_f("tag"; $tag) + { tone: $tone } + nd_f("detail"; $meta) + nd_f("body"; $body)
  + { source: $s.key, page: $s.label, text: $s.label, textKey: "app.dashboard.needs.section", textParams: { source: $s.key }, href: $s.href, count: $count } + nd_cta($s; $cta; $count);
def nd_cards($r; $s):
  if $s.failed then nd_card(nd_k($s.label + " could not be read"; "app.dashboard.needs.unread-title"; { source: $s.key }); nd_k("Not read"; "app.dashboard.needs.tag-not-read"; {}); "warn"; ""; $s.err; $s; "Open"; 1)
  elif $s.key == "incidents" then
    ($r.incidents) as $i
    | (if $i.open == 0 then empty
       else nd_card(nd_k(nd_n($i.open; "open incident"; "open incidents"); "app.dashboard.needs.incidents-title"; { count: $i.open });
                    nd_k("Open"; "app.dashboard.needs.tag-open"; {}); "bad";
                    nd_k(("from " + nd_n($i.alerts; "alert"; "alerts") + (if $i.oldestOpenedAt != "" then " · oldest opened {moment:" + $i.oldestOpenedAt + "}" else "" end));
                         "app.dashboard.needs.incidents-detail";
                         { alerts: $i.alerts, hasOldest: nd_yn($i.oldestOpenedAt != ""), oldest: (if $i.oldestOpenedAt != "" then "{moment:" + $i.oldestOpenedAt + "}" else "" end) });
                    (if $i.open == 1 then nd_k("It comes from " + $i.topAlert + "."; "app.dashboard.needs.incidents-body-one"; { alert: $i.topAlert })
                     elif $i.alerts == 1 then nd_k("All of them come from " + $i.topAlert + "."; "app.dashboard.needs.incidents-body-all"; { alert: $i.topAlert })
                     elif $i.topAlertCount > 1 then nd_k(($i.topAlertCount | tostring) + " of them come from one alert, " + $i.topAlert + "."; "app.dashboard.needs.incidents-body-most"; { count: $i.topAlertCount, alert: $i.topAlert })
                     else nd_k("Each comes from a different alert."; "app.dashboard.needs.incidents-body-each"; {}) end);
                    $s; "Triage"; $i.open) end)
  elif $s.key == "alerts" then
    ($r.alerts) as $a
    | (if $a.firing == 0 then empty
       else nd_card(nd_k(nd_n($a.firing; "alert firing"; "alerts firing"); "app.dashboard.needs.alerts-title"; { count: $a.firing });
                    nd_k("Firing"; "app.dashboard.needs.tag-firing"; {}); "bad"; nd_namesk($a.firingNames);
                    # What the stat card cannot say: for one alert what it watches (the chip names it); for several, the first and how many more.
                    nd_k((if $a.firing > 1 then $a.firingNames[0] + " and " + (($a.firing - 1) | tostring) + " more" else ($a.firingWhat // "") end);
                         "app.dashboard.needs.alerts-firing-body";
                         { name: $a.firingNames[0], hasMore: nd_yn($a.firing > 1), more: ($a.firing - 1), what: ($a.firingWhat // "") });
                    $s; "Open"; $a.firing) end)
  elif $s.key == "agents" then
    ($r.agents) as $g
    | ((if ($g.gaps | length) > 0 then
          # The gap is said by the catalog: the code (agw_gap_code) is what the message chooses its words by, never English as an argument.
          ((if ($g.gaps | length) == 1 then $g.gaps[0].gap else ([ $g.gaps[0:3][] | .name + " " + .gap ] | join("; ")) end)) as $gapText
          | ($g.gaps[0:3] | map(.gapCode // "")) as $c
          | nd_card(nd_k(nd_n($g.gaps | length; "agent not reachable through the gateway"; "agents not reachable through the gateway"); "app.dashboard.needs.agents-gaps-title"; { count: ($g.gaps | length) }); ""; "bad";
                  nd_namesk([ $g.gaps[] | .name ]);
                  nd_k(("Gateway: " + $gapText + ".")
                       + (if ($g.notAccepted | length) > 0 then " Also " + nd_n($g.notAccepted | length; "tool server"; "tool servers") + " not accepted." else "" end);
                       (if ($g.gaps | length) == 1 then "app.dashboard.needs.agents-gaps-body-one" else "app.dashboard.needs.agents-gaps-body-many" end);
                       (if ($g.gaps | length) == 1
                        then { gap: $c[0], hasNa: nd_yn(($g.notAccepted | length) > 0), na: ($g.notAccepted | length) }
                        else { name1: $g.gaps[0].name, gap1: $c[0], name2: $g.gaps[1].name, gap2: $c[1], hasThird: nd_yn(($g.gaps | length) > 2), name3: ($g.gaps[2].name // ""), gap3: ($c[2] // ""), hasNa: nd_yn(($g.notAccepted | length) > 0), na: ($g.notAccepted | length) } end));
                  $s; "Open"; (($g.gaps | length) + ($g.notAccepted | length)))
        elif ($g.notAccepted | length) > 0 then
          ([ $g.notAccepted[] | .reason | select(. != "") ] | unique | join(", ")) as $reasons
          | nd_card(nd_k(nd_n($g.notAccepted | length; "tool server not Accepted"; "tool servers not Accepted"); "app.dashboard.needs.agents-servers-title"; { count: ($g.notAccepted | length) }); ""; "bad";
                  nd_namesk([ $g.notAccepted[] | .name ]);
                  nd_k(("Accepted is not True: " + ($reasons | if . == "" then "no reason given" else . end) + "."); "app.dashboard.needs.agents-servers-body"; { hasReasons: nd_yn($reasons != ""), reasons: $reasons });
                  $s; "Open"; ($g.notAccepted | length))
        else empty end),
       (if ($g.gatewayKnown | not) and $g.gatewayInstalled and $g.total > 0 then
          nd_card(nd_k("Gateway registration not checked"; "app.dashboard.needs.agents-unchecked-title"; {}); ""; "warn"; "";
                  nd_k(("Whether the gateway can reach your agents could not be checked: " + $g.gatewayUnknownWhy + "."); "app.dashboard.needs.agents-unchecked-reason";
                       { routes: $g.gatewayUnknown.routes, routeErr: $g.gatewayUnknown.routeErr, both: nd_yn($g.gatewayUnknown.routes != "" and $g.gatewayUnknown.policies != ""), policies: $g.gatewayUnknown.policies, policyErr: $g.gatewayUnknown.policyErr }); $s; "Open"; 1)
        else empty end),
       (if $g.serversError != "" then nd_card(nd_k("Tool servers could not be read"; "app.dashboard.needs.agents-unread-title"; {}); nd_k("Not read"; "app.dashboard.needs.tag-not-read"; {}); "warn"; ""; $g.serversError; $s; "Open"; 1) else empty end))
  elif $s.key == "clusters" then
    ($r.clusters) as $k
    | ((if ($k.rows | length) == 0 then empty
        else ($k.rows[0:5][] as $w | nd_card(nd_w($w; "title"); nd_w($w; "tag"); $w.tone; $w.meta; $w.body; $s; nd_w($w; "cta"); 1) | .href = $w.href | . + (if ($w.editName // "") != "" then { label: "Edit credentials", labelKey: "app.dashboard.needs.edit-credentials", canEdit: "true", editNs: $w.editNs, editName: $w.editName } else {} end)) end),
       (if ($k.rows | length) > 5 then
          nd_card(nd_k(nd_n(($k.rows | length) - 5; "more remote-deploy problem"; "more remote-deploy problems"); "app.dashboard.needs.clusters-more-title"; { count: (($k.rows | length) - 5) }); ""; ""; ""; ""; $s; "Open"; (($k.rows | length) - 5))
        else empty end))
  elif $s.key == "reviews" then
    ($r.reviews) as $p
    | (if $p.waiting == 0 then empty
       else nd_card(nd_k(nd_n($p.waiting; "proposal waiting for a decision"; "proposals waiting for a decision"); "app.dashboard.needs.reviews-title"; { count: $p.waiting }); ""; "";
                    nd_k(("{count:today:" + $p.createdAt + "} new today" + (if $p.prOpen > 0 then " · " + ($p.prOpen | tostring) + " with a change request" else "" end));
                         "app.dashboard.needs.reviews-detail"; { today: ("{count:today:" + $p.createdAt + "}"), hasPr: nd_yn($p.prOpen > 0), pr: $p.prOpen });
                    (if $p.decided == 0 then nd_k("Nothing has been merged or rejected yet."; "app.dashboard.needs.reviews-body-none"; {})
                     else nd_k(nd_n($p.decided; "proposal"; "proposals") + " decided so far."; "app.dashboard.needs.reviews-body"; { decided: $p.decided }) end);
                    $s; "Review"; $p.waiting) end)
  else
    ($r.compositions) as $c
    | ($c.notReady + $c.drift) as $k
    | (if $k == 0 then empty
       else nd_card((if $c.notReady == $k then nd_k(nd_n($k; "composition not Ready"; "compositions not Ready"); "app.dashboard.needs.compositions-notready-title"; { count: $k })
                     elif $c.drift == $k then nd_k(nd_n($k; "composition drifted"; "compositions drifted"); "app.dashboard.needs.compositions-drifted-title"; { count: $k })
                     else nd_k(nd_n($k; "composition needs attention"; "compositions need attention"); "app.dashboard.needs.compositions-attention-title"; { count: $k }) end);
                    ""; (if $c.notReady > 0 then "bad" else "" end);
                    nd_namesk([ $c.problems[] | .name ]);
                    (if ($c.problems | length) == 1 and $c.problems[0].reason != "" then nd_k("Ready reason " + $c.problems[0].reason + "."; "app.dashboard.needs.compositions-reason"; { reason: $c.problems[0].reason })
                     else nd_k(([ (if $c.notReady > 0 then ($c.notReady | tostring) + " not Ready" else empty end),
                                  (if $c.drift > 0 then ($c.drift | tostring) + " drifted" else empty end) ] | join(" · "));
                               "app.dashboard.needs.compositions-counts";
                               { hasNotReady: nd_yn($c.notReady > 0), notReady: $c.notReady, hasBoth: nd_yn($c.notReady > 0 and $c.drift > 0), hasDrift: nd_yn($c.drift > 0), drift: $c.drift }) end);
                    $s; "Open"; $k)
         {{/* "Ask Agentiko why" (canvas, a Not ready composition's card): only when something is Not ready, seeded with the names behind the card. The
              label is the row's own (`label` + `labelKey`), shown by the second row action; canAsk is its visibleWhenKey (a string). */}}
         | . + (if $c.notReady > 0 then { label: "Ask Agentiko why", labelKey: "app.dashboard.returning.ask-why", canAsk: "true",
                                          askHref: ("/dashboard?ask=" + (("Why are these compositions not Ready, and what should I do: " + ([ $c.problems[0:5][] | .name ] | join(", ")) + "?") | @uri)) } else {} end) end)
  end;
def nd_states:
  [ { key: "fault", label: "Faults", labelKey: "app.dashboard.needs.chip-fault", tag: "Fault", tone: "bad" },
    { key: "warning", label: "Warnings", labelKey: "app.dashboard.needs.chip-warning", tag: "Warning", tone: "warn" },
    { key: "todo", label: "To do", labelKey: "app.dashboard.needs.chip-todo", tag: "To do", tone: "" } ];
# The closing line ("The rest is fine: ..."), over the same answer: { text, textKey, textParams }. The paragraph reads all three (a data key, listed in the fixture's
# dataKeys): the English `text` is the fallback beside the key, and each present clause is a flag and its numbers in the ONE catalog message (app.dashboard.quiet.line),
# so the clauses, their separators and their plurals are the catalog's, per language.
def needsQuiet:
  . as $r
  | ([ (.sources // [])[] | select(.inView) ]) as $view
  | ([ $view[] | { key: .key, value: . } ] | from_entries) as $v
  | def ok($k): ($v[$k] != null) and ($v[$k].failed | not);
    # THE PLATFORM'S NAMESPACES COULD NOT BE READ (platformUnread: the page says so under its header): a clause about the compositions would speak for entries
    # nobody read ("no compositions yet", "3 compositions Ready"), so none of them is written; the other sources are unaffected.
    def okc: ok("compositions") and (($r.platformUnread // false) | not);
    # Health of compositions (the card beside) already says how many are Ready, drifting or paused: said once.
    (($r.health != null) and ok("compositions")) as $healthShown
    |
    ([ (if okc and ($healthShown | not) and $r.compositions.ready > 0 then { id: "Ready", lit: nd_n($r.compositions.ready; "composition Ready"; "compositions Ready"), p: { ready: $r.compositions.ready } } else empty end),
       (if okc and ($healthShown | not) and $r.compositions.drift > 0 then { id: "Drift", lit: (($r.compositions.drift | tostring) + " drifting"), p: { drift: $r.compositions.drift } } else empty end),
       (if okc and ($healthShown | not) and $r.compositions.paused > 0 then { id: "Paused", lit: nd_n($r.compositions.paused; "composition paused"; "compositions paused"), p: { paused: $r.compositions.paused } } else empty end),
       (if ok("alerts") and $r.alerts.ok > 0 then { id: "AlertsOk", lit: nd_n($r.alerts.ok; "alert OK"; "alerts OK"), p: { alertsOk: $r.alerts.ok } } else empty end),
       (if okc and (($r.compositions.blueprintsReady // 0) > 0) then { id: "Blueprints", lit: nd_n($r.compositions.blueprintsReady; "blueprint Ready"; "blueprints Ready"), p: { blueprints: $r.compositions.blueprintsReady } } else empty end),
       (if ok("agents") and $r.agents.gatewayKnown and $r.agents.total > 0 then { id: "Agents", lit: (($r.agents.registered | tostring) + " of " + nd_n($r.agents.total; "agent"; "agents") + " registered at the gateway"), p: { registered: $r.agents.registered, agentsTotal: $r.agents.total } } else empty end),
       (if ok("incidents") and $r.incidents.open == 0 then { id: "NoIncident", lit: "no open incident", p: {} } else empty end),
       (if ok("reviews") and $r.reviews.waiting == 0 then { id: "NoProposal", lit: "no proposal waiting for a decision", p: {} } else empty end),
       (if okc and $r.compositions.total == 0 then { id: "NoComps", lit: "no compositions yet", p: {} } else empty end) ]) as $fine
  | ([ $fine[] | .id ]) as $present
  | (([ "Ready", "Drift", "Paused", "AlertsOk", "Blueprints", "Agents", "NoIncident", "NoProposal", "NoComps" ]
      | map(. as $id | ($present | index($id)) as $ix | { ("has" + $id): nd_yn($ix != null), ("sep" + $id): (if $ix == null or $ix == 0 then "" else " · " end) }) | add)
     + ([ $fine[] | .p ] | add // {})) as $args
  | ([ $fine[] | .lit ] | join(" · ")) as $clauses
  | if ($r.sources // []) == [] then { text: "None of the pages this inbox reads (Incidents, Alerts, Agents, Platform review, Compositions) is open to you.", textKey: "app.dashboard.quiet.no-pages", textParams: {} }
    elif ($view | length) == 0 then { text: "No source in this filter is in your inbox.", textKey: "app.dashboard.quiet.no-filter", textParams: {} }
    elif ($fine | length) == 0 then { text: "", textKey: "", textParams: {} }
    elif any($view[]; .failed or .items > 0) then { text: ("The rest is fine: " + $clauses + "."), textKey: "app.dashboard.quiet.line", textParams: ($args + { lead: "rest" }) }
    else { text: ("All quiet: " + $clauses + "."), textKey: "app.dashboard.quiet.line", textParams: ($args + { lead: "quiet" }) } end;
def needsBlock($params; $sel; $table):
  . as $r
  | ([ (.sources // [])[] | select(.inView) ]) as $view
  | ([ $view[] | nd_cards($r; .) ] | sort_by({bad: 0, warn: 1}[.tone] // 2)
     | map(. as $c | (nd_states | map(select(.tone == $c.tone)) | .[0]) as $st
           | . + { state: $st.key, stateLabel: $st.tag })) as $cards
  | (if any(nd_states[]; .key == $sel) then $sel else "all" end) as $state
  | def go($st; $tbl): fx_href("/dashboard"; fx_set(fx_set($params; "state"; (if $st == "all" then "" else $st end)); "view"; (if $tbl then "table" else "" end)));
    ([ $cards[] | select($state == "all" or .state == $state) ]) as $rows
  | { cards: $cards,
      rows: $rows,
      state: $state,
      table: $table,
      {{/* The Summary draws at most 6 cards (the canvas's "Showing 6 of 7 · Full list"); the Full list is this state's table with every one. */}}
      fullRoute: go($state; true),
      count: ($cards | length),
      status: (if any($cards[]; .tone == "bad") then "error" elif any($cards[]; .tone == "warn") then "warning" else "" end),
      chips: ([ { key: "all", label: "All", labelKey: "app.dashboard.needs.chip-all", count: ($cards | length) } ]
              + [ nd_states[] | . as $s | ([ $cards[] | select(.state == $s.key) ] | length) as $k
                  | select($k > 0 or $state == $s.key) | { key: $s.key, label: $s.label, labelKey: $s.labelKey, count: $k } ]
              | map(. + { active: (.key == $state), route: go(.key; $table) })),
      bySource: ([ $cards | group_by(.source)[] | { source: .[0].page, count: (map(.count) | add) } ] | sort_by(-.count, .source)) };
{{- end -}}
