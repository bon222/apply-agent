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
import datetime as dt
import re

import httpx
from bs4 import BeautifulSoup
from mcp.server.fastmcp import Context, FastMCP

mcp = FastMCP("Jobs")

_JINA_PREFIX = "https://r.jina.ai/"
_MIN_CONTENT_LEN = 200  # below this → treat as a shell page, fall back to Jina


async def _fetch_raw(client: httpx.AsyncClient, url: str) -> str:
    """Direct HTTP fetch → BeautifulSoup text. Returns empty string on failure."""
    try:
        resp = await client.get(
            url,
            headers={"User-Agent": "ApplyAgent/1.0 (+local MCP)"},
        )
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
        resp = await client.get(
            _JINA_PREFIX + url,
            headers={"Accept": "text/plain"},
        )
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
    if not re.match(r"^https?://", url, re.IGNORECASE):
        raise ValueError("url must start with http:// or https://")

    await ctx.info(f"fetching job posting: {url}")
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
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
