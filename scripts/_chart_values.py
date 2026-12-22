"""The values a chart is rendered with when nothing else is asked of it: its ci/*-values.yaml.

A chart whose per-install fields have no default on purpose (builder-publish: a claim is a request to commit to a
real repository, so it supplies name, target and files itself) cannot be rendered bare. It keeps example values in
ci/*-values.yaml (the chart-testing convention), which .helmignore keeps out of the packaged chart. Every script
that renders a chart with `helm template` and no values of its own passes this, so the rule is the same everywhere
and the same as .github/workflows/lint.yaml and the release's image gate (chart-images.yaml): a chart with ci/*-values.yaml
is rendered with them, any other as is.
"""
import glob
import os


def ci_values_args(chart_dir):
    """['-f', <file>, ...] for each ci/*-values.yaml of the chart, in name order; else []. chart_dir may be a staged copy."""
    return [a for path in sorted(glob.glob(os.path.join(chart_dir, 'ci', '*-values.yaml'))) for a in ('-f', path)]
