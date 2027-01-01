#!/usr/bin/env python3
"""Generates the portal's reason definitions from core-provider's reason JSON.

core-provider publishes the complete, closed list of condition reasons it writes, as JSON generated
from its code (core-provider#667, #679): docs/ready-reasons.json for a composition and
docs/cd-ready-reasons.json for a CompositionDefinition. One entry per (condition, status, reason),
each with `verdict` (how a parent's rollup reads it: healthy, converging, failed or unevaluated; null
on a condition the rollup does not read) and the step a person takes (`action`, `control`,
`annotation`, `actors`). The top level of an entry is authoritative for on-screen text; `cases`
carry per-writer detail only.

This script writes, from the JSON at CORE_PROVIDER_REF:
  helm/portal/templates/_ready-reasons.tpl      the `def readyFalseFailed: [...];` list (the
                                                Ready entries with status False and verdict failed)
                                                and the `def readyUnevaluated: [...];` list (the Ready
                                                reasons whose verdict is unevaluated), and the
                                                `def readyFalseConverging: {...};` map in
                                                portal.readyReasonDefs: the Ready entries with
                                                status False and verdict converging, each mapped to
                                                its pill label (PILL_LABELS, the portal's own words),
                                                and the `def compDisplay: {...};` map: core-provider's
                                                `display` of every composition condition that is not
                                                Ready, by "Condition/Status/Reason";
  helm/portal/templates/_cd-ready-reasons.tpl   the `def cdReadyVerdict: {...};` map in
                                                portal.cdReadyDefs: every Ready reason to its verdict;
  helm/portal/templates/_reason-actions.tpl     the whole of portal.reasonActionsDefs: each
                                                (condition, status, reason) to {action, control,
                                                annotation, actors}, for both tables; and the
                                                blueprint page's error Alert for a failed Ready
                                                reason (cdReadyFailedAlert), titled from
                                                CD_FAILED_TITLES, the portal's own words.
Only those maps are generated; the rest of each .tpl (its comment and the jq that reads the map) is
hand-written and kept as it is. Every COPIED FROM copy of a source (scripts/test-copied-helpers.py)
is rewritten as its own header followed by the new source, so the copies cannot drift. The copies
a page needs are also named in COPIES, so the script writes one that does not exist yet and --check
fails when one is deleted.

THE PIN is CORE_PROVIDER_REF below, the one place it is set: the workflow fetches the JSON with
`--fetch`, which reads it from here. Moving it is the decision to take core-provider's newer reasons:
change it, run this script, and review what the regenerated maps change on screen.

Usage:
  gen-reason-defs.py [--json-dir DIR]          write the .tpl files (default: fetch at the pin)
  gen-reason-defs.py --check [--json-dir DIR]  write nothing; exit 1 when any .tpl differs from what
                                               this would write (runs its own controls first)
  gen-reason-defs.py --fetch DIR [--ref REF]   download the two JSON files at the pin (or REF) to DIR

It refuses a schemaVersion it does not know, and a table it cannot read, rather than writing from it.
"""
import argparse
import difflib
import glob
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import _fetch

# core-provider 2.13.150 (#733): MigratedValuesValid/AllValid/ValidationIncomplete now mean an in-process
# validation against the served schema and CEL with update semantics (was a dry-run create); no rows
# or names changed. Earlier, 2.13.148: adds the Ready reasons CreateOutcomeUnresolved and DeletionWaitsOnCreateOutcome
# (a CreateOutcomeUnknown that outlasted the runtime's bound; a deletion held on an unanswered create)
# and the escalation line in CreateOutcomeUnknown's action. Earlier: 2.13.142 carried
# status.apiRefRBAC.unresolvedStages and unresolvedStagesDropped with the widened ApiRefRBACComplete
# False/StageUnresolvable row (2.13.140); the ApiRefRBACComplete rows first shipped in 2.13.139
# (2.13.138 published no charts, though the JSON reads sinceVersion 2.13.138 for those rows).
# Moved from 2.13.157 to 4d5adf07273328bcb259810e55ad4d06bc316c75 (core-provider main, #785): the next tag is not cut yet,
# and this is the commit that adds Ready=False/TeardownAwaitingDecision (a remote definition's deletion held
# because its target cannot be reached; #790's "registry or plain-https chart repo 5xx or 429" in the
# Unavailable meaning is earlier in the same history). Re-pin to the tag that contains it once it exists.
# Then moved to d15c6c0397bb7f708c42a2edc81e3a83b87fc0a9 (core-provider main, #796): NumberOrStringPolicyChecked/TypeCheckFailed
# has new meaning and action text, and TeardownAwaitingDecision is sinceVersion 2.13.158. Not in a release yet: re-pin to the tag
# after 2.13.158.
# Then moved to 7b2d719eb73e59dbc56ba0fb6858e834db0c5e91 (core-provider main, #815): adds RBACComplete GrantPending,
# GrantRefused and GrantorUnavailable. Nothing emits them yet. Re-pin to the tag that contains it once it exists.
# Then moved to 978c0288712d2e8e66568e54e220878be037e280 (core-provider main, #816): adds the CompositionDefinition reasons
# Ready=False/ChartDigestMismatch and ChartVersionMismatch.
# Then moved to c1e32e00fdd3d399c0181c3a14077ee74cea6b4e (core-provider main, #819): adds the CompositionDefinition condition
# ChartImagesRecorded (Recorded, TooManyImages, NotRendered).
# Then moved to 831a72b36b2775f91acde9f81c7ebe3f7d97a8f9 (core-provider main, #821): adds Ready=Unknown/GrantNotSettled (verdict
# unevaluated, rolls up as healthy) and ChartRenderable=Unknown/GrantNotSettled, both clearance indefinite.
# Then moved to 085f908d5afaf157e4c007d1dfe1b7104f35def1 (core-provider main, #828): adds Ready=False/Degraded (converging: the chart projects
# status.health ready=false with reason Degraded, the composition has status.firstReadyTime, and no child is observed failed) and the
# composition status field status.firstReadyTime. The same range changes only per-writer cases and detailFields (#833, #820), no top-level text.
# Then moved to af376af3b20888bcdd6df5a341eb8115ade07974 (core-provider main, #834): adds the CompositionDefinition reasons
# Ready=False/ChartUnreadable, ScaledToZeroUndeclared, ControllerRolloutFailed, ControllerNotRunning and ServedVersionRefused (all
# failed), and narrows Unavailable to transient causes only; adds status.controllerAvailability. #834, not in a release yet; re-pin
# to 2.13.162 once tagged.
# Then moved to f57d17100e1246bceee805419f10272e9dd37c3d (core-provider main, #835): adds Ready=Unknown/ChildrenNotObserved (verdict
# converging), narrows ZeroEvidence to "children read fine, no readiness signal", and moves the child reason CreateOutcomeUnknown from
# failed to converging. #835, not in a release yet; re-pin to the tag that contains it once it exists.
# Then moved to a981a7696ac0f246a100f8604c8af0dce156a066 (core-provider main, #836): adds Ready=Unknown/ReconcileGracefullyPaused (healthy).
# #836, not in a release yet; re-pin to the tag that contains it once it exists.
# Then moved to b72763e4f69ebf3f4d84bc277c45b18cf619199a (core-provider main, #853): the class of Ready=Unknown/ChildrenForbidden goes from
# converging to failed (the portal reads it failed by hand since #720). Not in a release yet; re-pin to the tag that contains it once it exists.
# Then moved to the release tag 2.13.162 (annotated tag dda53752d0805dfe5c8a8bc781fd02492d567862, commit bbe2cfc35ea4b73da421062aba0ccbc678b8e3b1),
# which contains every commit pinned above (#835, #836, #853 and the rest). Against b72763e4 the JSON's verdicts and top-level text are unchanged;
# only sinceVersion and per-writer cases moved. The pin is now a release, not an untagged commit.
# Then moved to the release tag 2.13.165, whose two JSON files are byte-identical to 2.13.164's (behaviour-only fixes since). 2.13.164 (core-provider#867, #869): adds the CompositionDefinition reasons Ready=False/ChartDigestNotEnforceable,
# ManagementPolicyInvalid and DeletionPolicyInvalid (failed), Ready=Unknown/ReconcilePaused (healthy) and the ControllerActive=False/ChartDigestNotEnforceable
# condition (no verdict, which no generated list reads). No existing reason changed class.
# Then moved to the release tag 2.13.169. 2.13.169 adds the ApiRefRBACComplete reasons Unknown/RolesPending (core-provider#895) and keeps
# numbers as numbers (#894).
# Then moved to the release tag 2.13.171. 2.13.171 adds the CompositionDefinition condition ControllerProfileResolved: Resolved (True) and NotFound, Invalid,
# NotApplicableInPool (False), no verdict (it does not feed Ready). Nothing else changed: diffed against 2.13.169, ready-reasons.json is identical and
# cd-ready-reasons.json only gains those four rows.
# Then moved to the release tag 2.13.172. 2.13.172 rewords the CompositionDefinition ChartImagesRecorded rows (Recorded, TooManyImages, NotRendered) to mention render values, and
# the NotRendered action and clearance detail. Text only: diffed against 2.13.171, ready-reasons.json is identical and no row, verdict, class or sinceVersion changed.
# Then moved to the release tag 2.13.173. 2.13.173 rewords the CompositionDefinition ChartImagesRecorded meanings (Recorded, TooManyImages) to say the images are rendered with the cluster's served API versions.
# Text only: diffed against 2.13.172, ready-reasons.json is identical and cd-ready-reasons.json changes only those two meaning strings; no reason, class, clears-by or sinceVersion changed.
# Then moved to the release tag 2.13.176 (4fcd92bf), which carries the `action` of the KubernetesTarget table. No new reason row against 0c6bd78d: review what the regenerated maps change.
# Then moved to the release tag 2.13.178 (47de8ed8): three ReconcileError/backoff texts reworded without "pass" (Synced=False ReconcileError, its deferred variant, and the CompositionDefinition one), and one new CompositionDefinition row, Ready=False CompositionCRDTooLarge (failed). Review what the regenerated maps change.
# Then moved to 38cdfd012ccba23bdbb72075452bab1bb348382d (core-provider PR 975, issue 974; NOT tagged yet): adds Ready=False/CredentialsNotExplicit
# (connectionStatus Down), with the plain action text; the other rows are unchanged against 2.13.178. 2.13.183 is the planned release: re-pin to
# that tag once it exists and regenerate (only sinceVersion should change).
# Then moved to 83964c781bfc94161b7b8ba82318fd5ad18594bf, core-provider's final commit for 2.13.183 (the tag follows 12-23): sinceVersion is 2.13.183 there; the
# generated .tpl files do not carry it and are byte-identical to those at 38cdfd01.
# Then moved to the release tag 2.13.183 (24736cb4): only go.mod and go.sum differ from that commit, the reasons are unchanged.
# Then moved to eeb26c7d166ed8af3ca01e76e7eef8b40632ab4a (core-provider main, merged 22 Dec 17:35; NOT tagged yet): the condition KindFromOneChart and
# the `display` field (none, info, warning, error) on every reason, in one commit. 2.13.185 is the planned release: re-pin to the tag 2.13.185 when it's cut.
# Then moved to 34505ebfd09c09dce960c4ad1f8fffd152bdb836, the merge commit of core-provider PR #1051 (published with 2.13.189): it adds the condition FieldsDeclared and a `display`
# (none, info, warning, error) to the 35 rows of ready-reasons.json whose condition is not Ready, which compDisplay is generated from. Both JSON files are byte-identical to the
# ones at the PR head 849cea1027c79d91f2dd9a6e80d697edfba72fe8 this was built against, so the generated files do not change.
CORE_PROVIDER_REF = '34505ebfd09c09dce960c4ad1f8fffd152bdb836'
RAW = 'https://raw.githubusercontent.com/krateo-platformops/core-provider/{ref}/docs/{name}.json'

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
COMPOSITION, CD, CLUSTER = 'ready-reasons', 'cd-ready-reasons', 'kubernetestarget-reasons'
TABLES = (COMPOSITION, CD, CLUSTER)
# The kind each table is about, as the shared catalog keys spell it.
KINDS = {COMPOSITION: 'composition', CD: 'blueprint', CLUSTER: 'cluster'}
KNOWN_SCHEMA_VERSIONS = (1,)
VERDICTS = ('healthy', 'converging', 'failed', 'unevaluated')
STATUSES = ('True', 'False', 'Unknown')

# The portal's words for a converging Ready=False reason on a pill: Creating and
# Deleting print their own reason; HelmOperationInProgress and PendingHelmOperation, both
# timer-bounded helm operations, read Pending. The generator refuses a converging reason without a
# label, and a label for a reason that is not one, so a reason core-provider adds or reclassifies is
# decided here before it reaches a page.
PILL_LABELS = {
    'Creating': 'Creating',
    'Deleting': 'Deleting',
    'Degraded': 'Degraded',
    'HelmOperationInProgress': 'Pending',
    'PendingHelmOperation': 'Pending',
    # From core-provider #835: reclassified from failed. Its existence check is retried every resync, so it is a wait like the helm ones.
    'CreateOutcomeUnknown': 'Pending',
}

# The blueprint page's error Alert title for each Ready=False reason core-provider declares failed on a
# CompositionDefinition (portal#542; mockup revision 3, "cannot be served", approved
# 2026-11-25). The JSON carries no short meaning to title an Alert with (its per-case `meaning` is
# prose for core-provider's readers), so the titles are the portal's, and this is the one place they
# are written. The body is core-provider's `action`; the reason is the Alert's tag and the condition's
# message its Details. The generator refuses a failed Ready reason without a title, and a title for a
# reason that is not one, so a reason core-provider adds or reclassifies is decided here before it
# reaches the page. A failed Ready reason the JSON does not list (a core-provider newer than the pin)
# is titled CD_FAILED_TITLE_GENERIC, with no action.
CD_FAILED_TITLE_GENERIC = "This blueprint can’t be offered"
CD_FAILED_TITLES = {
    'Unavailable': "This blueprint can’t be offered: its chart or its controller is temporarily unavailable",
    'RemoteChartUnreachable': "This blueprint can’t be offered: the remote cluster can’t reach its chart",
    'SchemaDefaultContradiction': "This blueprint can’t be offered: a default in its chart’s values schema is not valid",
    'ValuesSchemaMissing': "This blueprint can’t be offered: its chart has no values schema",
    'DerivedNameTooLong': "This blueprint can’t be offered: a name derived from it is too long",
    'CreateWithheldByPolicy': "This blueprint can’t be offered: its management policy doesn’t allow creating it",
    # From core-provider #816 (978c0288).
    'ChartDigestMismatch': "This blueprint can’t be offered: the chart the registry returned doesn’t match its approved digest",
    'ChartVersionMismatch': "This blueprint can’t be offered: its chart version and digest name different builds",
    # From core-provider #834 (af376af3): the permanent causes Unavailable used to carry.
    'ChartUnreadable': "This blueprint can’t be offered: its chart can’t be read (access refused, not found, or not a valid chart)",
    'ScaledToZeroUndeclared': "This blueprint can’t be offered: its controller has no running copies, and the blueprint isn’t set to scale to zero (spec.controller.scaleToZero)",
    # From core-provider 2.13.178: the generated CRD would exceed the store's request limit.
    'CompositionCRDTooLarge': "This blueprint can’t be offered: its generated CRD is too large to store",
    'ControllerRolloutFailed': "This blueprint can’t be offered: its controller’s rollout gave up",
    'ControllerNotRunning': "This blueprint can’t be offered: its controller has stopped running",
    'ServedVersionRefused': "This blueprint can’t be offered: its new version can’t be added: the versions still in use would make its resource definition too large for the cluster",
    # From core-provider 2.13.164: a pinned digest no controller can enforce; the two policy strings provider-runtime could not parse. Their titles do not say "can't be offered": a management policy that does not parse leaves the reconciler observing only, and an invalid deletion policy fails Ready on a definition that is still serving (cd-ready-reasons.json cases).
    # Two causes (cd-ready-reasons.json): the OWNER of a controller, whose controller does not announce chart-digest (it is stopped), and a FOLLOWER
    # sharing an older owner's controller, whose pin differs from the owner's or whose owner is unpinned (the shared controller keeps running and may
    # well enforce pins). The title claims only what both share; the action, core-provider's, says which.
    'ChartDigestNotEnforceable': "This blueprint can’t be offered: its chart pin can’t be enforced",
    'ManagementPolicyInvalid': "Changes to this blueprint aren’t applied: its management policy can’t be read",
    'DeletionPolicyInvalid': "This blueprint’s deletion policy is not valid",
    # Ready=False while the blueprint is being DELETED, so it is not "offered" at all.
    'TeardownAwaitingDecision': "This blueprint can’t be removed: its remote cluster can’t be reached",
}

READY_TPL = os.path.join('helm', 'portal', 'templates', '_ready-reasons.tpl')
CD_TPL = os.path.join('helm', 'portal', 'templates', '_cd-ready-reasons.tpl')
ACTIONS_TPL = os.path.join('helm', 'portal', 'templates', '_reason-actions.tpl')
# The page charts that include a generated define, each with the COPIED FROM copy it needs. A copy
# found by its header alone (copies_of) is also rewritten; one named here is written when missing.
COPIES = {
    ACTIONS_TPL: [os.path.join('helm', c, 'templates', '_reason-actions.tpl') for c in ('blueprints-page', 'compositions-page', 'dashboard-page')],
}
READY_SPAN = re.compile(r'def readyFalseConverging: \{[^}]*\};')
FAILED_SPAN = re.compile(r'def readyFalseFailed: \[[^\]]*\];')
UNEVALUATED_SPAN = re.compile(r'def readyUnevaluated: \[[^\]]*\];')
UNKNOWN_SPAN = re.compile(r'def readyUnknownHealthy: \[[^\]]*\]; def readyUnknownConverging: \[[^\]]*\]; def readyUnknownFailed: \[[^\]]*\];')
COMP_DISPLAY_SPAN = re.compile(r'def compDisplay: \{[^}]*\};')
CD_SPAN = re.compile(r'def cdReadyVerdict: \{[^}]*\}; def cdDisplay: \{[^}]*\};')

_spec = importlib.util.spec_from_file_location('copied_helpers', os.path.join(HERE, 'test-copied-helpers.py'))
copied_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(copied_helpers)


# ---- reading the JSON -----------------------------------------------------------------------------

def validate_cluster(doc, name):
    """The KubernetesTarget table: rows are {type, status, reason, connectionStatus, meaning, sinceVersion} and, once core-provider words
    it, `action` (the step a person takes: the same field, with the same authority, as the other two tables)."""
    if not isinstance(doc, dict) or doc.get('schemaVersion') not in KNOWN_SCHEMA_VERSIONS or doc.get('table') != name:
        raise ValueError(f'{name}.json: not a table this generator knows (schemaVersion {doc.get("schemaVersion") if isinstance(doc, dict) else None!r}, table {doc.get("table") if isinstance(doc, dict) else None!r})')
    rows = doc.get('reasons')
    if not isinstance(rows, list) or not rows:
        raise ValueError(f'{name}.json: no reasons (a table that lists nothing must not pass)')
    seen = set()
    for e in rows:
        key = (e.get('type'), e.get('status'), e.get('reason'))
        where = f'{name}.json {key[0]}/{key[1]}/{key[2]}'
        if not isinstance(key[0], str) or key[1] not in STATUSES or not isinstance(key[2], str):
            raise ValueError(f'{where}: no type, a status that is not True, False or Unknown, or no reason')
        if key in seen:
            raise ValueError(f'{where}: listed twice')
        seen.add(key)
        if not isinstance(e.get('action', ''), str):
            raise ValueError(f'{where}: action is not a string')
    return doc


def validate(doc, name):
    """The table as read, or ValueError: a table this cannot read must not be generated from."""
    if name == CLUSTER:
        return validate_cluster(doc, name)
    if not isinstance(doc, dict):
        raise ValueError(f'{name}.json: not a JSON object')
    if doc.get('schemaVersion') not in KNOWN_SCHEMA_VERSIONS:
        raise ValueError(f'{name}.json: schemaVersion {doc.get("schemaVersion")!r} is not one this generator knows '
                         f'({", ".join(map(str, KNOWN_SCHEMA_VERSIONS))}); read what changed, then teach it')
    if doc.get('table') != name:
        raise ValueError(f'{name}.json: table is {doc.get("table")!r}, not {name!r}')
    reasons = doc.get('reasons')
    if not isinstance(reasons, list) or not reasons:
        raise ValueError(f'{name}.json: no reasons (a table that lists nothing must not pass)')
    seen = set()
    for e in reasons:
        key = (e.get('condition'), e.get('status'), e.get('reason'))
        where = f'{name}.json {key[0]}/{key[1]}/{key[2]}'
        if not isinstance(key[0], str) or key[1] not in STATUSES:
            raise ValueError(f'{where}: no condition, or a status that is not True, False or Unknown')
        if key[2] is None and not e.get('reasonFrom'):
            raise ValueError(f'{where}: no reason and no reasonFrom')
        if key in seen:
            raise ValueError(f'{where}: listed twice')
        seen.add(key)
        verdict = e.get('verdict')
        if key[0] == 'Ready' and verdict not in VERDICTS:
            raise ValueError(f'{where}: verdict {verdict!r} is not one of {", ".join(VERDICTS)}')
        if key[0] != 'Ready' and verdict is not None:
            raise ValueError(f'{where}: a verdict on a condition the rollup does not read')
        if verdict == 'unevaluated' and e.get('rollsUpAs') not in VERDICTS:
            raise ValueError(f'{where}: unevaluated without the verdict it rolls up as')
        if not isinstance(e.get('action', ''), str):
            raise ValueError(f'{where}: action is not a string')
    return doc


def fetch(dest, ref=CORE_PROVIDER_REF):
    os.makedirs(dest, exist_ok=True)
    for name in TABLES:
        url = RAW.format(ref=ref, name=name)
        body = _fetch.fetch(url)
        with open(os.path.join(dest, f'{name}.json'), 'wb') as fh:
            fh.write(body)
        print(f'fetched {url}')


def load_tables(json_dir=None):
    """{table name: validated doc}, from json_dir or fetched at the pin."""
    if json_dir is None:
        with tempfile.TemporaryDirectory() as tmp:
            fetch(tmp)
            return load_tables(tmp)
    out = {}
    for name in TABLES:
        with open(os.path.join(json_dir, f'{name}.json'), encoding='utf-8') as fh:
            out[name] = validate(json.load(fh), name)
    return out


def ready_entries(doc):
    return [e for e in doc['reasons'] if e['condition'] == 'Ready']


# ---- writing jq -----------------------------------------------------------------------------------

def jq(value):
    """A jq literal on one line, safe to open a jq program in a single-quoted YAML string and inside a
    Helm define: within strings, ' # { } are written as \\u escapes, so the text has no single quote,
    no comment marker and no template delimiter."""
    if isinstance(value, dict):
        return '{' + ', '.join(f'{jq(k)}: {jq(v)}' for k, v in value.items()) + '}'
    if isinstance(value, list):
        return '[' + ', '.join(jq(v) for v in value) + ']'
    if isinstance(value, str):
        s = json.dumps(value, ensure_ascii=False)
        for ch in "'#{}":
            s = s.replace(ch, '\\u%04x' % ord(ch))
        return s
    return json.dumps(value)


def ready_false_failed(doc):
    """readyFalseFailed, sorted: the Ready=False reasons core-provider's verdict calls failed."""
    return sorted({e['reason'] for e in ready_entries(doc) if e['status'] == 'False' and e['verdict'] == 'failed' and e.get('reason')})


def ready_unevaluated(doc):
    """readyUnevaluated, sorted: every Ready reason core-provider's verdict calls unevaluated (a parent's rollup counts none of them)."""
    return sorted({e['reason'] for e in ready_entries(doc) if e['verdict'] == 'unevaluated' and e.get('reason')})


def ready_unknown(doc, verdict):
    """The Ready=Unknown reasons core-provider's verdict puts in this class, sorted. With readyUnevaluated (the `unevaluated` class, which
    covers every status) these are the whole of the table's Unknown rows, so a page reads an Unknown reason's class here and names none."""
    return sorted({e['reason'] for e in ready_entries(doc) if e['status'] == 'Unknown' and e['verdict'] == verdict and e.get('reason')})


def unknown_defs(doc):
    return ' '.join(f'def readyUnknown{name}: {jq(ready_unknown(doc, verdict))};'
                    for name, verdict in (('Healthy', 'healthy'), ('Converging', 'converging'), ('Failed', 'failed')))


def ready_false_converging(doc):
    """readyFalseConverging, sorted by reason (it is a set): {reason: pill label}."""
    want = sorted({e['reason'] for e in ready_entries(doc) if e['status'] == 'False' and e['verdict'] == 'converging'})
    unlabelled = [r for r in want if r not in PILL_LABELS]
    if unlabelled:
        raise ValueError(f'core-provider\'s Ready=False reason(s) {", ".join(unlabelled)} are converging and have no '
                         'pill label: decide what the pill prints, then add it to PILL_LABELS')
    stray = sorted(set(PILL_LABELS) - set(want))
    if stray:
        raise ValueError(f'PILL_LABELS names {", ".join(stray)}, which core-provider does not list as a converging '
                         'Ready=False reason: decide how the portal shows it now, then drop the label')
    return {r: PILL_LABELS[r] for r in want}


# Ready reasons recognised ahead of core-provider's published list, each with its verdict, so a page reads it right on a cluster
# that is newer than the list CORE_PROVIDER_REF pins. An entry is REFUSED as soon as that list has the reason: drop it here then.
CD_READY_AHEAD = {'WaitingForCompositions': 'converging'}


def cd_ready_verdict(doc):
    """cdReadyVerdict, in the table's order: {Ready reason: verdict}. Keyed by reason alone."""
    out = {}
    for e in ready_entries(doc):
        if e['reason'] in out and out[e['reason']] != e['verdict']:
            raise ValueError(f'Ready/{e["reason"]} carries two verdicts ({out[e["reason"]]}, {e["verdict"]}) for two '
                             'statuses: cdReadyVerdict is keyed by reason alone and cannot express it')
        out[e['reason']] = e['verdict']
    listed = sorted(set(out) & set(CD_READY_AHEAD))
    if listed:
        raise ValueError(f'CD_READY_AHEAD names {", ".join(listed)}, which core-provider now lists: drop it from CD_READY_AHEAD')
    return {**out, **CD_READY_AHEAD}


DISPLAYS = ('none', 'info', 'warning', 'error')


def cd_display(doc):
    """cdDisplay, in the table's order: {"Condition/Status/Reason": display} for every row of a condition other than Ready that carries a `display`
    (core-provider's field: none, info, warning, error). A row without one is left out, so the page reads it as it did before the field existed."""
    out = {}
    for e in doc['reasons']:
        if e['condition'] == 'Ready' or 'display' not in e:
            continue
        if e['display'] not in DISPLAYS:
            raise ValueError(f'{e["condition"]}/{e["status"]}/{e["reason"]}: display {e["display"]!r} is none of {DISPLAYS}')
        out[f'{e["condition"]}/{e["status"]}/{e["reason"]}'] = e['display']
    return out


def comp_display(doc):
    """compDisplay, in the table's order: {"Condition/Status/Reason": display} for every row of the composition table whose condition is not Ready and that carries a `display`
    (core-provider's field: none, info, warning, error). A row with no reason (ApiResolved False) is keyed with an empty one, as the page reads it. A row without a display is left out."""
    out = {}
    for e in doc['reasons']:
        if e['condition'] == 'Ready' or 'display' not in e:
            continue
        if e['display'] not in DISPLAYS:
            raise ValueError(f'{e["condition"]}/{e["status"]}/{e.get("reason")}: display {e["display"]!r} is none of {DISPLAYS}')
        key = f'{e["condition"]}/{e["status"]}/{e.get("reason") or ""}'
        if key in out and out[key] != e['display']:
            raise ValueError(f'{key} has two displays ({out[key]}, {e["display"]}): the page keys by condition, status and reason')
        out[key] = e['display']
    return out


def cd_failed_titles(doc):
    """{failed Ready=False reason: its Alert title}, in the table's order."""
    entries = ready_entries(doc)
    want = [e['reason'] for e in entries if e['status'] == 'False' and e['verdict'] == 'failed']
    odd = sorted(e['reason'] for e in entries if e['status'] != 'False' and e['verdict'] == 'failed')
    if odd:
        raise ValueError(f'core-provider\'s Ready reason(s) {", ".join(odd)} are failed with a status other than False: '
                         'cdReadyFailedAlert reads only Ready=False; decide how the page shows them')
    untitled = [r for r in want if r not in CD_FAILED_TITLES]
    if untitled:
        raise ValueError(f'core-provider\'s CompositionDefinition Ready=False reason(s) {", ".join(untitled)} are failed '
                         'and have no Alert title: write one in CD_FAILED_TITLES')
    stray = sorted(set(CD_FAILED_TITLES) - set(want))
    if stray:
        raise ValueError(f'CD_FAILED_TITLES names {", ".join(stray)}, which core-provider does not list as a failed '
                         'Ready=False reason: decide how the page shows it now, then drop the title')
    return {r: CD_FAILED_TITLES[r] for r in want}


def kebab(part):
    """CamelCase to lowercase kebab, the catalog's segment spelling: ControllerActive -> controller-active, HTTPRoute -> http-route."""
    part = re.sub(r'([a-z0-9])([A-Z])', r'\1-\2', str(part))
    part = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1-\2', part)
    return re.sub(r'[^a-z0-9]+', '-', part.lower()).strip('-')


KEY_PATTERN = re.compile(r'^app\.shared\.reason-(composition|blueprint|cluster)\.[a-z0-9]+(-[a-z0-9]+)*$')


def reason_key(kind, ctype, status, reason):
    """THE SHARED CATALOG KEY of one reason row: app.shared.reason-<kind>.<type>-<status>-<reason>, each part lowercase kebab (a reasonFrom
    entry, which names no reason of its own, spells it `from`). Four dot segments in the catalog's own rule (app.<area>.<component>.<purpose>)."""
    return f'app.shared.reason-{kind}.{kebab(ctype)}-{kebab(status)}-{kebab(reason) if reason else "from"}'


def title_key(reason):
    """THE SHARED CATALOG KEY of a failed CompositionDefinition reason's Alert title: its action's key (reason_key) with -title, so the title and the
    action of one reason sit side by side in the catalog (released in 1.8.220, keys-requests/52; the earlier app.shared.reason-blueprint-title.*
    family of 1.8.218 stays in the catalog for the released charts that name it, and this portal no longer does)."""
    return reason_key('blueprint', 'Ready', 'False', reason) + '-title'


# The key of CD_FAILED_TITLE_GENERIC, the title of a failed reason the table does not list.
CD_FAILED_TITLE_GENERIC_KEY = 'app.shared.reason-blueprint.ready-false-unlisted-title'


def row_condition(e):
    return e.get('condition') or e.get('type')


def reason_actions(doc, kind=None):
    """({condition: {status: {reason: step}}}, {condition: {status: step}} for the reasonFrom entries). With `kind`, a step that has an action
    carries its shared catalog key (actionKey) beside it, so a page renders key + fallback."""
    listed, fallback = {}, {}
    for e in doc['reasons']:
        step = {'action': e.get('action', '')}
        if kind and step['action']:
            step['actionKey'] = reason_key(kind, row_condition(e), e['status'], e.get('reason'))
        for k in ('control', 'annotation', 'actors'):
            if e.get(k) is not None:
                step[k] = e[k]
        if e.get('reason') is None:
            fallback.setdefault(row_condition(e), {})[e['status']] = step
        else:
            listed.setdefault(row_condition(e), {}).setdefault(e['status'], {})[e['reason']] = step
    return listed, fallback


def shared_catalog(tables):
    """{key: EN action} for every row that has an action, from core-provider's own text, and the list of keys that collide (it must be empty)."""
    en, collisions = {}, []
    for name in TABLES:
        for e in tables[name]['reasons']:
            if not e.get('action'):
                continue
            key = reason_key(KINDS[name], row_condition(e), e['status'], e.get('reason'))
            if key in en:
                collisions.append(key)
            en[key] = e['action']
    for reason, title in CD_FAILED_TITLES.items():  # a title for a reason core-provider does not list as failed is refused by cd_failed_titles, which every render runs
        key = title_key(reason)
        if key in en:
            collisions.append(key)
        en[key] = title
    en[CD_FAILED_TITLE_GENERIC_KEY] = CD_FAILED_TITLE_GENERIC
    return en, collisions


IT_DRAFTS = os.path.join('scripts', 'fixtures', 'reason-actions.it-draft.json')
EN_JSON = os.path.join('scripts', 'generated', 'shared-reasons.en.json')
IT_JSON = os.path.join('scripts', 'generated', 'shared-reasons.it.json')


def italian_drafts(root, en):
    """({key: Italian draft}, [keys whose English has no draft]). The drafts are keyed by core-provider's English text, so a row whose text
    core-provider changes loses its draft until it is translated again, and is listed (never shown a stale translation)."""
    drafts = json.loads(read(os.path.join(root, IT_DRAFTS)))
    it, missing = {}, []
    for key, text in sorted(en.items()):
        plain = text.replace('\u2019', "'")  # the drafts are keyed by the straight-apostrophe spelling of the English
        if plain in drafts:
            it[key] = drafts[plain]
        else:
            missing.append(key)
    return it, missing


ACTIONS_HEADER = """{{/*
  portal.reasonActionsDefs — GENERATED by scripts/gen-reason-defs.py from core-provider's
  docs/ready-reasons.json (a composition) and docs/cd-ready-reasons.json (a CompositionDefinition) at
  the ref pinned there (CORE_PROVIDER_REF). Do not edit: change the pin and run the script. Its --check
  (the ready-reasons workflow) fails when this file is not what it would write.

  What a person does about a condition's reason, as core-provider words it. compositionReasonAction
  and cdReasonAction (and clusterReasonAction, from the KubernetesTarget table): input a condition ({type, status, reason}); output {action, actionKey?, control?,
  annotation?, actors?}, or null for a condition, status and reason the table does not list. action is
  the sentence for the screen ("" when there is nothing to do); control the on-screen label of the
  portal control that does the step; annotation {name, op, value?} the annotation it changes, for
  Details and never in the sentence; actors who must act (you, admin, maintainers); actionKey, when
  there is an action, the shared catalog key of its sentence (reason_key in the script:
  app.shared.reason-<kind>.<type>-<status>-<reason>, each part lowercase kebab), so a page renders
  key + fallback and the sentence is the catalog's, core-provider's English the source. These are the
  entry's top-level fields, which core-provider declares authoritative for on-screen text. A
  reasonFrom entry (a composition's ApiResolved=False, whose reasons are authn's own) is the fallback
  for its condition and status only, when no listed reason matches.

  cdReadyFailedAlert (portal#542): input a CompositionDefinition's status.conditions (array or null);
  output the blueprint page's error Alert {title, titleKey, action, actionKey, reason, message} when Ready is False with a
  reason whose verdict is failed, else null. title is the portal's (CD_FAILED_TITLES in the script; a
  failed reason the table does not list reads the generic title, with action "") and titleKey its shared catalog key (title_key in the script, the action's
  key with -title; the generic title has its own), so the Alert renders key + fallback; action is the
  entry's, and actionKey its shared catalog key ("" when there is no action); reason and message are the condition's own. A listed Ready=False reason without a title is
  not failed (Creating, Deleting converge), and the script refuses a failed one without a title, so
  "listed and untitled" means "not failed". Ready absent, not False, or with no reason (a
  core-provider older than the reason): null, never a guess. A paused definition is the caller's to
  leave out (blueprint-detail does, by cdState: its header reads Paused alone).

  Included by blueprints-page's blueprint-detail, which also takes the SchemaDefaultsDiffer sentence
  from it for schemaDefaults (portal#576). Defs only, on ONE line with no single quote, no `#`
  and no template delimiter, so it can open a jq program anywhere. COPIED byte-identical into
  blueprints-page (scripts/test-copied-helpers.py), because a define lives in the chart that declares it.
*/}}
"""


def actions_tpl(tables):
    defs = []
    for prefix, name in (('composition', COMPOSITION), ('cd', CD), ('cluster', CLUSTER)):
        listed, fallback = reason_actions(tables[name], KINDS[name])
        defs.append(f'def {prefix}ReasonActions: {jq(listed)};')
        defs.append(f'def {prefix}ReasonActionFrom: {jq(fallback)};')
        defs.append(f'def {prefix}ReasonAction: . as $c | {prefix}ReasonActions[$c.type // ""][$c.status // ""]'
                    f'[$c.reason // ""] // {prefix}ReasonActionFrom[$c.type // ""][$c.status // ""];')
    defs.append(f'def cdReadyFailedTitles: {jq(cd_failed_titles(tables[CD]))};')
    defs.append(f'def cdReadyFailedTitleKeys: {jq({r: title_key(r) for r in cd_failed_titles(tables[CD])})};')
    defs.append('def cdReadyFailedAlert: ([ (. // [])[]? | objects | select(.type == "Ready") ][0] // {}) as $r '
                '| ($r.reason // "") as $why '
                '| if $r.status != "False" or $why == "" '
                'or ((cdReasonActions.Ready.False[$why] // null) != null and (cdReadyFailedTitles[$why] // null) == null) then null '
                f'else {{title: (cdReadyFailedTitles[$why] // {jq(CD_FAILED_TITLE_GENERIC)}), titleKey: (cdReadyFailedTitleKeys[$why] // {jq(CD_FAILED_TITLE_GENERIC_KEY)}), '
                'action: ((cdReasonActions.Ready.False[$why] // {}).action // ""), actionKey: ((cdReasonActions.Ready.False[$why] // {}).actionKey // ""), reason: $why, message: ($r.message // "")} end;')
    return ACTIONS_HEADER + '{{- define "portal.reasonActionsDefs" -}}\n' + ' '.join(defs) + '\n{{- end -}}\n'


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def replace_span(text, span, new, where):
    found = span.findall(text)
    if len(found) != 1:
        raise ValueError(f'{where}: {len(found)} matches for {span.pattern!r}, want exactly one')
    return span.sub(lambda _: new, text)


def copy_header(source_rel):
    name = source_rel.split(os.sep)[-1]
    define = {READY_TPL: 'portal.readyReasonDefs', CD_TPL: 'portal.cdReadyDefs', ACTIONS_TPL: 'portal.reasonActionsDefs'}[source_rel]
    return (f'{{{{/* COPIED FROM helm/portal/templates/{name} so this chart can include {define} (a define lives in '
            'the chart that declares it). scripts/test-copied-helpers.py keeps it byte-identical. */}}\n')


def copies_of(root, source_rel):
    """{copy path: its COPIED FROM header}, for every page chart's copy of source_rel: the ones COPIES
    names (with the standard header when the file is missing or has none) and any other found by its
    header."""
    out = {os.path.join(root, rel): copy_header(source_rel) for rel in COPIES.get(source_rel, [])}
    for path in sorted(glob.glob(os.path.join(root, 'helm', '*', 'templates', os.path.basename(source_rel)))):
        m = copied_helpers.HEADER.match(read(path))
        if m and os.path.normpath(m.group(1).rstrip('.,;:')) == os.path.normpath(source_rel):
            out[path] = read(path)[:m.end()]
    return out


def render(root, tables):
    """{absolute path: content this script writes}."""
    sources = {
        READY_TPL: replace_span(replace_span(replace_span(replace_span(replace_span(read(os.path.join(root, READY_TPL)), COMP_DISPLAY_SPAN,
                                f'def compDisplay: {jq(comp_display(tables[COMPOSITION]))};', READY_TPL), READY_SPAN,
                                f'def readyFalseConverging: {jq(ready_false_converging(tables[COMPOSITION]))};', READY_TPL),
                                FAILED_SPAN, f'def readyFalseFailed: {jq(ready_false_failed(tables[COMPOSITION]))};', READY_TPL),
                                UNEVALUATED_SPAN, f'def readyUnevaluated: {jq(ready_unevaluated(tables[COMPOSITION]))};', READY_TPL),
                                UNKNOWN_SPAN, unknown_defs(tables[COMPOSITION]), READY_TPL),
        CD_TPL: replace_span(read(os.path.join(root, CD_TPL)), CD_SPAN,
                             f'def cdReadyVerdict: {jq(cd_ready_verdict(tables[CD]))}; def cdDisplay: {jq(cd_display(tables[CD]))};', CD_TPL),
        ACTIONS_TPL: actions_tpl(tables),
    }
    out = {}
    for rel, content in sources.items():
        out[os.path.join(root, rel)] = content
        for path, header in copies_of(root, rel).items():
            out[path] = header + content
    en, _collisions = shared_catalog(tables)
    it, _missing = italian_drafts(root, en)
    # The CATALOG spells an apostrophe typographically (the Italian catalog does, and in ICU a straight one is the quote character); the defs' `action` fallback stays
    # as core-provider wrote it.
    out[os.path.join(root, EN_JSON)] = json.dumps({k: v.replace("'", '\u2019') for k, v in en.items()}, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
    out[os.path.join(root, IT_JSON)] = json.dumps(it, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
    return out


def check(root, tables):
    """[(path, diff lines)] for every file that is not what render() writes."""
    out = []
    for path, want in render(root, tables).items():
        have = read(path) if os.path.isfile(path) else ''
        if have != want:
            rel = os.path.relpath(path, root)
            out.append((rel, list(difflib.unified_diff(have.splitlines(), want.splitlines(), rel, f'{rel} (generated)',
                                                       lineterm='', n=0))[2:14]))
    out = [(rel, [l if len(l) <= 240 else l[:240] + ' ...' for l in lines]) for rel, lines in out]
    en, collisions = shared_catalog(tables)
    if collisions:
        out.append(('shared reason keys', [f'two rows spell the same key: {", ".join(sorted(set(collisions)))}']))
    bad = [k for k in en if not KEY_PATTERN.match(k)]
    if bad:
        out.append(('shared reason keys', [f'not in the catalog\'s spelling: {", ".join(sorted(bad))}']))
    _it, missing = italian_drafts(root, en)
    if missing:
        out.append((IT_DRAFTS, [f'no Italian draft for the current English of {len(missing)} key(s): ' + ', '.join(missing[:6]) + (' ...' if len(missing) > 6 else '')]))
    return out


def controls(root, tables):
    """--check must catch a hand-edited map, in a source and in a copy only, and a missing file; the
    reader must refuse an unknown schemaVersion. Run on scratch copies of helm/, each regenerated first,
    so they mean the same whatever state the working tree is in."""
    problems = []

    def scratch(tmp):
        shutil.copytree(os.path.join(root, 'helm'), os.path.join(tmp, 'helm'))
        os.makedirs(os.path.join(tmp, 'scripts', 'fixtures'))
        shutil.copy(os.path.join(root, IT_DRAFTS), os.path.join(tmp, IT_DRAFTS))
        for path, content in render(tmp, tables).items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(content)

    with tempfile.TemporaryDirectory() as tmp:
        scratch(tmp)
        found = check(tmp, tables)
        if found:
            # Say what check() found: a file that differs, or only a missing Italian draft, are different problems with different fixes.
            return ['control: a freshly generated tree does not pass --check; check() found: '
                    + ' | '.join(f'{rel}: {(lines[0] if lines else "")[:200]}' for rel, lines in found[:4]) + (' | ...' if len(found) > 4 else '')]
    # Each edit adds a key by hand, so it applies whatever the JSON lists.
    edits = [('a hand-edited readyFalseFailed', READY_TPL, 'def readyFalseFailed: [', 'def readyFalseFailed: ["HandEdited", '),
             ('a hand-edited readyUnevaluated', READY_TPL, 'def readyUnevaluated: [', 'def readyUnevaluated: ["HandEdited", '),
             ('a hand-edited readyUnknownFailed', READY_TPL, 'def readyUnknownFailed: [', 'def readyUnknownFailed: ["HandEdited", '),
             ('a hand-edited readyUnknownHealthy', READY_TPL, 'def readyUnknownHealthy: [', 'def readyUnknownHealthy: ["HandEdited", '),
             ('a hand-edited readyFalseConverging', READY_TPL, 'def readyFalseConverging: {', 'def readyFalseConverging: {"HandEdited": "Pending", '),
             ('a hand-edited cdReadyVerdict', CD_TPL, 'def cdReadyVerdict: {', 'def cdReadyVerdict: {"HandEdited": "failed", '),
             ('a hand-edited compDisplay', READY_TPL, 'def compDisplay: {', 'def compDisplay: {"HandEdited/False/X": "error", '),
             ('a hand-edited cdDisplay', CD_TPL, 'def cdDisplay: {', 'def cdDisplay: {"HandEdited/False/X": "error"')]
    copy = next(iter(copies_of(root, READY_TPL)), None)
    if copy:
        edits.append(('a copy edited and its source not', os.path.relpath(copy, root), 'def readyFalseConverging: {',
                      'def readyFalseConverging: {"HandEdited": "Pending", '))
    for label, rel, old, new in edits:
        with tempfile.TemporaryDirectory() as tmp:
            scratch(tmp)
            target = os.path.join(tmp, rel)
            text = read(target)
            if old not in text:
                problems.append(f'control: {label}: {old!r} is not in {rel}, so the control tests nothing')
                continue
            with open(target, 'w', encoding='utf-8') as fh:
                fh.write(text.replace(old, new, 1))
            if not any(r == rel for r, _ in check(tmp, tables)):
                problems.append(f'control: {label} ({rel}) was NOT caught')
    for rel in [ACTIONS_TPL] + COPIES[ACTIONS_TPL]:
        with tempfile.TemporaryDirectory() as tmp:
            scratch(tmp)
            os.unlink(os.path.join(tmp, rel))
            if not any(r == rel for r, _ in check(tmp, tables)):
                problems.append(f'control: a missing {rel} was NOT caught')
    for rel in [ACTIONS_TPL] + COPIES[ACTIONS_TPL]:
        with tempfile.TemporaryDirectory() as tmp:
            scratch(tmp)
            target = os.path.join(tmp, rel)
            text = read(target)
            old = 'def cdReadyFailedTitles: {'
            if old not in text:
                problems.append(f'control: {old!r} is not in {rel}, so the control tests nothing')
                continue
            with open(target, 'w', encoding='utf-8') as fh:
                fh.write(text.replace(old, old + '"HandEdited": "a title", ', 1))
            if not any(r == rel for r, _ in check(tmp, tables)):
                problems.append(f'control: a hand-edited cdReadyFailedTitles in {rel} was NOT caught')
    failed = [e['reason'] for e in ready_entries(tables[CD]) if e['status'] == 'False' and e['verdict'] == 'failed']
    if failed:
        for label, doc in (('a failed Ready reason without a title',
                            {**tables[CD], 'reasons': tables[CD]['reasons'] + [{**next(e for e in ready_entries(tables[CD]) if e['reason'] == failed[0] and e['status'] == 'False'), 'reason': 'UntitledFailure'}]}),
                           ('a title for a reason that is not failed',
                            {**tables[CD], 'reasons': [e for e in tables[CD]['reasons'] if not (e['condition'] == 'Ready' and e['reason'] == failed[0])]})):
            try:
                cd_failed_titles(doc)
                problems.append(f'control: {label} was written instead of refused')
            except ValueError:
                pass
    else:
        problems.append('control: the CD table lists no failed Ready=False reason, so the title controls test nothing')
    for label, doc in (('an unknown schemaVersion', {**tables[CD], 'schemaVersion': 2}),
                       ('a table with no reasons', {**tables[CD], 'reasons': []})):
        try:
            validate(doc, CD)
            problems.append(f'control: {label} was read instead of refused')
        except ValueError:
            pass
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    ap.add_argument('--json-dir', help='read ready-reasons.json and cd-ready-reasons.json from DIR (default: fetch at the pin)')
    ap.add_argument('--check', action='store_true', help='write nothing; fail when a .tpl differs from what this would write')
    ap.add_argument('--fetch', metavar='DIR', help='download the two JSON files at the pin to DIR and exit')
    ap.add_argument('--ref', default=CORE_PROVIDER_REF, help='with --fetch: the core-provider ref (default: the pin)')
    args = ap.parse_args()
    if args.fetch:
        fetch(args.fetch, args.ref)
        return 0
    try:
        tables = load_tables(args.json_dir)
        if args.check:
            problems = controls(REPO, tables)
            for p in problems:
                print(f'[FAIL] {p}')
            if problems:
                return 1
            print('[PASS] controls: a hand-edited map in a source and in a copy only, a missing file or copy, an '
                  'unknown schemaVersion, an empty table, and a failed reason without a title or a stray title are caught')
            diffs = check(REPO, tables)
            for rel, lines in diffs:
                print(f'[FAIL] {rel} is not what scripts/gen-reason-defs.py writes from the reason JSON:\n      '
                      + '\n      '.join(lines))
            if diffs:
                print('Run python3 scripts/gen-reason-defs.py and review the change; never edit the maps by hand.')
                return 1
            where = args.json_dir or f'core-provider {CORE_PROVIDER_REF[:12]} (the pin)'
            print(f'[PASS] {len(render(REPO, tables))} generated .tpl files match the reason JSON from {where}')
            return 0
        for path, content in render(REPO, tables).items():
            if not os.path.isfile(path) or read(path) != content:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as fh:
                    fh.write(content)
                print(f'wrote {os.path.relpath(path, REPO)}')
        return 0
    except ValueError as exc:
        print(f'[FAIL] {exc}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
