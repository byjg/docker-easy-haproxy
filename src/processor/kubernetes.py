import base64
import os
import socket
import time

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from functions import Consts, ContainerEnv, Functions, RoutePath, logger_easyhaproxy

from .interface import ProcessorInterface


class Kubernetes(ProcessorInterface):
    # ImplementationSpecific is ours to define: a prefix, like a path without pathType
    PATH_TYPES = {"Exact": RoutePath.EXACT, "Prefix": RoutePath.PREFIX, "ImplementationSpecific": RoutePath.PREFIX}

    def __init__(self, filename=None, api_instance=None, v1=None):
        self.parsed_object = None

        # Only load config if API clients are not provided (allows dependency injection for testing)
        if api_instance is None or v1 is None:
            config.load_incluster_config()
            config.verify_ssl = False

        # Use injected clients or create new ones (dependency injection pattern)
        self.api_instance = api_instance or client.CoreV1Api()
        self.v1 = v1 or client.NetworkingV1Api()
        self.cert_cache = {}
        self.deployment_mode_cache = None
        self.ingress_addresses_cache = None
        self.addresses_cache_time = 0
        super().__init__()

    def _detect_deployment_mode(self):
        """
        Detect the deployment mode (daemonset, nodeport, clusterip).

        Only the mode is cached: it cannot change while the pod runs. The
        Service is read again when the addresses are refreshed, because a
        cloud LoadBalancer gets its address after EasyHAProxy has started.

        Returns: mode (str)
        """
        if self.deployment_mode_cache:
            return self.deployment_mode_cache

        self.deployment_mode_cache = self._find_deployment_mode()
        return self.deployment_mode_cache

    def _find_deployment_mode(self):
        env_config = ContainerEnv.read()

        # Check for manual override
        if env_config['deployment_mode'] != 'auto':
            logger_easyhaproxy.info(f"Using manual deployment mode: {env_config['deployment_mode']}")
            return env_config['deployment_mode']

        try:
            # Get current pod name from hostname
            pod_name = socket.gethostname()
            namespace = os.getenv('POD_NAMESPACE', 'easyhaproxy')

            # Read current pod
            pod = self.api_instance.read_namespaced_pod(pod_name, namespace)

            # Check owner references to determine if DaemonSet or Deployment
            if pod.metadata.owner_references:
                owner_kind = pod.metadata.owner_references[0].kind

                if owner_kind == 'DaemonSet':
                    logger_easyhaproxy.info("Detected deployment mode: daemonset")
                    return 'daemonset'
                elif owner_kind in ['ReplicaSet', 'Deployment']:
                    # Check if Service exists
                    service = self._get_easyhaproxy_service()
                    if service:
                        if service.spec.type == 'NodePort':
                            logger_easyhaproxy.info("Detected deployment mode: nodeport")
                            return 'nodeport'
                        logger_easyhaproxy.info("Detected deployment mode: clusterip")
                        return 'clusterip'
        except Exception as e:
            logger_easyhaproxy.warn(f"Failed to detect deployment mode: {e}, defaulting to daemonset")

        return 'daemonset'

    def _get_easyhaproxy_service(self):
        """Get the EasyHAProxy service if it exists."""
        try:
            namespace = os.getenv('POD_NAMESPACE', 'easyhaproxy')
            # The Helm chart passes its Service name; without it, try the common names
            service_name = ContainerEnv.read()['service_name']
            service_names = [service_name] if service_name else ['easyhaproxy', 'ingress-easyhaproxy']

            for service_name in service_names:
                try:
                    service = self.api_instance.read_namespaced_service(service_name, namespace)
                    return service
                except Exception:
                    continue
            return None
        except Exception as e:
            logger_easyhaproxy.warn(f"Failed to get EasyHAProxy service: {e}")
            return None

    def _get_ingress_addresses(self, mode):
        """
        Get IP addresses or hostnames to report in ingress status.

        Args:
            mode: Deployment mode (daemonset, nodeport, clusterip)

        Returns:
            List of dicts: [{"ip": "..."}, {"hostname": "..."}]
        """
        env_config = ContainerEnv.read()
        cache_ttl = env_config.get('ingress_status_update_interval', 30)

        # Return cached if still valid
        if self.ingress_addresses_cache and (time.time() - self.addresses_cache_time) < cache_ttl:
            return self.ingress_addresses_cache

        addresses = []
        service = self._get_easyhaproxy_service() if mode in ['nodeport', 'clusterip'] else None

        try:
            if mode == 'daemonset':
                # Get nodes where DaemonSet pods are running
                namespace = os.getenv('POD_NAMESPACE', 'easyhaproxy')
                label_selector = "app.kubernetes.io/name=easyhaproxy"

                pods = self.api_instance.list_namespaced_pod(namespace, label_selector=label_selector)
                node_names = set(pod.spec.node_name for pod in pods.items if pod.spec.node_name)

                # Get external IPs from these nodes
                for node_name in node_names:
                    node = self.api_instance.read_node(node_name)
                    for addr in node.status.addresses:
                        if addr.type == 'ExternalIP':
                            addresses.append({"ip": addr.address})
                            break
                    else:
                        # Fallback to InternalIP if no ExternalIP
                        for addr in node.status.addresses:
                            if addr.type == 'InternalIP':
                                addresses.append({"ip": addr.address})
                                break

            elif mode == 'nodeport':
                # Get all node IPs (traffic can reach any node via NodePort)
                nodes = self.api_instance.list_node()
                for node in nodes.items:
                    for addr in node.status.addresses:
                        if addr.type == 'ExternalIP':
                            addresses.append({"ip": addr.address})
                            break
                    else:
                        # Fallback to InternalIP
                        for addr in node.status.addresses:
                            if addr.type == 'InternalIP':
                                addresses.append({"ip": addr.address})
                                break

            elif mode == 'clusterip':
                # Check if LoadBalancer status is available
                if service and service.status and service.status.load_balancer:
                    lb_ingress = service.status.load_balancer.ingress or []
                    for ing in lb_ingress:
                        if ing.ip:
                            addresses.append({"ip": ing.ip})
                        if ing.hostname:
                            addresses.append({"hostname": ing.hostname})

                # If no LoadBalancer, check for external hostname override
                if not addresses and env_config['external_hostname']:
                    addresses.append({"hostname": env_config['external_hostname']})

                # Fallback to ClusterIP
                if not addresses and service:
                    addresses.append({"ip": service.spec.cluster_ip})

        except Exception as e:
            logger_easyhaproxy.warn(f"Failed to get ingress addresses: {e}")

        # Cache the result
        self.ingress_addresses_cache = addresses
        self.addresses_cache_time = time.time()

        return addresses

    def _update_ingress_status(self, ingress, addresses):
        """
        Update the status of an ingress resource.

        Args:
            ingress: V1Ingress object
            addresses: List of address dicts [{"ip": "..."}, {"hostname": "..."}]
        """
        if not addresses:
            return

        try:
            # Create status patch
            status_body = {
                "status": {
                    "loadBalancer": {
                        "ingress": addresses
                    }
                }
            }

            # Update status using patch (not replace)
            self.v1.patch_namespaced_ingress_status(
                name=ingress.metadata.name,
                namespace=ingress.metadata.namespace,
                body=status_body,
                field_manager="easyhaproxy"
            )

            logger_easyhaproxy.debug(
                f"Updated ingress {ingress.metadata.namespace}/{ingress.metadata.name} "
                f"status with {len(addresses)} address(es)"
            )

        except Exception as e:
            logger_easyhaproxy.warn(
                f"Failed to update status for ingress "
                f"{ingress.metadata.namespace}/{ingress.metadata.name}: {e}"
            )

    def _check_annotation(self, annotations, key, default=None):
        if key not in annotations:
            return default
        return annotations[key]

    def inspect_network(self):

        ret = self.v1.list_ingress_for_all_namespaces(watch=False)

        # Detect deployment mode once per cycle for ingress status updates
        env_config = ContainerEnv.read()
        if env_config['update_ingress_status']:
            ingress_addresses = self._get_ingress_addresses(self._detect_deployment_mode())
        else:
            ingress_addresses = []

        self.parsed_object = {}
        for ingress in ret.items:
            # Support both new spec.ingressClassName and deprecated annotation for backward compatibility
            ingress_class = None
            is_match = False

            # Check new spec.ingressClassName first (preferred)
            if hasattr(ingress.spec, 'ingress_class_name') and ingress.spec.ingress_class_name is not None:
                ingress_class = ingress.spec.ingress_class_name
                # Modern spec uses 'easyhaproxy'
                is_match = (ingress_class == "easyhaproxy")
            # Fall back to deprecated annotation
            elif ingress.metadata.annotations and 'kubernetes.io/ingress.class' in ingress.metadata.annotations:
                ingress_class = ingress.metadata.annotations['kubernetes.io/ingress.class']
                # Deprecated annotation uses 'easyhaproxy-ingress' for backward compatibility
                is_match = (ingress_class == "easyhaproxy-ingress")

            # Skip if no ingress class is defined or it doesn't match
            if not is_match:
                continue

            ingress_name = f"{ingress.metadata.namespace}/{ingress.metadata.name}"
            try:
                routes = self._inspect_ingress(ingress)
            except Exception as e:
                # One Ingress the code does not expect must not stop the others
                logger_easyhaproxy.warn(f"Ingress {ingress_name} - Skipped: {e}")
                continue

            for cluster_ip, route in routes.items():
                self.parsed_object.setdefault(cluster_ip, {}).update(route)

            # Update ingress status if enabled
            if env_config['update_ingress_status'] and ingress_addresses:
                self._update_ingress_status(ingress, ingress_addresses)

    def _inspect_ingress(self, ingress):
        """The routes of one Ingress, by the cluster IP of their Service"""
        routes = {}
        ssl_hosts = []

        annotations = ingress.metadata.annotations or {}
        # Annotations use the label prefix (EASYHAPROXY_LABEL_PREFIX, "easyhaproxy" by default)
        certbot = self._check_annotation(annotations, f"{self.label}.certbot")
        redirect_ssl = self._check_annotation(annotations, f"{self.label}.redirect_ssl")
        redirect = self._check_annotation(annotations, f"{self.label}.redirect")
        mode = self._check_annotation(annotations, f"{self.label}.mode")
        proto = self._check_annotation(annotations, f"{self.label}.proto")
        listen_port = self._check_annotation(annotations, f"{self.label}.listen_port", 80)
        plugins = self._check_annotation(annotations, f"{self.label}.plugins")
        plugin_prefix = f"{self.label}.plugin."

        # Extract plugin-specific configurations
        plugin_annotations = {}
        for annotation_key, annotation_value in annotations.items():
            if annotation_key.startswith(plugin_prefix):
                plugin_annotations[annotation_key] = annotation_value

        # Get ingress name for logging
        ingress_name = f"{ingress.metadata.namespace}/{ingress.metadata.name}"

        # Generic k8s_secret annotation processing
        # Pattern: easyhaproxy.plugin.X.k8s_secret.KEY: "secret_name" or "secret_name/key_name"
        # Result: easyhaproxy.plugin.X.KEY: "<base64-encoded-content>"
        k8s_secret_annotations = {}
        for annotation_key, secret_value in list(plugin_annotations.items()):
            # Check if this annotation contains k8s_secret pattern
            if ".k8s_secret." in annotation_key:
                try:
                    # Parse the annotation key
                    # Example: "easyhaproxy.plugin.jwt_validator.k8s_secret.pubkey" -> "pubkey"
                    parts = annotation_key.split(".k8s_secret.")
                    if len(parts) != 2:
                        logger_easyhaproxy.warn(
                            f"Ingress {ingress_name} - Malformed k8s_secret annotation: {annotation_key}"
                        )
                        continue

                    prefix = parts[0]  # "easyhaproxy.plugin.jwt_validator"
                    config_key = parts[1]  # "pubkey"
                    target_annotation = f"{prefix}.{config_key}"  # "easyhaproxy.plugin.jwt_validator.pubkey"

                    # Parse secret_value: can be "secret_name" or "secret_name/key_name"
                    if "/" in secret_value:
                        secret_name, explicit_key_name = secret_value.split("/", 1)
                        use_explicit_key = True
                    else:
                        secret_name = secret_value
                        explicit_key_name = None
                        use_explicit_key = False

                    # Read the secret
                    secret = self.api_instance.read_namespaced_secret(
                        secret_name,
                        ingress.metadata.namespace
                    )

                    # Try to find the key in the secret data
                    secret_data = None
                    tried_keys = []

                    if use_explicit_key:
                        # User specified exact key name - only try that one
                        tried_keys = [explicit_key_name]
                        if explicit_key_name in secret.data:
                            secret_data = secret.data[explicit_key_name]
                            logger_easyhaproxy.debug(
                                f"Ingress {ingress_name} - Found explicit secret key '{explicit_key_name}' "
                                f"in secret '{secret_name}'"
                            )
                    else:
                        # No explicit key - try config_key and common variations
                        tried_keys = [config_key]
                        if config_key in secret.data:
                            secret_data = secret.data[config_key]
                        else:
                            # Try common variations for the requested key
                            variations = []
                            if config_key == "pubkey":
                                variations = ["public-key", "jwt.pub", "tls.crt"]
                            elif config_key == "password":
                                variations = ["pass", "pwd"]
                            elif config_key == "api_key":
                                variations = ["apikey", "api-key", "key"]

                            for variation in variations:
                                tried_keys.append(variation)
                                if variation in secret.data:
                                    secret_data = secret.data[variation]
                                    logger_easyhaproxy.debug(
                                        f"Ingress {ingress_name} - Found secret key '{variation}' "
                                        f"for requested key '{config_key}'"
                                    )
                                    break

                    if secret_data:
                        # Decode from base64 (Kubernetes secrets are base64-encoded)
                        # Then re-encode to base64 for plugin (plugin expects base64-encoded)
                        decoded = base64.b64decode(secret_data).decode('ascii')
                        reencoded = base64.b64encode(decoded.encode('ascii')).decode('ascii')

                        # Store the processed annotation
                        k8s_secret_annotations[target_annotation] = reencoded

                        logger_easyhaproxy.info(
                            f"Ingress {ingress_name} - Loaded '{config_key}' from secret "
                            f"'{secret_name}' for annotation '{target_annotation}'"
                        )
                    else:
                        logger_easyhaproxy.warn(
                            f"Ingress {ingress_name} - Secret '{secret_name}' found but "
                            f"no matching key (tried: {', '.join(tried_keys)})"
                        )

                except Exception as e:
                    logger_easyhaproxy.warn(
                        f"Ingress {ingress_name} - Failed to process k8s_secret annotation "
                        f"'{annotation_key}' with value '{secret_value}': {e}"
                    )

        # Merge k8s_secret annotations into plugin_annotations
        # k8s_secret annotations will NOT override existing explicit annotations (lower priority)
        for key, value in k8s_secret_annotations.items():
            if key not in plugin_annotations:
                plugin_annotations[key] = value
            else:
                logger_easyhaproxy.debug(
                    f"Ingress {ingress_name} - Skipping k8s_secret annotation '{key}' "
                    f"because explicit annotation already exists"
                )

        data = {"creation_timestamp": ingress.metadata.creation_timestamp.strftime("%x %X"),
                "resource_version": ingress.metadata.resource_version, "namespace": ingress.metadata.namespace}

        if ingress.spec.tls is not None:
            for tls in ingress.spec.tls:
                try:
                    secret = self.api_instance.read_namespaced_secret(tls.secret_name, ingress.metadata.namespace)
                    if not secret.data or "tls.crt" not in secret.data or "tls.key" not in secret.data:
                        continue

                    if tls.secret_name not in self.cert_cache or self.cert_cache[tls.secret_name] != secret.data:
                        self.cert_cache[tls.secret_name] = secret.data
                        Functions.save(
                            f"{Consts.certs_haproxy}/{tls.secret_name}.pem",
                            base64.b64decode(secret.data["tls.crt"]).decode('ascii') + "\n" + base64.b64decode(
                                secret.data["tls.key"]).decode('ascii')
                        )

                    ssl_hosts.extend(tls.hosts or [])
                except Exception as e:
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Get secret failed: '{e}'")

        logger_easyhaproxy.debug(f"Ingress {ingress_name} - SSL Hosts found '{ssl_hosts}'")

        if ingress.spec.default_backend is not None:
            logger_easyhaproxy.warn(f"Ingress {ingress_name} - defaultBackend is not supported; ignored")

        for rule in ingress.spec.rules or []:
            if not rule.host:
                logger_easyhaproxy.warn(f"Ingress {ingress_name} - A rule without host is not supported; skipped")
                continue
            if rule.http is None:
                logger_easyhaproxy.warn(f"Ingress {ingress_name} - Rule {rule.host} has no paths; skipped")
                continue
            for http_path in rule.http.paths:
                try:
                    route_path = RoutePath(http_path.path, self.PATH_TYPES.get(http_path.path_type))
                except ValueError as e:
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Rule {rule.host} - Skipped: {e}")
                    continue
                backend = http_path.backend
                if backend.service is None:
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Rule {rule.host} - Only a Service backend is supported; skipped")
                    continue

                service_name = backend.service.name
                try:
                    service = self.api_instance.read_namespaced_service(service_name, ingress.metadata.namespace)
                except ApiException as e:
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Service {service_name} - Failed: '{e}'")
                    continue

                # A headless Service has the string "None"; an ExternalName Service has no cluster IP
                cluster_ip = service.spec.cluster_ip
                if cluster_ip in (None, "None"):
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Service {service_name} has no cluster IP (headless or ExternalName); skipped")
                    continue

                port_number = self._service_port(backend.service.port, service)
                if port_number is None:
                    logger_easyhaproxy.warn(f"Ingress {ingress_name} - Service {service_name} has no port named '{backend.service.port.name}'; skipped")
                    continue

                rule_data = {}
                definition = f"{self.label}.{rule.host.replace('.', '-')}_{port_number}{route_path.suffix}"
                rule_data[f"{definition}.host"] = rule.host
                rule_data[f"{definition}.port"] = listen_port
                rule_data[f"{definition}.localport"] = port_number
                if not route_path.is_catch_all:
                    rule_data[f"{definition}.path"] = route_path.path
                    rule_data[f"{definition}.path_type"] = route_path.type
                if rule.host in ssl_hosts:
                    rule_data[f"{definition}.clone_to_ssl"] = 'true'
                if redirect_ssl is not None:
                    rule_data[f"{definition}.redirect_ssl"] = redirect_ssl
                if certbot is not None:
                    rule_data[f"{definition}.certbot"] = certbot
                if redirect is not None:
                    rule_data[f"{definition}.redirect"] = redirect
                if mode is not None:
                    rule_data[f"{definition}.mode"] = mode
                if proto is not None:
                    rule_data[f"{definition}.proto"] = proto
                rule_data[f"{definition}.balance"] = self._check_annotation(annotations, f"{self.label}.balance", "roundrobin")

                # Add plugin configuration
                if plugins is not None:
                    rule_data[f"{definition}.plugins"] = plugins

                # Add plugin-specific configurations
                for plugin_key, plugin_value in plugin_annotations.items():
                    # Convert easyhaproxy.plugin.X.Y to easyhaproxy.{definition}.plugin.X.Y
                    plugin_config_key = f"{definition}.plugin." + plugin_key[len(plugin_prefix):]
                    rule_data[plugin_config_key] = plugin_value

                routes.setdefault(cluster_ip, dict(data)).update(rule_data)

        return routes

    @staticmethod
    def _service_port(port, service):
        """The Service port an Ingress backend names, by number or by name"""
        if port.number is not None:
            return port.number
        for service_port in service.spec.ports or []:
            if service_port.name == port.name:
                return service_port.port
        return None
