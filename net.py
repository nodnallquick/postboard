"""HTTPS requests that trust the same certificates as Windows itself.

Python copies every certificate Windows has stored, expired ones included, and
can pick an expired copy over the valid one a site sends. truststore asks
Windows to check the certificate instead, as browsers do.
"""
import ssl
from urllib import request

try:
    import truststore
except ImportError:  # Running from source without it: use Python's own check.
    context = None
else:
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def urlopen(target, timeout):
    return request.urlopen(target, timeout=timeout, context=context)
