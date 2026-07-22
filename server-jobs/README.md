# Jobs server (ApplyAgent v2)

Job-posting acquisition over MCP **stdio** — the one server allowed general
network access, split out of the profile domain so the PII-holding profile
server never goes online. Its output (`job_text`) is **untrusted** input.

| Surface | Name | Notes |
|---|---|---|
| Tool | `fetch_job_posting(url)` | direct fetch + BeautifulSoup extraction; Jina Reader fallback for JS-rendered sites. Fetch/tool failures are surfaced to the client, which flags that posting. |

The fetcher rejects localhost, private/link-local IPs, URL credentials, unsafe
redirect targets, redirect loops, and responses larger than 2 MiB. Local fixture
servers can be enabled deliberately with `JOBS_ALLOW_PRIVATE_URLS=1`; never set
that override for an externally exposed client. The Jina fallback shares the
public posting URL with Jina's service.

Not run by hand: the ApplyAgent client launches it over stdio from its registry
entry (`mcp_servers.json` → `"jobs"`), so its dependencies (`httpx`,
`beautifulsoup4`) live in the client's venv. Future job-discovery tools
(search, recommended jobs) belong here.
