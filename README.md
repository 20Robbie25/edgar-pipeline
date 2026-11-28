# edgar-pipeline

A small SEC EDGAR filings pipeline. It pulls company facts and recent filing
metadata from the SEC's free APIs, stores them in SQLite, computes a few
financial ratios, and serves the results through a token-protected FastAPI app.

This is a student portfolio project focused on practical information-systems and
security habits: secret handling, constant-time token comparison, rate limits,
input validation, structured audit logs, dependency pinning, and automated
lint/test/security checks.

Status: scaffold only. Implementation coming next.
