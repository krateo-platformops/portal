"""The ClickHouse image the tests that EXECUTE the SQL run on, pinned by the digest of the multi-arch index. One constant, read by test-agents-cost.py and
test-audit-page.py (a second copy would drift). CLICKHOUSE_IMAGE in the environment overrides it locally.
This is 26.10.3.7, the version the platform runs (observability's chart, settings.image.tag): change it together with that one. An older server takes queries this one refuses."""
import os

CLICKHOUSE_IMAGE = os.environ.get('CLICKHOUSE_IMAGE', 'mirror.gcr.io/clickhouse/clickhouse-server@sha256:739e099abd1157390960a59e4532d21781d8fde57e6e4151cb920ea02c30b1ce')
