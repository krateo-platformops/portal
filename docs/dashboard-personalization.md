---
type: Usage
title: portal — dashboard personalization
description: How a person's own layout of /dashboard is stored (one ConfigMap per person, named by a hash of their username), read (a RESTAction dialled as them), applied (the page root orders and folds sections, hiding is presentation only) and written (section menus, the Customize drawer, Reset; Undo; Agentiko), and what a cluster must provide for it.
resource: oci://ghcr.io/krateo-platformops/charts/dashboard-page
tags: [portal, dashboard, personalization, restactions, rbac]
timestamp: 2026-11-30T00:00:00Z
---

# Dashboard personalization

Each person can hide, order and fold the sections of `/dashboard`, pin compositions at the top, and choose
the Namespace the dashboard opens on. The layout belongs to the person and follows them across devices.

## What a cluster provides

The chart makes none of this: whatever provisions a person (the platform's Kyverno policy) creates
`ConfigMap <layout.namespace>/dashboard-<h>` with no `data` at all, and a Role that lets that person
`get`, `update` and `patch` exactly that name, bound to them. `h` is the first 16 hex characters of the
SHA-256 of the person's username (the JWT's), lowercase.

The same ConfigMap also holds the person's language (`data["locale"]`, see [language](./language.md)): the Role names
the object, not a key, so one grant covers both, and Reset removes only `layout.json`.

Where nothing does (no Kyverno, as on the demo cluster; no namespace; no ConfigMap; no grant), the dashboard
says so: the Customize button is disabled with "Personalization isn't enabled on this installation" and no
section has a menu. It shows the default layout, which is today's dashboard.

`layout.namespace` (default `krateo-user-layouts`) names the namespace. The chart needs snowplow >= 1.12.92
(the `sha256` jq builtin from snowplow#1664, the apiRef-on-error opt-in from snowplow#1697 and the access
stage; `krateo.io/requires-snowplow`) and frontend-crd >= 1.8.181 (`krateo.io/requires-frontend-crd`), as
declared in `helm/dashboard-page/Chart.yaml`.

## The layout

`data["layout.json"]`:

```json
{ "version": 1,
  "sections": [{ "id": "stats", "visible": true, "order": 0, "collapsed": false }],
  "pinned": [{ "kind": "App", "namespace": "team-a", "name": "checkout" }],
  "scope": { "namespaces": ["team-a"] } }
```

The chart fixes the section ids (`welcome`, `stats`, `health`, `tenants`, `capacity`, `needs`, `recent`). `tenants` is the Tenants card, drawn only for a
caller who may list every composition kind cluster-wide (`dashboard-tenants`); for anyone else the card is `hidden` and
draws nothing. An id the chart
does not have is ignored, a section the layout does not name takes its default place, a value of the wrong
kind is its default, and a layout that does not parse is the default layout.

## Reading it

`dashboard-layout` (RESTAction) reads the ConfigMap with a step dialled as the caller (no `endpointRef`, no
`userAccessFilter`), so the apiserver's RBAC is the authorization. The username is only the lookup key: it is
injected by snowplow for a widget that declares `identityContext: [username]`, which also folds it into the
cache key. Every widget that reads the layout declares it; the others share one cache cell, as before.

The step is gated by an iterator that yields no element without a username, so a prewarm dials nothing
(`scripts/lint-ra-paths.py` checks the path with no identity and with an injected one).

| The apiserver says | `state` | The dashboard |
|---|---|---|
| 200 with `layout.json` | `ready` | that layout |
| 200 without it | `ready` | the default layout |
| 403 or 404 | `disabled` | default layout, Customize disabled, no menus |
| anything else | `unreadable` | default layout, Customize disabled, said apart |

### When the layout cannot be computed at all

The table above is what the RESTAction says. It can also fail as a whole (it does not compile on a snowplow
without `sha256`, snowplow answers 5xx, a timeout). Every widget that reads it carries
`krateo.io/api-ref-on-error: template` (snowplow#1697, `requires-snowplow >= 1.12.89`), so snowplow runs its
template over `{ available: false, reason: <class>, status: <code or 0> }` instead of failing the widget. The
marker is told from the RESTAction's own answers by `state`: every answer has one, the marker never does.
The dashboard is then the default one, section menus draw nothing, and Customize is disabled with
"Personalization couldn't be loaded". Such a result is never cached, so the next refresh retries.

## Applying it

The page root (`page-dashboard`) places the header, the trial banner and the filter bar, a "Pinned" section when
something is pinned, then the person's sections in their order, each as the open or the `-collapsed` copy of
its widget, then the calm line. **Hiding is presentation only**: a hidden section is not placed, and its own
widget would have computed the same, so a read the caller is gated on is never skipped. The default Namespaces
are the root's `queryDefaults`: put in the address on the first landing of a browser session when it carries
none.

## Writing it

Every write is a merge PATCH of the caller's own ConfigMap through snowplow `/call` (audited, last write wins).

- Section menus (Hide section, Move up, Move down, Collapse by default) save at once with an Undo in the toast.
- The Customize drawer edits everything (sections, pinned compositions, default Namespace); Save closes it.
- Reset to default removes the `layout.json` key rather than writing the defaults into it: the ConfigMap goes
  back to what was provisioned, and a section the chart adds later follows the default.
- A person's own click writes at once (`confirmAgentOnly`). Agentiko drives the same controls, pressing a menu
  item or filling the form; its press of a menu item asks the person first, and it never presses Save.

Tested by `scripts/test-dashboard-layout.py` (`--crds DIR`).
