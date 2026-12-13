"""Path-based routing: one host, several backends (#86)"""

import os
import re
from unittest.mock import Mock

import pytest
import yaml

import easymapping
from functions import RoutePath
from processor import Static
from tests.test_kubernetes_processor import create_mock_ingress, create_mock_service, scan
from tests.test_parser import load_fixture

FOLDER = os.path.dirname(os.path.realpath(__file__))


def generate(containers, **settings):
    mapping = {"customerrors": False, "certbot": {"email": "some@email.com"}, "stats": {"port": 0}, **settings}
    return easymapping.HaproxyConfigGenerator(mapping).generate(containers)


def service(host, localport, **labels):
    definition = {"host": host, "localport": localport, **labels}
    return {f"easyhaproxy.http.{key}": value for key, value in definition.items()}


def frontend(config, port):
    return re.search(rf"^frontend http_in_{port}\n(.*?)^backend ", config, re.S | re.M).group(1)


def route_order(config, port=80):
    """The servers of each use_backend of a frontend, in the order HAProxy tests them"""
    servers = {}
    for name, body in re.findall(r"^backend (\S+)\n(.*?)(?=^backend |^frontend |\Z)", config, re.S | re.M):
        servers[name] = re.findall(r"^    server \S+ (\S+)", body, re.M)
    return [servers[name] for name in re.findall(r"use_backend (srv_\S+) if", frontend(config, port))]


# --- RoutePath

@pytest.mark.parametrize("path", [None, "", "/"])
def test_no_path_is_the_catch_all(path):
    route = RoutePath(path)
    assert route.is_catch_all
    assert route.suffix == ""
    assert route.conditions == []


def test_prefix_matches_whole_segments():
    assert RoutePath("/auth").conditions == ["path /auth", "path_beg /auth/"]


def test_prefix_ignores_the_trailing_slash():
    assert RoutePath("/auth/") == RoutePath("/auth")


def test_exact_keeps_the_path_as_written():
    assert RoutePath("/auth/", "Exact").conditions == ["path /auth/"]
    assert not RoutePath("/", "exact").is_catch_all


def test_suffix_is_unique_and_a_valid_identifier():
    routes = [RoutePath("/a-b"), RoutePath("/a_b"), RoutePath("/a/b"), RoutePath("/a/b", "exact"), RoutePath("/", "exact")]
    suffixes = {route.suffix for route in routes}
    assert len(suffixes) == len(routes)
    assert all(re.fullmatch(r"[A-Za-z0-9_]+", suffix) for suffix in suffixes)


@pytest.mark.parametrize("path", ["auth", "/a b", "/a\n    http-request deny", "/a#b", "/a\"b", "/a\\b", "/*", "/a(/|$)(.*)"])
def test_unsafe_path_is_refused(path):
    with pytest.raises(ValueError):
        RoutePath(path)


def test_unknown_path_type_is_refused():
    with pytest.raises(ValueError):
        RoutePath("/auth", "regex")


# --- generated configuration

def test_paths_config():
    with open(f"{FOLDER}/expected/services-paths.txt") as expected_file:
        assert expected_file.read() == generate(load_fixture("services-paths"))


def test_order_is_exact_then_longest_prefix_then_catch_all():
    config = generate(load_fixture("services-paths"))
    expected = [["health:9002"], ["auth-admin:9001"], ["auth:9000"], ["web:8080"]]
    assert route_order(config, 80) == expected + [["api-only:7000"]]
    assert route_order(config, 443) == expected


def test_same_path_is_load_balanced():
    config = generate({"a": service("h.com", "80", path="/api"), "b": service("h.com", "80", path="/api/")})
    assert route_order(config) == [["a:80", "b:80"]]


@pytest.mark.parametrize("order", [("web", "api"), ("api", "web")])
def test_443_gets_every_path_whatever_the_discovery_order(order):
    containers = {"web": service("h.com", "80", clone_to_ssl="true"), "api": service("h.com", "81", path="/api")}
    config = generate({name: containers[name] for name in order})
    assert route_order(config, 443) == [["api:81"], ["web:80"]]


@pytest.mark.parametrize("order", [("web", "api"), ("api", "web")])
def test_443_gets_the_catch_all_when_only_a_path_is_cloned(order):
    containers = {"web": service("h.com", "80"), "api": service("h.com", "81", path="/api", clone_to_ssl="true")}
    config = generate({name: containers[name] for name in order})
    assert route_order(config, 443) == [["api:81"], ["web:80"]]


@pytest.mark.parametrize("order", [("web", "api"), ("api", "web")])
def test_certbot_and_https_redirect_are_of_the_host(order):
    containers = {
        "web": service("h.com", "80", certbot="true", redirect_ssl="true"),
        "api": service("h.com", "81", path="/api"),
    }
    config = generate({name: containers[name] for name in order})

    http = frontend(config, 80)
    assert "http-request redirect scheme https code 301 if !is_certbot_h_com_80 is_rule_h_com_80" in http
    assert "use_backend certbot_backend if is_certbot_h_com_80 is_rule_h_com_80" in http
    assert route_order(config, 443) == [["api:81"], ["web:80"]]


def test_invalid_path_skips_only_that_service():
    config = generate({"bad": service("h.com", "80", path="/a b"), "web": service("h.com", "81")})
    assert route_order(config) == [["web:81"]]


def test_tcp_ignores_the_path():
    config = generate({"db": service("db.com", "3306", port="3306", mode="tcp", path="/x")})
    assert "default_backend srv_db_com_3306\n" in config
    assert "server srv-0 db:3306 check" in config


def test_plugins_of_two_paths_do_not_share_names():
    config = generate({
        "blog": service("h.com", "9000", path="/blog", plugins="fastcgi", **{"plugin.fastcgi.document_root": "/blog"}),
        "shop": service("h.com", "9000", path="/shop", plugins="fastcgi", **{"plugin.fastcgi.document_root": "/shop"}),
    })
    defined = re.findall(r"^fcgi-app (\S+)\n    docroot (\S+)", config, re.M)
    assert sorted(docroot for _, docroot in defined) == ["/blog", "/shop"]
    assert sorted(re.findall(r"use-fcgi-app (\S+)", config)) == sorted(name for name, _ in defined)


# --- Kubernetes

def create_mock_path(path, path_type, service_name, port=8080):
    http_path = Mock(path=path, path_type=path_type)
    http_path.backend.service.name = service_name
    http_path.backend.service.port.number = port
    return http_path


SERVICES = {"web": create_mock_service("10.0.0.1"), "auth": create_mock_service("10.0.0.2")}


def test_ingress_routes_each_path_to_its_service():
    ingress = create_mock_ingress({})
    ingress.spec.rules[0].http.paths = [
        create_mock_path("/auth", "Prefix", "auth"),
        create_mock_path("/", "Prefix", "web"),
    ]
    assert route_order(generate(scan(ingress, services=SERVICES))) == [["10.0.0.2:8080"], ["10.0.0.1:8080"]]


def test_ingress_paths_to_the_same_service_are_all_kept():
    ingress = create_mock_ingress({})
    ingress.spec.rules[0].http.paths = [
        create_mock_path("/a", "Prefix", "web"),
        create_mock_path("/b", "Exact", "web"),
        create_mock_path("/c", "ImplementationSpecific", "web"),
    ]
    http = frontend(generate(scan(ingress, services=SERVICES)), 80)
    assert re.findall(r"acl is_path_\S+ (.*)", http) == ["path /b", "path /a", "path_beg /a/", "path /c", "path_beg /c/"]


def test_ingress_bad_path_keeps_the_others():
    no_service = create_mock_path("/resource", "Prefix", "web")
    no_service.backend.service = None
    ingress = create_mock_ingress({})
    ingress.spec.rules[0].http.paths = [
        create_mock_path("/a(/|$)(.*)", "ImplementationSpecific", "web"),
        no_service,
        create_mock_path("/auth", "Prefix", "auth"),
    ]
    assert route_order(generate(scan(ingress, services=SERVICES))) == [["10.0.0.2:8080"]]


# --- static YAML

def static(tmp_path, host):
    file = tmp_path / "config.yml"
    file.write_text(yaml.dump({"containers": {"h.com:80": host}}))
    return Static(str(file)).get_haproxy_conf()


def test_static_paths(tmp_path):
    config = static(tmp_path, {
        "ip": ["web:8080"],
        "clone_to_ssl": True,
        "paths": {"/auth": {"ip": ["auth:9000"]}, "/ping": {"ip": ["ping:80"], "path_type": "exact"}},
    })
    assert route_order(config, 80) == route_order(config, 443) == [["ping:80"], ["auth:9000"], ["web:8080"]]


def test_static_host_with_only_paths_has_no_catch_all(tmp_path):
    assert route_order(static(tmp_path, {"paths": {"/api": {"ip": ["api:80"]}}})) == [["api:80"]]
