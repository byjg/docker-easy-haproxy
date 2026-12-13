import json

import yaml

from easymapping import HaproxyConfigGenerator
from functions import ContainerEnv, Functions, RoutePath, logger_easyhaproxy

from .interface import ProcessorInterface


class Static(ProcessorInterface):
    def __init__(self, filename=None):
        self.parsed_object = None
        self.static_content = None
        self.static_content = None
        self.cfg = None
        super().__init__(filename)

    def inspect_network(self):
        """Load YAML and convert containers to Docker-style container metadata"""
        # Load YAML
        # An empty file, or a key with nothing under it, loads as None
        self.static_content = yaml.load(Functions.load(self.filename), Loader=yaml.FullLoader) or {}

        # Convert containers to label format
        self.parsed_object = self._convert_yaml_to_labels()

    def _convert_yaml_to_labels(self):
        """
        Convert static YAML containers to Docker label format.
        Returns: {IP: {labels}} structure that parse() can process
        """
        container_metadata = {}

        # Get global plugin configuration
        global_plugins = self.static_content.get("plugins") or {}
        global_enabled = global_plugins.get("enabled") or []
        global_plugin_config = global_plugins.get("config") or {}

        for host_port, config in (self.static_content.get("containers") or {}).items():
            config = config or {}
            # Parse hostname:port from key
            if ":" in host_port:
                hostname, port = host_port.rsplit(":", 1)
            else:
                hostname = host_port
                port = "80"

            # Create definition: hostname_port (e.g., host1_com_br_80)
            definition = hostname.replace(".", "_") + f"_{port}"

            # Handle redirect-only entries (no backend)
            if "redirect" in config and "ip" not in config and "paths" not in config:
                # Create metadata with redirect but mark as redirect-only to skip backend creation
                fake_ip = f"redirect-{hostname}-{port}"
                if fake_ip not in container_metadata:
                    container_metadata[fake_ip] = {}

                container_metadata[fake_ip].update({
                    f"{self.label}.{definition}.host": hostname,
                    f"{self.label}.{definition}.port": port,
                    f"{self.label}.{definition}.redirect": json.dumps({hostname: config["redirect"]}),
                    f"{self.label}.{definition}.redirect_only": "true",  # Marker to skip backend
                })
                continue

            for path, path_config in self._paths(config):
                self._add_path(container_metadata, hostname, port, path, path_config, global_enabled, global_plugin_config)

        return container_metadata

    @staticmethod
    def _paths(config):
        """
        The (path, config) pairs of a host. The host itself is the catch-all, unless it only has "paths".
        A path starts from the config of its host and overrides what it declares.
        """
        paths = config.get("paths") or {}
        host_config = {key: value for key, value in config.items() if key != "paths"}
        if not paths or "ip" in config:
            yield None, host_config

        inherited = {key: value for key, value in host_config.items() if key != "ip"}
        for path, path_config in paths.items():
            yield path, {**inherited, **(path_config or {})}

    def _add_path(self, container_metadata, hostname, port, path, config, global_enabled, global_plugin_config):
        """Add the labels of one path of a host (None: the whole host) to each of its containers"""
        # Create definition: hostname_port (e.g., host1_com_br_80), plus the path when there is one
        definition = hostname.replace(".", "_") + f"_{port}"
        if path is not None:
            try:
                definition += RoutePath(path, config.get("path_type")).suffix
            except ValueError as e:
                logger_easyhaproxy.warning(f"{hostname}:{port} - Skipped: {e}")
                return

        # Get IPs/containers
        ip_list = config.get("ip") or [hostname]

        # Process each container/IP
        for container_spec in ip_list:
            # Parse container:localport
            if ":" in container_spec:
                container_addr, localport = container_spec.rsplit(":", 1)
            else:
                container_addr = container_spec
                localport = "80"

            # Use container address as IP (could be IP, DNS, or container name)
            ip = container_addr

            # Build labels dict
            labels = {
                f"{self.label}.{definition}.host": hostname,
                f"{self.label}.{definition}.port": port,
                f"{self.label}.{definition}.localport": localport,
            }
            if path is not None:
                labels[f"{self.label}.{definition}.path"] = path

            # Add optional settings
            for key in ["mode", "certbot", "redirect_ssl", "ssl", "balance", "proto", "ssl-check", "clone_to_ssl", "path_type"]:
                if key in config:
                    value = config[key]
                    # Convert boolean to string
                    if isinstance(value, bool):
                        value = "true" if value else "false"
                    labels[f"{self.label}.{definition}.{key}"] = str(value)

            # Handle plugins
            host_plugins = config.get("plugins", global_enabled)
            if host_plugins:
                # Convert list to comma-separated string if needed
                if isinstance(host_plugins, list):
                    plugins_str = ",".join(host_plugins)
                else:
                    plugins_str = host_plugins
                labels[f"{self.label}.{definition}.plugins"] = plugins_str

                # Process plugin configurations
                host_plugin_config = config.get("plugin") or {}

                # Parse plugins list
                plugins_list = host_plugins if isinstance(host_plugins, list) else [p.strip() for p in host_plugins.split(",")]

                for plugin_name in plugins_list:
                    # Merge global and host-specific config
                    merged_config = {}
                    if plugin_name in global_plugin_config:
                        merged_config.update(global_plugin_config[plugin_name] or {})
                    if plugin_name in host_plugin_config:
                        merged_config.update(host_plugin_config[plugin_name] or {})

                    # Convert plugin config to labels
                    for config_key, config_value in merged_config.items():
                        label_key = f"{self.label}.{definition}.plugin.{plugin_name}.{config_key}"

                        # Convert list values to comma-separated strings
                        if isinstance(config_value, list):
                            label_value = ",".join(str(v) for v in config_value)
                        else:
                            label_value = str(config_value)

                        labels[label_key] = label_value

            # Initialize container entry if it doesn't exist
            if ip not in container_metadata:
                container_metadata[ip] = {}

            # Merge labels instead of overwriting
            container_metadata[ip].update(labels)

    def parse(self):
        """Create HaproxyConfigGenerator with YAML config merged into env vars"""
        self.cfg = HaproxyConfigGenerator(ContainerEnv.read(self.static_content))
