"""The balance label reaches the backend it was set for"""

import re

import pytest

from tests.test_paths import create_mock_ingress, generate, scan, service, static


def balances(config):
    return dict(re.findall(r"^backend (srv_\S+)\n    balance (.*)$", config, re.M))


@pytest.mark.parametrize("balance", [
    "roundrobin", "static-rr", "leastconn", "first", "source", "random", "random(2)",
    "uri", "uri whole", "uri path-only", "uri depth 2", "uri len 10 depth 2",
    "url_param id", "url_param id check_post", "hdr(Host)", "hdr(X-User) use_domain_only",
    "rdp-cookie", "rdp-cookie(name)",
])
def test_supported_balance_is_used(balance):
    assert balances(generate({"web": service("h.com", "80", balance=balance)})) == {"srv_h_com_80": balance}


@pytest.mark.parametrize("balance", [
    "", "bogus", "LeastConn", "hdr", "url_param", "hdr_dom", "map-based", "random(0)", "source\n    http-request deny",
])
def test_unsupported_balance_falls_back_to_roundrobin(balance):
    config = generate({"web": service("h.com", "80", balance=balance)})
    assert balances(config) == {"srv_h_com_80": "roundrobin"}
    assert "http-request deny\n" not in config


def test_default_is_roundrobin():
    assert balances(generate({"web": service("h.com", "80")})) == {"srv_h_com_80": "roundrobin"}


def test_each_host_has_its_own():
    config = generate({"a": service("a.com", "80", balance="leastconn"), "b": service("b.com", "80", balance="source")})
    assert balances(config) == {"srv_a_com_80": "leastconn", "srv_b_com_80": "source"}


def test_each_path_has_its_own_also_on_443():
    config = generate({
        "web": service("h.com", "80", balance="source", clone_to_ssl="true"),
        "api": service("h.com", "81", path="/api", balance="leastconn"),
    })
    found = balances(config)
    assert found["srv_h_com_80"] == found["srv_h_com_443"] == "source"
    assert sorted(found.values()) == ["leastconn", "leastconn", "source", "source"]


def test_tcp_balance():
    config = generate({"db": service("db.com", "3306", port="3306", mode="tcp", balance="leastconn")})
    assert balances(config) == {"srv_db_com_3306": "leastconn"}


def test_ingress_annotation():
    config = generate(scan(create_mock_ingress({"easyhaproxy.balance": "leastconn"})))
    assert balances(config) == {"srv_test_example_com_80": "leastconn"}


def test_static_balance(tmp_path):
    assert balances(static(tmp_path, {"ip": ["web:80"], "balance": "leastconn"})) == {"srv_h_com_80": "leastconn"}
