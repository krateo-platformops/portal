"""The ClickHouse image the tests that EXECUTE the SQL run on, pinned by the digest of the multi-arch index. One constant, read by test-agents-cost.py and
test-audit-page.py (a second copy would drift). CLICKHOUSE_IMAGE in the environment overrides it locally."""
import os

CLICKHOUSE_IMAGE = os.environ.get('CLICKHOUSE_IMAGE', 'mirror.gcr.io/clickhouse/clickhouse-server@sha256:f5443f9ffa48f0154cdd50cab39fed732201762574a27f04f1f564bbba81832d')
