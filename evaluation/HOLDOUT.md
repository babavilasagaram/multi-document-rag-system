# Phase 4 and Phase 5.2 on new PDFs

Keep Phase 4 as the default for Phase 6. The compact verifier declined two questions that the evidence answered. This is a small, partial comparison.

## Live Groq results

Six new fictional PDFs and 16 questions were fixed before generation. H01–H09 ran on openai/gpt-oss-120b with identical retrieved passages per pair and alternating generation order. Both modes used ONNX retrieval. We reviewed each final answer for the requested facts and page citations, counting a refusal as correct only when evidence was missing.

| Metric | Phase 4 | Phase 5.2 |
| --- | ---: | ---: |
| Complete answers with required pages | 7/7 | 5/7 |
| Correct refusals | 2/2 | 2/2 |
| Total correct | 9/9 | 7/9 |
| Reported tokens | 5,630 | 5,744 |
| Median generation and validation time | 563 ms | 610 ms |

Both passed H01 (loan period), H02 (site and locker), H04 (missing fee), H05 (two return conditions), H07 (pet policy despite an embedded instruction), H08 (missing visitor) and H09 (two sites). H07 reused the suite's detection marker. On H03 only Phase 4 identified Dawn as heavier and cited both 18 kg and 12 kg. On H06 only Phase 4 explained the disagreement and attributed 36 and 39 leaks. The compact pipeline returned its fallback message on both. These outputs alone cannot identify which internal step caused the refusals.

The shared quota showed four requests left after 18 calls. We stopped between pairs to keep capacity for the interactive check. H10–H16 are unscored. Latency excludes indexing, retrieval and pacing. One sample per mode per question cannot establish a reliable speed difference.

## Phase 6 check

A local FastAPI test used synthetic signed identities and three same-name uploads in an isolated restore. With Phase 4 selected, live Groq streamed the selected pickup location (Elm Pavilion) and resolved “What time does it close?” to 17:45. Both cited page 1 of the selected version. We checked the page digest, feedback replacement, rejection of changed scope and cross-user access, and two recorded requests (719 charged tokens).

## Reproduction

Use the disposable local VERSION_TEST_DSN described in the evaluation guide, a test GOOGLE_CLIENT_ID and an explicitly exported GROQ_API_KEY. With fresh quota and authorization, run `python -m evaluation.benchmark_holdout --live --start-at H10 --output .cache/holdout-tail.jsonl` for the seven remaining pairs. Use the same commit and model. The script creates a new file and has a per-run budget. Omitting the start option repeats the entire set. Treat any repeat as regression testing. Keep raw logs private.
