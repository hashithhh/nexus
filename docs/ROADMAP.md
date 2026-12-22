# Roadmap

## Known limits

- **Scanned PDFs.** Nexus reads the text layer of a PDF. It has no OCR, so a scan yields no text.
- **File types.** PDF, plain text and Markdown only.
- **Cautious claim checks.** The checker leaves many correct rewordings as "not confirmed", and some of its conflict flags are wrong. See [the measurements](EVIDENCE.md#claim-checks).
- **Sources that disagree.** A sentence counts as supported when any passage supports it, even if another passage contradicts it.
- **Checks come after the answer.** The answer appears first. Verdicts follow once a background worker finishes.
- **No token streaming.** The full answer passes the safety check before any of it is sent.
- **Small answer tests.** Most answers were measured on invented documents of about a page. The [long-document test](EVIDENCE.md#long-documents) has 24 questions about well-known texts.
- **No production use.** Every measurement comes from one laptop or a local cluster.

## Next

1. Mark a sentence when one source supports it and another contradicts it.
2. OCR for scanned PDFs, with the page image beside the quoted text.
3. A larger claim test written by someone who did not build the checker.
4. Tables. Text extraction loses rows and columns today.

## Removed

These were built, then removed because nothing measured showed that they helped. The code is in the Git history.

| Feature | Removed | Reason |
| --- | --- | --- |
| Long-term memory | 2026-12-19 | Answers did not depend on it, and it mixed old text with document evidence |
| Learned ranking | 2026-12-19 | No measured gain over fixed hybrid ranking |
| Team workspaces, task canvas and agent graph | 2026-12-19 | Unrelated to checking an answer against documents |
| Plugin runtime and marketplace | Never merged | No use for it in a document tool |
