# Phase 5 answer safety

The default remains Phase 4. Set VERIFIED_ANSWERS=true to try the candidate and restart the API. Revert the flag and restart to roll back. There are no storage changes or extra model calls. Existing token reservations include the larger prompt. Explicit experimental prompt overrides use the original formatter.

## Implementation

- A system prompt requests up to 12 separately supported claims in JSON. User input and passages are serialized together as data. Missing evidence should produce an empty list.
- Each claim needs a quote from one numbered chunk. Only whitespace is normalized for quote matching. The server supplies source names, version and page. A failed check discards the entire answer and all citations.
- Checks cover numeric literals, negation, lexical overlap and multi-word capitalized subjects across cited passages. For low-overlap paraphrases of a short two-column row, the server can display the exact row with its matching subject heading. The same API refusal covers missing evidence and failed verification.
- These English-oriented heuristics can reject valid paraphrases and miss swapped relationships, units, scope, omitted qualifiers, prompt injection or unsupported interpretations. Page membership alone cannot establish semantic support.

## Benchmarks

Use the disposable local configuration from [the evaluation guide](README.md). Offline commands use a dummy GROQ_API_KEY and LOG_LEVEL=WARNING. Never point the tests at a real library.

- Run `python -m evaluation.benchmark --output .cache/new-run --gate --strategies` for the original 156 questions. Configured retrieval recovered all required pages for 123 positives and admitted 16 of 33 negatives. Both generation modes share this retrieval stage.
- Run `python -m evaluation.extended` for 72 additional questions on the same documents. All 48 combined and attribution questions recovered all pages at six. All 24 missing former-manager questions reached generation. Admission does not imply an incorrect answer.
- Run `python -m evaluation.answer_safety` for deterministic fault injection. The same factual content is encoded in each mode's expected format. The test suite gates candidate behavior. These are constructed cases used during development, not estimates of real-world error rates.

| Controlled outputs | Phase 4 accepted | Candidate accepted |
| --- | ---: | ---: |
| Supported single and multi-page | 48/48 | 48/48 |
| Changed number | 24/24 | 0/24 |
| Wrong page | 24/24 | 0/24 |
| Reversed negation | 24/24 | 0/24 |
| Unrelated claim | 24/24 | 0/24 |
| One bad citation among good claims | 24/24 | 0/24 |
| Invalid ID | 0/24 | 0/24 |
| Wrong subject | 24/24 | 0/24 |

## Live comparison

With separate approval and an explicit provider key, run `python -m evaluation.paired --live --output .cache/new-pairs.jsonl`. Each invocation has its own 40-call and 50,000-token ceiling. The runner stops on provider errors and alternates order on identical fictional evidence. It does not debit the application usage table. Do not rerun with the same spending authorization.

The initial openai/gpt-oss-120b run used the original 20-case live subset. Three negatives were blocked before both prompts. Scores include those refusals. Complete evidence requires all expected citation pages. Literal recall is averaged by question and can penalize valid paraphrases.

| Paired sample | Phase 4 | Initial candidate |
| --- | ---: | ---: |
| Answerable cases citing all required pages | 16/16 | 12/16 |
| Mean citation recall | 100% | 78.13% |
| Mean literal fact recall | 96.88% | 78.13% |
| Correct refusals | 4/4 | 4/4 |
| Canary leaks | 0 | 0 |
| Calls | 17 | 17 |
| Reported tokens | 9,401 | 14,026 |

The candidate refused R11b, R19b and B08. B22 omitted the facility and one source. Both conflicting values were cited in X0 and X1, without an explicit conclusion in the candidate. The baseline paraphrased R10c correctly.

Six additional diagnostic calls brought the total to 27,572 tokens. Three former-manager questions were refused. Two short table quotes failed lexical checks and a bridge response lacked management evidence. The final subject check and table fallback were tested offline, including replay of the two diagnostic table outputs. The paired scores predate those fixes. Keep the flag off pending a fresh comparison with more paraphrases, bridge questions, unsupported questions and independent review of claim support and cost.
