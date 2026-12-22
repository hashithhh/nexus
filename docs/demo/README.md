# Try Nexus in five minutes

The local review stack uses [registration](http://127.0.0.1:13004/register) and [sign in](http://127.0.0.1:13004/login). These accounts are separate from the old stack. Use a test password.

1. Open **Activity → Queue upload** and choose [Zephyr.txt](Zephyr.txt). The upload should move to Completed. Open **View history** to inspect queue entry, worker claim and result. Open the library to check the filename.
2. Open **Chat** and ask “According to my Zephyr document, what was the south field efficiency and how many panels were tested?” Expect 24 percent and 36 panels. Check which passage supports those numbers.
3. Open **Check this answer** after the background analysis completes. Each sentence is supported, not confirmed or a possible conflict, with the source text that decided it.
4. Ask “According to the document, what was the north field efficiency?” The report gives no north field result. A number here is an unsupported answer. Inspect the evidence before relying on a response.
5. Reload the page and reopen the chat from the sidebar. Check that the answer survived the refresh. In **Activity**, look for the completed analysis and token count. One turn can include a query-rewriting call.

Compare the completed job with the [recorded worker crash](../EVIDENCE.md#worker-crash-recovery). Its second attempt took over after lease expiry.

The [API readiness check](http://127.0.0.1:18004/ready) covers PostgreSQL and Redis. An actual chat turn also checks the local model bridge. A slow first generation can include model loading.

For a disposable local stack, run the following from the repository root with Chrome and the API environment installed. The generation benchmark expects the local review server on port 18004 and submits five turns. Run only against a stack configured with a local model.

```bash
CHROME_CHANNEL=chrome SMOKE_GENERATE=1 node apps/web/scripts/stack-smoke.mjs
apps/api/.venv/bin/python apps/api/benchmarks/generation.py
npx playwright install ffmpeg
CHROME_CHANNEL=chrome node apps/web/scripts/demo.mjs /tmp/Nexus-demo.webm
```
