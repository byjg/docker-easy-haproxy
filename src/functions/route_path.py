import hashlib
import re


class RoutePath:
    """The path of a route inside a host: what a request must match to reach its servers

    Without a path (or with the prefix "/") the route is the catch-all of the host.
    """

    PREFIX = "prefix"
    EXACT = "exact"

    # The characters RFC 3986 allows in a path, without those HAProxy or a shell-like parser could read as syntax.
    # It also refuses the wildcards and regular expressions other ingress controllers accept.
    __VALID = re.compile(r"/[A-Za-z0-9\-._~%!&+,;=:@/]*")

    def __init__(self, path=None, path_type=None):
        self.path = path or "/"
        self.type = (path_type or self.PREFIX).lower()

        if self.type not in (self.PREFIX, self.EXACT):
            raise ValueError(f"path_type '{path_type}' is not '{self.PREFIX}' or '{self.EXACT}'")
        if not self.__VALID.fullmatch(self.path):
            raise ValueError(f"path '{path}' must start with / and have only plain URL characters")

        if self.type == self.PREFIX:
            # "/auth/" and "/auth" are the same prefix
            self.path = self.path.rstrip("/") or "/"

    @property
    def is_catch_all(self):
        return self.type == self.PREFIX and self.path == "/"

    def __eq__(self, other):
        return isinstance(other, RoutePath) and (self.type, self.path) == (other.type, other.path)

    def __hash__(self):
        return hash((self.type, self.path))

    def __repr__(self):
        return f"RoutePath('{self.path}', '{self.type}')"

    @property
    def suffix(self):
        """Makes the names of the host (backend, ACL, plugin files) unique for this path; empty for the catch-all"""
        if self.is_catch_all:
            return ""
        readable = re.sub(r"[^A-Za-z0-9]+", "_", self.path).strip("_")
        digest = hashlib.sha256(f"{self.type}:{self.path}".encode()).hexdigest()[:8]
        return f"_{readable}_{digest}" if readable else f"_{digest}"

    @property
    def conditions(self):
        """HAProxy ACL conditions; the request matches when any of them does

        A prefix matches whole segments: /auth matches /auth and /auth/login, not /authors.
        """
        if self.is_catch_all:
            return []
        if self.type == self.EXACT:
            return [f"path {self.path}"]
        return [f"path {self.path}", f"path_beg {self.path}/"]

    @property
    def order(self):
        """Sort key: HAProxy takes the first match, so exact paths go first, then the longest prefix"""
        return self.type != self.EXACT, -len(self.path), self.path
