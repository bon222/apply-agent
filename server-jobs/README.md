# Jobs server (ApplyAgent v2)

Job-posting acquisition over MCP **stdio** — the one server allowed general
network access, split out of the profile domain so the PII-holding profile
server never goes online. Its output (`job_text`) is **untrusted** input.

| Surface | Name | Notes |
|---|---|---|
| Tool | `fetch_job_posting(url)` | direct fetch + BeautifulSoup extraction; Jina Reader fallback for JS-rendered sites. Unreachable pages come back as `job_text` starting `"Warning:"` — the client flags, never scores. |

Not run by hand: the ApplyAgent client launches it over stdio from its registry
entry (`mcp_servers.json` → `"jobs"`), so its dependencies (`httpx`,
`beautifulsoup4`) live in the client's venv. Future job-discovery tools
(search, recommended jobs) belong here.
