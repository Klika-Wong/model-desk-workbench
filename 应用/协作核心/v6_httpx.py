"""Defer the optional outbound HTTP stack until a client or its error types are used.

The local server and runner keep their existing httpx.Client / AsyncClient
attributes. Import machinery handles concurrent first use and caches the module.
"""


def __getattr__(name):
    if name.startswith("_"):
        raise AttributeError(name)
    import httpx
    return getattr(httpx, name)
