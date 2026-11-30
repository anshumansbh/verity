# ADR-0020: Platform web fetch tool with compliance and SSRF controls

- Status: Proposed
- Date: 2026-12-01

## Context
Job Search (career pages, JSON-LD) and later Research need to fetch public web pages
from a server on the internet. Uncontrolled fetching risks SSRF into the VPS's internal
network, abusive request rates, and ignoring site access rules.

## Decision
A built-in `web.fetch` tool (risk `read`) in the platform `tools` module, used by skills
and integrations alike:
- **SSRF guard**: resolve DNS first, block private, loopback, link-local and metadata
  ranges, re-check on every redirect; http/https only; max redirects, size and time.
- **robots.txt** respected (cached per host) with an identifying user agent; no login,
  cookie walls or CAPTCHA solving.
- Per-host token-bucket rate limiting and `Retry-After` handling.
- Output: final URL, status, headers subset, text extraction, and parsed schema.org
  JSON-LD; marked **untrusted** content.
- Domains can be denied by config (job boards whose terms forbid automated access).

## Consequences
One audited, rate-limited path to the web; adapters don't each re-implement it.
