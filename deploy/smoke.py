"""Check the deployed web entry points without account credentials."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import urlopen


def check(base):
    def get(path):
        with urlopen(base + path, timeout=20) as response:
            return response.read(), response.headers

    for path in ("/", "/ask", "/account", "/read/1342"):
        html, headers = get(path)
        if "text/html" not in headers.get("Content-Type", "") or b'<div id="root"' not in html:
            raise RuntimeError(f"{path} did not return the Folio frontend")
    ready, _ = get("/api/health/ready")
    health = json.loads(ready)
    retrieval = health.get("atlas_vector_search", health.get("chromadb"))
    if (health.get("status"), health.get("mongodb"), retrieval) != ("ready", "ok", "ok"):
        raise RuntimeError("Folio is not ready")
    get("/api/health/live")
    get("/api/books/?page=1&page_size=1")
    try:
        get("/api/folio-smoke-missing")
    except HTTPError as exc:
        if exc.code != 404:
            raise
    else:
        raise RuntimeError("Unknown API path did not return 404")
    print("Folio frontend, deep links, data access, and health checks passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Folio origin, including scheme")
    args = parser.parse_args()
    check(args.url.rstrip("/"))
