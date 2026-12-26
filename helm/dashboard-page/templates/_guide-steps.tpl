{{/* COPIED FROM helm/portal/templates/_guide-steps.tpl so this chart can include portal.guideStepsDefs (a define lives in the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}
{{/*
  portal.guideStepsDefs: the default four-step guide of a person's first composition (P3), as jq, computed once.

  guideSteps($rolls): $rolls is the rollout (portal.compositionRollout) of each composition the caller can see, NEWEST FIRST, each
  as { name, ns, ro }, ro being that composition's rollout projection. It reads nothing else and invents nothing: a step is Done only
  when what it says has happened. Output:
    phase    first (no composition yet) | creating | failed | ready
    title, intro   the card's heading and its one paragraph, each with its catalog key (and introParams); Ready names the composition and, when the platform recorded when it first became Ready (roll.took, seconds from its creation), says how long it took, never a made-up time
    done     how many of the four steps are done; total is 4
    items    the four steps as the Steps widget draws them (step 1 while it is the current step, and step 4 once a composition is Ready, also carry a `link` {label, labelKey, navigateTo}): who (with whoKey), title, description, status; the widget writes "Step N", "Now", the tick and "Failed" itself
             (finish | process | error | wait), each text with its catalog key and the English literal beside it
  The phase is the NEWEST composition's, except that any composition that is Ready makes it `ready`: once one thing works, the guide
  says "You're set up". Step 1 (choose a blueprint) and step 2 (fill in its values) are done as soon as there is a composition,
  since a composition cannot exist without them. Step 3 (Krateo creates it) follows the newest composition: in progress until it is
  Ready, an error when its rollout failed. Step 4 (open it) is the person's own act and can never be checked, so it is the one
  in progress while a composition is Ready, and done only with a published address that opens (never a guess).
  "Usually 1-3 minutes" is a hint on step 3, never a measured time.

  A guide the platform team configures (the platform's `cmp-onboarding-guide`) replaces these four; that choice is the RESTAction's.
  Defs only, no single quote and no hash, so it can open a jq program in a folded block or a single-quoted YAML string.
*/}}
{{- define "portal.guideStepsDefs" -}}
def guideStep($n; $who; $now; $title; $titleKey; $desc; $descKey; $status; $params): { who: (if $who == "you" then "You" else "The platform" end),
    whoKey: ({"you": "app.shared.steps.who-you", "platform": "app.shared.steps.who-platform"}[$who]),
    title: $title, titleKey: $titleKey, description: $desc, descriptionKey: $descKey, descriptionParams: $params, status: $status };
def guideSteps($rolls): ($rolls | length) as $owned | ($rolls[0].ro // null) as $newest
  | (any($rolls[]?; .ro.phase == "ready")) as $anyReady
  | (if $owned == 0 then "first" elif $anyReady then "ready" elif ($newest.phase == "failed") then "failed" else "creating" end) as $phase
  | (if $phase == "ready" then "finish" elif $phase == "failed" then "error" elif $owned > 0 then "process" else "wait" end) as $s3
  | (if $phase == "ready" then (if (any($rolls[]?; .ro.address.open == true)) then "finish" else "process" end) else "wait" end) as $s4
  | (if $owned == 0 then "process" else "finish" end) as $s1
  | (if $owned == 0 then "wait" else "finish" end) as $s2
  | (([ $rolls[] | select(.ro.phase == "ready") ] | first // null) | if . == null or ((.ns // "") == "") or ((.name // "") == "") then "" else "/compositions/" + .ns + "/" + .name + (if ((.av // "") != "" and (.kind // "") != "") then "?apiVersion=" + (.av | @uri) + "&kind=" + (.kind | @uri) else "" end) end) as $readyAt
  | ($rolls[0] // {}) as $nw
  | (($nw.name // "") | tostring) as $nm
  | ((($nw.failure // {}).fields // []) | length > 0) as $onValue
  | (if $owned > 0 and ($nw.kind // "") != "" and ($nw.version // "") != "" then { d: (($nw.kind | tostring) + " " + ($nw.version | tostring)), k: "app.dashboard.guide-default.step1-done", p: { kind: ($nw.kind | tostring), version: ($nw.version | tostring) } }
     else { d: "Pick a blueprint shared with you.", k: "app.dashboard.guide-default.step1-desc", p: {} } end) as $d1
  | (if $owned > 0 and ($nw.ts // "") != "" then { d: ("Sent {ago:" + ($nw.ts | tostring) + "}"), k: "app.dashboard.guide-default.step2-done", p: { ago: ("{ago:" + ($nw.ts | tostring) + "}") } }
     else { d: "A short form. Every field says what it does.", k: "app.dashboard.guide-default.step2-desc", p: {} } end) as $d2
  | (if $phase == "failed" and $onValue then { d: "Stopped on a value", k: "app.dashboard.guide-default.step3-failed-value", p: {} }
     elif $phase == "failed" then { d: "Creation stopped", k: "app.dashboard.guide-default.step3-failed", p: {} }
     elif $phase == "ready" then { d: "", k: "", p: {} }
     else { d: "Usually 1–3 minutes. You can watch it here.", k: "app.dashboard.guide-default.step3-desc", p: {} } end) as $d3
  | (if $phase == "failed" then { d: "After the fix", k: "app.dashboard.guide-default.step4-failed", p: {} }
     elif $phase == "creating" then { d: "When it is ready", k: "app.dashboard.guide-default.step4-creating", p: {} }
     elif $phase == "ready" then { d: "", k: "", p: {} }
     else { d: "Its address and details appear when it is ready.", k: "app.dashboard.guide-default.step4-desc", p: {} } end) as $d4
  | [ guideStep(1; "you"; ($s1 == "process"); "Choose a blueprint"; "app.dashboard.guide-default.step1-title"; $d1.d; $d1.k; $s1; $d1.p),
      guideStep(2; "you"; ($s2 == "process"); "Fill in its values"; "app.dashboard.guide-default.step2-title"; $d2.d; $d2.k; $s2; $d2.p),
      guideStep(3; "platform"; ($s3 == "process"); "Krateo creates it"; "app.dashboard.guide-default.step3-title"; $d3.d; $d3.k; $s3; $d3.p),
      guideStep(4; "you"; ($s4 == "process"); "Open it"; "app.dashboard.guide-default.step4-title"; $d4.d; $d4.k; $s4; $d4.p) ]
      | to_entries
      | map(if .key == 0 and $s1 == "process" then .value + { link: { label: "Browse blueprints", labelKey: "app.dashboard.guide-default.step1-link", navigateTo: "/blueprints" } }
            elif .key == 3 and $readyAt != "" then .value + { link: { label: "Open composition", labelKey: "app.dashboard.first-composition.open", navigateTo: $readyAt } }
            else .value end) as $items
  | { phase: $phase, total: 4, done: ([ $items[] | select(.status == "finish") ] | length), items: $items }
    + (if $phase == "first" then { title: "Create your first composition", titleKey: "app.dashboard.guide-default.title-first",
          intro: "A composition is one running service, such as a database or a web app, made from a blueprint your platform team shares with you. It takes four steps and about five minutes.", introKey: "app.dashboard.guide-default.intro-first" }
       elif $phase == "creating" then (if $nm != "" then { title: ("Krateo is creating " + $nm), titleKey: "app.dashboard.guide-default.title-creating-named", titleParams: { name: $nm } }
                                       else { title: "Krateo is creating your composition", titleKey: "app.dashboard.guide-default.title-creating" } end) + { intro: "", introKey: "" }
       elif $phase == "failed" then (if $nm != "" then { title: ("Krateo could not create " + $nm), titleKey: "app.dashboard.guide-default.title-failed-named", titleParams: { name: $nm } }
                                     else { title: "Your composition needs attention", titleKey: "app.dashboard.guide-default.title-failed" } end) + { intro: "Creation keeps failing. The reason is below.", introKey: "app.dashboard.guide-default.intro-failed" }
       else (($rolls | map(select(.ro.phase == "ready")) | first // {}) as $rdy
             | (($rdy.name // "") | tostring) as $rn
             | (if (($rdy.took // 0) | type) == "number" and ($rdy.took // 0) >= 1 then ($rdy.took | floor) else null end) as $took
             | (if $rn != "" then { title: ($rn + " is ready"), titleKey: "app.dashboard.guide-default.title-ready-named", titleParams: { name: $rn } }
                else { title: "You’re set up", titleKey: "app.dashboard.guide-default.title-ready" } end)
               + (if $took != null then { intro: "It took the time the platform measured.", introKey: "app.dashboard.guide-default.intro-ready-took", introParams: { minutes: ($took / 60 | floor), seconds: ($took % 60), both: (if ($took / 60 | floor) > 0 and ($took % 60) > 0 then "yes" else "no" end) } }
                  else { intro: "Your first composition is ready. Hide this guide whenever you like.", introKey: "app.dashboard.guide-default.intro-ready" } end)) end);
{{- end -}}
