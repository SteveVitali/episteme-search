# Security policy

## Reporting a vulnerability

Please report a suspected vulnerability **privately**, through GitHub's private vulnerability reporting: open the
repository's **Security** tab and choose **Report a vulnerability**. Include what you found, where (a file, an
endpoint or a request), how to reproduce it, and what an attacker could gain.

If private reporting is unavailable, open an ordinary issue that asks for a private channel and contains **no
details** of the problem. Never put vulnerability details, exploit code or credentials in a public issue, pull
request or discussion.

We aim to acknowledge a report within a few days and to agree a disclosure date with you once a fix is ready.

## Scope

In scope: the code and configuration in this repository, including

- the API, MCP endpoint, console and sign-in (`es/api`, `es/mcp`, `es/console`, `es/shell`);
- authentication, API keys, quotas and spending limits;
- the content rules: any way to make the service emit stored article text, or to reach a removed document;
- the webhook sender's protection against requests to private or internal addresses;
- the sandboxed HTML extractor (`es/extract`) and the ingest pipeline's handling of untrusted pages;
- secrets handling, the CI workflows and the deployment scripts.

Out of scope: denial of service by traffic volume alone; findings in third-party services the system calls (report
those to their vendors); and reports from automated scanners without a demonstrated impact.

## Supported versions

Only the latest commit on the `main` branch is supported.
