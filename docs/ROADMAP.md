# Roadmap

## Known limits

- **Scanned PDFs.** Nexus reads the text layer of a PDF. It has no OCR, so a scan yields no text.
- **File types.** PDF, plain text and Markdown only.
- **Cautious claim checks.** The checker leaves many correct rewordings as "not confirmed", and some of its conflict flags are wrong. See [the measurements](EVIDENCE.md#claim-checks).
- **Checks come after the answer.** The answer appears first. Verdicts follow once a background worker finishes.
- **No token streaming.** The full answer passes the safety check before any of it is sent.
- **No production use.** Every measurement comes from one laptop or a local cluster.

## Next

1. OCR for scanned PDFs, with the page image beside the quoted text.
2. A larger claim test written by someone who did not build the checker.
3. Tables. Text extraction loses rows and columns today.

## Removed

These were built, then removed because nothing measured showed that they helped. The code is in the Git history.

| Feature | Removed | Reason |
| --- | --- | --- |
| Long-term memory | 2026-12-19 | Answers did not depend on it, and it mixed old text with document evidence |
| Learned ranking | 2026-12-19 | No measured gain over fixed hybrid ranking |
| Team workspaces, task canvas and agent graph | 2026-12-19 | Unrelated to checking an answer against documents |
| Plugin runtime and marketplace | Never merged | No use for it in a document tool |
