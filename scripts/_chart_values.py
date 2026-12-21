"""The values file a chart is rendered with when nothing else is asked of it: ci/ci-values.yaml.

A chart whose per-install fields have no default on purpose (builder-publish: a claim is a request to commit to a
real repository, so it supplies name, target and files itself) cannot be rendered bare. It keeps example values in
ci/ci-values.yaml (the chart-testing convention), which .helmignore keeps out of the packaged chart. Every script
that renders a chart with `helm template` and no values of its own passes this, so the rule is the same everywhere
and the same as .github/workflows/lint.yaml: a chart with ci/ci-values.yaml is rendered with it, any other as is.
"""
import os


def ci_values_args(chart_dir):
    """['-f', <ci/ci-values.yaml>] when the chart has one, else []. chart_dir may be a staged copy."""
    path = os.path.join(chart_dir, 'ci', 'ci-values.yaml')
    return ['-f', path] if os.path.isfile(path) else []
