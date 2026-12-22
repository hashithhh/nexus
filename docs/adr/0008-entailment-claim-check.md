# ADR-0008: Check claims with an entailment model

Date: 2026-12-22
Status: Accepted

## Context

The claim checker compared words and embeddings. On 40 fixed claims it accepted
29 of 30 false ones. "The bridge was closed" and "the bridge was not closed"
share almost every word, so no threshold on overlap can separate them.

## Decision

Use a small natural language inference model, `nli-deberta-v3-xsmall`, 8-bit
ONNX, on the CPU. For each claim it compares every passage sentence, then every
pair of neighbouring sentences, and returns one of three verdicts. The model
reads each sentence with its document's name in front, because answers say "the
Larkspur study found" where the source says "we found".

| Verdict | Rule |
| --- | --- |
| Supported | Entailment is at least 0.8, and every number in the claim is in the passages |
| Contradicted | Contradiction is at least 0.9, and the sentence shares at least 40% of the claim's weighted terms |
| Not found | Anything else |

The interface shows "possible conflict" rather than "contradicted", and always
quotes the sentence that decided it, because the model is sometimes wrong.

The word-overlap score remains for two jobs. It orders the passages behind a
claim, and it is the fallback when the model files are not installed. Each
stored claim records which method checked it.

## How the rules were chosen

Models and thresholds were compared on the 40 older claims and on a sample of
the SciFact train split. The document name was added after studying mistakes on
the first held-out set, so a second set was written and committed before the
change was chosen. Every run on a test set is listed with the results. [Results](../EVIDENCE.md#claim-checks).

## Consequences

- Far fewer false claims are shown as supported.
- More true claims are left as "not confirmed", mostly rewordings.
- A claim takes about 0.6 seconds of CPU instead of 20 ms. The work runs in a
  background worker, so the answer does not wait for it.
- The model adds an 87 MB file. Its hash is checked on download and on load.

## Alternatives considered

- **A higher overlap threshold.** It cannot separate a sentence from its negation.
- **Asking the answering model to judge itself.** It would cost another
  generation, and it repeats its own mistakes.
- **Larger NLI models.** The next size up caught fewer false claims on the
  development data.
