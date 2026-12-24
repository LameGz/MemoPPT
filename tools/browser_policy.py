"""Shared offline routing for the synchronous Playwright rendering tools."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass
class OfflineTracker:
    blocked_urls: list[dict[str, str]] = field(default_factory=list)

    def summary(self):
        return {"blocked_requests": len(self.blocked_urls), "blocked_urls": list(self.blocked_urls)}

    def warnings(self, *, page=None, since=0):
        location = {} if page is None else {"page": page}
        return [dict(code="offline_resource_blocked", **location, **item)
                for item in self.blocked_urls[since:]]


def install_offline_policy(target, *, allow_file=True) -> OfflineTracker:
    """Install once before navigation. Routes live until the page/context closes.

    Prefer a context with service_workers="block" so popups are covered too.
    Chromium resolves //host/path on file pages to file://host/path (UNC).
    """
    tracker = OfflineTracker()

    def intercept(route):
        request = route.request
        url = urlsplit(request.url)
        if url.scheme in {"data", "blob", "about"} or (
            allow_file and url.scheme == "file" and url.netloc.lower() in {"", "localhost"}
        ):
            route.continue_()
            return
        tracker.blocked_urls.append({"url": request.url, "resource_type": request.resource_type})
        route.abort("blockedbyclient")

    def block_socket(socket):
        tracker.blocked_urls.append({"url": socket.url, "resource_type": "websocket"})
        # Returning without connect_to_server keeps the socket entirely local.
        # Synchronous close() here can deadlock Playwright's dispatcher.

    target.route("**/*", intercept)
    target.route_web_socket("**/*", block_socket)
    # Playwright injects WebSocket routing into new documents only. set_content
    # reuses the initial blank document, so initialize it before handing it out.
    for page in getattr(target, "pages", [target]):
        if page.url == "about:blank":
            page.goto("about:blank")
    return tracker
