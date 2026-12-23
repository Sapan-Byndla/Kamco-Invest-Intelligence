"""Retrieval scoped to Kamco's public research catalogue and original PDFs."""
import logging
import re
from subprocess import TimeoutExpired
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit

from transport import Client, RobotsUnavailable

HOSTS = frozenset(("www.kamcoinvest.com", "kamcoinvest.com"))


class LibraryUnavailable(ValueError):
    """Defer the entire batch when the public library requires intervention."""


def approved(url):
    parts = urlsplit(url)
    path = unquote(parts.path)
    if (parts.scheme != "https" or parts.netloc not in HOSTS or parts.fragment
            or ".." in path.split("/") or "\\" in path or "%" in path):
        return False
    if path == "/research/archives":
        return bool(re.fullmatch(r"term_node_tid_depth_1=\d+", parts.query))
    return not parts.query and bool(re.fullmatch(
        r"/(?:(?:ar/)?node/\d+|research/type/(?:all|455)|(?:ar/)?research/[^/]+|sites/default/files/.+\.[Pp][Dd][Ff])",
        path))


class ReportClient(Client):
    def __init__(self, hosts=HOSTS, timeout=35, *, offline=False):
        super().__init__(set(hosts) & HOSTS, timeout)
        self.offline = offline
        self.unavailable = "Only local reports requested" if offline else None

    def allow_missing_policy(self, host, media_request, error):
        # RFC 9309 §2.3.1.3. Only the registered Kamco research library qualifies.
        # A published Disallow, server error or denied document is still binding.
        if error.code == 403 and host in HOSTS:
            logging.warning("%s robots.txt HTTP 403 (Ray %s). Checking public research URLs only.",
                            host, (error.headers or {}).get("cf-ray", "unknown"))
            return True
        return error.code == 404

    def retrieve(self, url, limit=4_000_000, robots=False, depth=0, *, article_image=False):
        if self.unavailable:
            raise LibraryUnavailable(self.unavailable)
        if not robots and not approved(url):
            raise ValueError("Unapproved report URL")
        try:
            return super().retrieve(url, limit, robots, depth, article_image=article_image)
        except HTTPError as exc:
            if robots:
                raise
            headers = exc.headers or {}
            if exc.code not in (401, 403, 429) and exc.code < 500:
                raise
            reason = "Cloudflare verification required" if headers.get("cf-mitigated") == "challenge" else "request refused"
            ray = headers.get("cf-ray")
            self.unavailable = f"Kamco {urlsplit(url).path} HTTP {exc.code}, {reason}" + (f" (Ray {ray})" if ray else "")
            raise LibraryUnavailable(self.unavailable) from exc
        except (RobotsUnavailable, LibraryUnavailable) as exc:
            self.unavailable = str(exc)
            raise
        except (OSError, TimeoutExpired) as exc:
            self.unavailable = f"Kamco network request failed: {str(exc)[:180]}"
            raise LibraryUnavailable(self.unavailable) from exc
