---
sidebar_position: 3
sidebar_label: "Container Labels"
---

# Container Labels

## Container (Docker or Swarm) labels

| Label                                 | Description                                                                                                                                          | Default      | Example                                                                                                          |
|---------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------|--------------|------------------------------------------------------------------------------------------------------------------|
| easyhaproxy.[definition].host         | Host(s) HAProxy is listening. More than one host use comma as delimiter                                                                              | **required** | somehost.com OR host1.com,host2.com                                                                              |
| easyhaproxy.[definition].mode         | (Optional) Is this `http` or `tcp` mode in HAProxy.                                                                                                  | http         | http or tcp                                                                                                      |
| easyhaproxy.[definition].port         | (Optional) Port HAProxy will listen for the host.                                                                                                    | 80           | 3000                                                                                                             |
| easyhaproxy.[definition].localport    | (Optional) Port container is listening.                                                                                                              | 80           | 8080                                                                                                             |
| easyhaproxy.[definition].path         | (Optional) Only requests for this path go to the container. See [Paths](#paths).                                                                     | *empty*      | /api                                                                                                             |
| easyhaproxy.[definition].path_type    | (Optional) `prefix` matches the path and everything below it; `exact` only the path itself.                                                          | prefix       | prefix or exact                                                                                                  |
| easyhaproxy.[definition].redirect     | (Optional) JSON containing key/value pair from host/to URL redirect.                                                                                 | *empty*      | \{"foo.com":"https://bla.com", "bar.com":"https://bar.org"}                                                      |
| easyhaproxy.[definition].sslcert      | (Optional) Cert PEM Base64 encoded. Do not use this if `certbot` is enabled.                                                                         | *empty*      | base64 cert + key                                                                                                |
| easyhaproxy.[definition].ssl          | (Optional) If `true` you need to provide certificate as a file. See below. Do not use with `sslcert`.                                                | false        | true or false                                                                                                    |
| easyhaproxy.[definition].ssl-check    | (Optional) `ssl`, enable health check via SSL in `mode tcp`                                                                                          | *empty*      | ssl                                                                                                              |
| easyhaproxy.[definition].certbot      | (Optional) Generate certificate with certbot. Do not use with `sslcert` parameter. More info [here](../guides/acme.md).                              | false        | true OR false                                                                                                    |
| easyhaproxy.[definition].redirect_ssl | (Optional) Redirect all requests to https                                                                                                            | false        | true OR false                                                                                                    |
| easyhaproxy.[definition].clone_to_ssl | (Optional) Copies the definition to HTTPS (443) and keeps the current port without TLS. The certificate on 443 comes from `certbot`, `sslcert` or the certificates volume; `ssl` has no effect on the current port | false        | true OR false                                                                                                    |
| easyhaproxy.[definition].balance      | (Optional) How requests are shared between the containers of the same host and path. See [Balance](#balance).                                        | roundrobin   | leastconn                                                                                                        |
| easyhaproxy.[definition].proto        | (Optional) Backend server protocol (e.g., fcgi for PHP-FPM, h2 for HTTP/2)                                                                           | *empty*      | fcgi, h2                                                                                                         |
| easyhaproxy.[definition].socket       | (Optional) Unix socket path for backend connection (alternative to host:port)                                                                        | *empty*      | /run/php/php-fpm.sock                                                                                            |

:::info Understanding Definitions
The `[definition]` is a string identifier that groups related configuration labels together. Different definitions create separate HAProxy configurations.

A single container can have multiple definitions to expose different services or ports.
:::

## Configurations

### Single Definition

```bash title="Single service configuration"
docker run \
    --label easyhaproxy.webapi.port=80\
    --label easyhaproxy.webapi.host=byjg.com.br \
    ....
```

### Multiple Definitions on the same container

```bash title="Multiple services on one container"
docker run \
    --label easyhaproxy.express.port=80 \
    --label easyhaproxy.express.localport=3000 \
    --label easyhaproxy.express.host=express.byjg.com.br \

    --label easyhaproxy.admin.port=80 \
    --label easyhaproxy.admin.localport=3001 \
    --label easyhaproxy.admin.host=admin.byjg.com.br \
    .... \
    some/myimage
```

### Multiple hosts on the same container

```bash title="Multiple hosts for one service"
docker run \
    --label easyhaproxy.express.port=80 \
    --label easyhaproxy.express.localport=3000 \
    --label easyhaproxy.express.host=express.byjg.com.br,admin.byjg.com.br \
    .... \
    some/myimage
```

If you are using docker-compose you can use this way:

```yaml
services:
  mycontainer:
    image: some/myimage
    labels:
      easyhaproxy.express.port: 80
      easyhaproxy.express.localport: 3000
      easyhaproxy.express.host: >-
        express.byjg.com.br,
        admin.byjg.com.br
```

### Paths

Containers can share a host, each serving a path of it:

```yaml title="One host, two services"
services:
  web:
    image: some/web
    labels:
      easyhaproxy.http.host: example.com
      easyhaproxy.http.localport: 8080

  api:
    image: some/api
    labels:
      easyhaproxy.http.host: example.com
      easyhaproxy.http.localport: 3000
      easyhaproxy.http.path: /api
```

- A prefix matches whole segments: `/api` matches `/api` and `/api/users`, not `/apis`.
- An exact path wins over a prefix, and the longest prefix over a shorter one, whatever the order of the containers.
- A container without `path` gets what no path matched. If there is none, the answer is 404.
- The path reaches the container unchanged: `/api/users` arrives as `/api/users`.
- Plugins and `proto` belong to each path. The certificate and `redirect_ssl` belong to the host: it is enough that one of its containers asks for them.
- A path must start with `/` and have no wildcard or regular expression; a container with an invalid path is skipped, and the log says why. Paths need `mode` http.

### Balance

`easyhaproxy.[definition].balance` takes an [HAProxy algorithm](https://docs.haproxy.org/3.3/configuration.html#4.2-balance):

| Value                                                        | The container is chosen by                       |
|--------------------------------------------------------------|--------------------------------------------------|
| `roundrobin`, `static-rr`                                    | Turns                                            |
| `leastconn`                                                  | Fewest open connections                          |
| `first`                                                      | The first one with a free connection slot        |
| `random`, `random(2)`                                        | Chance                                           |
| `source`                                                     | Client IP                                        |
| `uri`, with `whole`, `path-only`, `len 10` or `depth 2`      | Request URI (`http` mode)                        |
| `url_param name`, with `check_post`                          | A parameter of the query string (`http` mode)    |
| `hdr(name)`, with `use_domain_only`                          | A request header (`http` mode)                   |
| `rdp-cookie`, `rdp-cookie(name)`                             | RDP cookie                                       |

Any other value is replaced by `roundrobin`, and the log says so. The containers of the same host and path must have the same value.

:::note
Until version 6.5 this option was ignored, and every backend used `roundrobin`.
:::

### TCP Mode

Set `easyhaproxy.[definition].mode=tcp` if your application uses TCP protocol instead of HTTP.

```bash title="TCP mode configuration"
docker run \
    --label easyhaproxy.example.mode=tcp \
    --label easyhaproxy.example.port=3306
    --label easyhaproxy.example.localport=3306
    .... \
    some/tcp-service
```

### FastCGI (PHP-FPM) Support

EasyHAProxy supports FastCGI protocol for PHP-FPM and other FastCGI applications.

#### Using Unix Socket

```yaml title="PHP-FPM with Unix socket"
services:
  php-fpm:
    image: php:8.2-fpm
    labels:
      easyhaproxy.fcgi.host: phpapp.local
      easyhaproxy.fcgi.port: 80
      easyhaproxy.fcgi.socket: /run/php/php-fpm.sock
      easyhaproxy.fcgi.proto: fcgi
    volumes:
      - /run/php:/run/php
```

#### Using TCP Connection

```yaml title="PHP-FPM with TCP connection"
services:
  php-fpm:
    image: php:8.2-fpm
    labels:
      easyhaproxy.fcgi.host: phpapp.local
      easyhaproxy.fcgi.port: 80
      easyhaproxy.fcgi.localport: 9000
      easyhaproxy.fcgi.proto: fcgi
```

**Generated HAProxy Configuration:**

```
backend srv_phpapp_local_80
    balance roundrobin
    mode http
    option forwardfor
    http-request set-header X-Forwarded-Port %[dst_port]
    http-request add-header X-Forwarded-Proto https if { ssl_fc }
    http-request set-header X-Forwarded-Host %[req.hdr(Host)]
    http-request set-header X-Request-ID %[uuid()]
    server srv-0 /run/php/php-fpm.sock check weight 1 proto fcgi
```

### Redirect Domains

```bash title="Domain redirect configuration"
docker run \
    --label easyhaproxy.[definition].redirect='{"www.byjg.com.br":"http://byjg.com.br","byjg.com":"http://byjg.com.br"}'
```

---

## Kubernetes Ingress Annotations

When using Kubernetes, configure EasyHAProxy behavior with these annotations on your Ingress resources. Annotations apply to **all hosts** in the ingress configuration.

| Annotation                          | Description                                                                                    | Default    | Example                    |
|-------------------------------------|------------------------------------------------------------------------------------------------|------------|----------------------------|
| kubernetes.io/ingress.class         | (deprecated) Activate EasyHAProxy. Use `spec.ingressClassName` instead.                        | *optional* | easyhaproxy-ingress        |
| easyhaproxy.redirect_ssl            | (optional) Boolean. Force redirect all endpoints to HTTPS.                                     | false      | true or false              |
| easyhaproxy.certbot                 | (optional) Boolean. Request certbot certificates for the ingress domains.                      | false      | true or false              |
| easyhaproxy.redirect                | (optional) JSON. Key pair with a domain and its destination.                                   | *empty*    | \{"domain":"redirect_url"} |
| easyhaproxy.mode                    | (optional) Set the HTTP mode for that connection.                                              | http       | http or tcp                |
| easyhaproxy.proto                   | (optional) Backend server protocol. Automatically set to `fcgi` when using the fastcgi plugin. | *empty*    | fcgi, h2                   |
| easyhaproxy.listen_port             | (optional) Override the HTTP listen port created for that ingress.                             | 80         | 8081                       |
| easyhaproxy.plugins                 | (optional) Comma-separated list of plugins to enable for this ingress.                         | *empty*    | cloudflare,deny_pages      |
| easyhaproxy.plugin.`{name}`.`{key}` | (optional) Plugin-specific configuration (see [Using Plugins](../guides/plugins.md))           | *varies*   | See plugin docs            |

For annotation usage examples, see the [Kubernetes getting started guide](../getting-started/kubernetes.md).

----
[Open source ByJG](http://opensource.byjg.com)
