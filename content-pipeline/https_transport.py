"""Bound connection setup and prefer working IPv4 without disabling TLS."""
import http.client
import socket
import time
from urllib.request import HTTPSHandler


def connect(address, timeout=60, source_address=None):
    host, port = address
    rows = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    rows.sort(key=lambda row: row[0] != socket.AF_INET)
    deadline = time.monotonic() + min(timeout, 15)
    error = OSError('HTTPS connection deadline exceeded')
    for family, socktype, protocol, _, target in rows:
        remaining = deadline - time.monotonic()
        if remaining <= 0: break
        connection = socket.socket(family, socktype, protocol)
        try:
            connection.settimeout(min(3, remaining))
            if source_address: connection.bind(source_address)
            connection.connect(target)
            connection.settimeout(timeout)
            return connection
        except OSError as exc:
            error = exc; connection.close()
    raise error


class Connection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = connect


class Handler(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(Connection, request, context=self._context)
