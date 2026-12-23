"""Bounded, same-host HTTP collection with per-host robots checks and pacing."""
import time
import subprocess
import tempfile
from email import message_from_bytes
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

AGENT = "KamcoIntelligence/1.0"


class RobotsUnavailable(ValueError):
    """The policy could not be read. No publisher rule has been inferred."""


class Client:
    def __init__(self, hosts, timeout=75, media_hosts=()):
        self.timeout = timeout
        self.hosts = set(hosts)
        self.media_hosts = set(media_hosts)
        self.rules = {}
        self.next_request = {}

    def allow_missing_policy(self, host, media_request, error):
        # RFC 9309 §2.3.1.3. General news collection stays conservative.
        return error.code == 404 or (error.code == 403 and media_request)

    def retrieve(self, url, limit=4_000_000, robots=False, depth=0, *, article_image=False):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in self.hosts or depth > 4:
            raise ValueError("Unapproved destination")
        host = parts.netloc
        if not robots:
            media_request = article_image and host in self.media_hosts
            rules_key = (host, media_request)
            if rules_key not in self.rules:
                policy = RobotFileParser()
                try:
                    raw = self.retrieve(f"https://{host}/robots.txt", robots=True)
                    text = raw.decode("utf-8-sig", "replace").lstrip()
                    if text.lower().startswith(("<!doctype html", "<html")):
                        raise RobotsUnavailable(f"{host} returned HTML instead of robots.txt")
                    policy.parse(text.splitlines())
                except HTTPError as exc:
                    if self.allow_missing_policy(host, media_request, exc):
                        policy.parse([])
                    else:
                        ray = (exc.headers or {}).get("cf-ray")
                        policy = RobotsUnavailable(f"{host} robots.txt HTTP {exc.code}"
                                                   + (f" (Cloudflare Ray {ray})" if ray else ""))
                except RobotsUnavailable as exc:
                    policy = exc
                self.rules[rules_key] = policy
            rule = self.rules[rules_key]
            if isinstance(rule, RobotsUnavailable):
                raise RobotsUnavailable(str(rule))
            if not rule.can_fetch(AGENT, url):
                raise ValueError("Disallowed by robots.txt")
            time.sleep(max(0, self.next_request.get(host, 0) - time.monotonic()))
            self.next_request[host] = time.monotonic() + max(1, rule.crawl_delay(AGENT) or 0)
        with tempfile.TemporaryFile() as body, tempfile.NamedTemporaryFile() as header:
            proc = subprocess.run(
                [
                    "curl",
                    "--disable",
                    "--compressed",
                    "--silent",
                    "--show-error",
                    "--globoff",
                    "--proto",
                    "=https",
                    "--connect-timeout",
                    "15",
                    "--max-time",
                    str(self.timeout),
                    "--max-filesize",
                    str(limit),
                    "--user-agent",
                    AGENT,
                    "--dump-header",
                    header.name,
                    "--url",
                    url,
                ],
                stdout=body,
                stderr=subprocess.PIPE,
                timeout=self.timeout + 5,
            )
            if proc.returncode:
                raise IOError(proc.stderr.decode(errors="replace").strip())
            header.seek(0)
            raw = header.read().strip().split(b"\r\n\r\n")[-1].split(b"\n", 1)
            status = int(raw[0].split()[1])
            headers = message_from_bytes(raw[1] if len(raw) > 1 else b"")
            if status in (301, 302, 303, 307, 308) and headers.get("Location"):
                dest = urlsplit(urljoin(url, headers["Location"]))
                if dest.scheme == "http" and dest.netloc in self.hosts:
                    dest = dest._replace(scheme="https")
                return self.retrieve(dest.geturl(), limit, robots, depth + 1, article_image=article_image)
            if status != 200:
                raise HTTPError(url, status, "HTTP response", headers, None)
            body.seek(0)
            data = body.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Response exceeded size limit")
            return data
