"""Fetch a timing document over TLS without forwarding credentials to redirects."""

import http.client
import json
import ssl
from pathlib import Path
from urllib.parse import urlsplit


def fetch(settings, force=False):
    endpoint = urlsplit(settings["url"])
    if endpoint.scheme != "https":
        raise ValueError("TLS required")
    ctx = ssl.create_default_context(
        cafile=str(Path(settings["ca"]).expanduser()) if settings.get("ca") else None
    )
    if settings.get("cert"):
        ctx.load_cert_chain(
            str(Path(settings["cert"]).expanduser()), str(Path(settings["key"]).expanduser())
        )
    conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, context=ctx, timeout=4)
    try:
        path = (endpoint.path or "/") + ("?" + endpoint.query if endpoint.query else "")
        conn.request("POST" if force else "GET", path)
        reply = conn.getresponse()
        if reply.status not in (200, 202):
            raise ValueError("Timing endpoint unavailable")
        payload = reply.read(4097)
        if len(payload) > 4096:
            raise ValueError("Oversize timing document")
        return json.loads(payload)
    finally:
        conn.close()
