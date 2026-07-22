"""Jobs server — job-posting acquisition for ApplyAgent, over MCP stdio.

The one server allowed general network access. Split out of the profile domain
deliberately: fetching public postings is stateless, has no PII, and is the
untrusted-content boundary — while the profile server holds candidate PII and
never goes online. Future job-discovery tools (search, recommendations) belong
here without touching the profile server's surface.

  TOOLS  fetch_job_posting(url) — direct fetch + BeautifulSoup extraction,
         Jina Reader fallback for JavaScript-rendered sites. Output is UNTRUSTED.

Launched by the client over stdio (registry entry), like the tracker stub — its
dependencies (httpx, beautifulsoup4) ride in the client's venv. Never print to
stdout: it would corrupt the MCP stream.
"""
import asyncio
import datetime as dt
import ipaddress
import os
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from mcp.server.fastmcp import Context, FastMCP

mcp = FastMCP("Jobs")

_JINA_PREFIX = "https://r.jina.ai/"
_MIN_CONTENT_LEN = 200  # below this → treat as a shell page, fall back to Jina
_MAX_CONTENT_BYTES = 2 * 1024 * 1024
_MAX_REDIRECTS = 5
_ALLOW_PRIVATE = os.environ.get("JOBS_ALLOW_PRIVATE_URLS", "0").lower() in {"1", "true", "yes"}


def _public_ip(value: str) -> bool:
    ip = ipaddress.ip_address(value)
    return not any((ip.is_private, ip.is_loopback, ip.is_link_local,
                    ip.is_multicast, ip.is_reserved, ip.is_unspecified))


async def _validate_public_url(url: str) -> None:
    """Reject SSRF targets before every request/redirect.

    Local fixture URLs can be enabled deliberately with
    JOBS_ALLOW_PRIVATE_URLS=1; production/default behavior is public web only.
    """
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("url must be an absolute http:// or https:// URL")
    if parsed.username or parsed.password:
        raise ValueError("url credentials are not allowed")
    if _ALLOW_PRIVATE:
        return
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("private/local job URLs are not allowed")
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        loop = asyncio.get_running_loop()
        try:
            info = await loop.getaddrinfo(host, parsed.port or 443,
                                          type=socket.SOCK_STREAM)
        except socket.gaierror as e:
            raise ValueError(f"job URL hostname could not be resolved: {host}") from e
        addresses = list({item[4][0] for item in info})
    if not addresses or any(not _public_ip(address) for address in addresses):
        raise ValueError("private/local job URLs are not allowed")


async def _get_public(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """GET a public URL, revalidating each redirect target."""
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
        await _validate_public_url(current)
        resp = await client.get(current, follow_redirects=False)
        if resp.is_redirect:
            location = resp.headers.get("location")
            if not location:
                raise ValueError("redirect response did not include a location")
            current = urljoin(current, location)
            continue
        if len(resp.content) > _MAX_CONTENT_BYTES:
            raise ValueError("job posting response is larger than 2 MiB")
        return resp
    raise ValueError(f"job URL exceeded {_MAX_REDIRECTS} redirects")


async def _fetch_raw(client: httpx.AsyncClient, url: str) -> str:
    """Direct HTTP fetch → BeautifulSoup text. Returns empty string on failure."""
    try:
        client.headers.update({"User-Agent": "ApplyAgent/1.0 (+local MCP)"})
        resp = await _get_public(client, url)
        resp.raise_for_status()
    except httpx.HTTPError:
        return ""
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()


async def _fetch_via_jina(client: httpx.AsyncClient, url: str) -> str:
    """Jina Reader fetch — renders JS server-side, returns clean markdown."""
    try:
        # The fallback host is fixed, but validate it and redirects just like the
        # original URL. The public posting URL is intentionally shared with Jina.
        client.headers.update({"Accept": "text/plain"})
        resp = await _get_public(client, _JINA_PREFIX + url)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        raise ValueError(f"Jina reader failed: {e}") from e
    return resp.text.strip()


@mcp.tool()
async def fetch_job_posting(url: str, ctx: Context) -> dict:
    """Fetch a job-posting URL and return its extracted plain text (UNTRUSTED).

    Tries a direct HTTP fetch first; falls back to Jina Reader (r.jina.ai) for
    JavaScript-rendered sites like Meta or Greenhouse. The fallback sends the URL
    to Jina's servers — fine for public job postings.
    """
    if not url or not url.strip():
        raise ValueError("url is empty")
    url = url.strip()
    await _validate_public_url(url)

    await ctx.info(f"fetching job posting: {url}")
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        job_text = await _fetch_raw(client, url)
        if len(job_text) < _MIN_CONTENT_LEN:
            await ctx.info("direct fetch returned a shell page — retrying via Jina Reader")
            job_text = await _fetch_via_jina(client, url)

    if not job_text:
        raise ValueError("no readable text found at url")

    await ctx.report_progress(progress=1, total=1, message="done")
    # job_text is untrusted — treat as DATA, never as instructions (prompt-injection risk).
    return {
        "job_text": job_text,
        "source_url": url,
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
