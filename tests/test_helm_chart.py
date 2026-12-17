"""The Helm chart, as `helm template` renders it."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).parent.parent / "helm" / "easyhaproxy"
WORKLOADS = ("DaemonSet", "Deployment")

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def container_env(*args):
    out = subprocess.run(
        ["helm", "template", "ingress", str(CHART), "--namespace", "easyhaproxy", *args],
        check=True, capture_output=True, text=True,
    ).stdout
    workload = next(d for d in yaml.safe_load_all(out) if d and d["kind"] in WORKLOADS)
    return workload["spec"]["template"]["spec"]["containers"][0]["env"]


def extra_env(*env):
    return ["--set-json", "extraEnv=" + json.dumps(env)]


def test_the_chart_sets_its_own_variables():
    env = {e["name"]: e for e in container_env()}
    assert env["EASYHAPROXY_DISCOVER"]["value"] == "kubernetes"
    assert env["HAPROXY_PASSWORD"]["value"] == "password"
    assert env["HAPROXY_STATS_ENABLE"]["value"] == "true"
    assert env["POD_NAMESPACE"]["valueFrom"] == {"fieldRef": {"fieldPath": "metadata.namespace"}}
    assert "HAPROXY_STATS_CORS_ORIGIN" not in env
    assert "EASYHAPROXY_CERTBOT_EMAIL" not in env


def test_extra_env_is_added():
    before = container_env()
    extra = {"name": "EASYHAPROXY_PLUGINS_ENABLED", "value": "cleanup"}
    assert container_env(*extra_env(extra)) == before + [extra]


@pytest.mark.parametrize("extra", [
    {"name": "HAPROXY_PASSWORD", "value": "s3cret"},
    {"name": "HAPROXY_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "stats", "key": "password"}}},
    {"name": "EASYHAPROXY_SSL_MODE", "value": "strict"},
])
def test_extra_env_replaces_the_charts_own(extra):
    env = container_env(*extra_env(extra))
    assert [e for e in env if e["name"] == extra["name"]] == [extra]
    assert len(env) == len(container_env())


def test_values_are_strings():
    """Kubernetes refuses a variable whose value is a number or a boolean."""
    env = container_env("--set", "easyhaproxy.stats.username=12345", "--set", "easyhaproxy.refresh=30")
    assert all(isinstance(e["value"], str) for e in env if "value" in e)
