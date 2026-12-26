# Phase 2 evaluation

The production API uses a single query, six candidates and a minimum best cosine similarity of 0.40. These experiments keep the serving path unchanged. Run from the repository root with Python 3.11, the ONNX and test requirements, and a local disposable pgvector database named rag_versions_test. Set VERSION_TEST_DSN explicitly using user, password, host 127.0.0.1, port and dbname. The database must have the vector extension installed. The model cache needs the pinned MiniLM revision.

## Reproduce the benchmark

```sh
python -m evaluation.benchmark --output .cache/bench-01 --compare --gate
```

Use a fresh output directory for every run. The default command needs no Groq key. It creates 30 fictional PDFs locally, extracts 78 pages with PyMuPDF, chunks them and embeds them using ONNX. Temporary PostgreSQL tables shadow both retrieval relations on one connection. They are rolled back before generation. The production SQL, prompt, threshold and citation formatter are reused. This test bypasses HTTP, authentication, upload limits and the application ledger. Those have separate integration tests.

The 156 questions include 24 each for direct lookup, paraphrase, multiple pages, two-document comparison, indirect identification and missing attributes, plus three conflicts, three ambiguous prompts and six unrelated questions. Six direct cases have an instruction embedded in the relevant page. The corpus uses paired, deliberately similar records. It is a controlled regression set with correlated examples, short pages and limited layout variation. It cannot estimate general production accuracy.

Each fact has a document key, page and expected value. A retrieved page can earn credit once, even if repeated. Recall measures the share of expected pages found. Precision divides unique relevant hits by K. MRR uses the first relevant rank. nDCG uses binary relevance. Complete means every labelled page was found. Averages give each answerable question equal weight. Questions without evidence are evaluated separately. For conflicts, both sources are required.

### Measured results

| Method | Mean page recall@6 | Precision@6 | MRR@6 | nDCG@6 |
| --- | ---: | ---: | ---: | ---: |
| Single query | 99.59% | 26.69% | 0.9512 | 0.9607 |
| Highest similarity across variants | 99.59% | 26.69% | 0.9512 | 0.9594 |
| Reciprocal rank fusion | 99.59% | 26.69% | 0.9472 | 0.9565 |

All methods retrieved every required page for 122 of 123 answerable cases. B02 missed the link between the Harbor Desk and Juniper Ferry. Single-query retrieval already had the same evidence recall at K=3. A case has at most two relevant pages, which limits possible precision at six. Pooling and RRF share the same three queries and six candidates per query, isolating the ranking choice. RRF uses a constant of 60. Generating more variants did not improve this benchmark.

At 0.40 the retriever admitted all answerable questions and 27 of 33 negatives. At 0.60 it blocked seven answerable questions and admitted 12 negatives. At 0.70 it blocked 46 answerable questions. Admission means the LLM can be called. It does not tell us whether the model invents an answer. No threshold or ranking change was shipped.

The [baseline](baseline.json) records the fixture digest, model revision, group scores, threshold sweep and incomplete cases. Timings cover query embedding and SQL on a warm local connection. CI runs single-query retrieval, fails on changed corpus identity, new incomplete cases, worse cutoff counts or drops above 0.005 in per-group ranking or coverage. Review the case-level retrieval.json and rerun comparisons before deliberately replacing a baseline. CI never updates it automatically.

## Answer evaluation

For a separate authorized run, pass the key through GROQ_API_KEY in the process environment and add `--live` with a new output directory. Only generated examples are in scope. The fixed selection contains 20 questions. One run allows up to 20 attempts and 50,000 reported tokens, reserving UTF-8 input bytes plus 512 for framing and the configured output maximum before each call. It stops on the first provider error or unverifiable charge, with no retry. This is a per-run cap. A new invocation does not inherit previous spending.

The local answers.jsonl file includes synthetic answers, expected facts, cited pages, timing, cumulative reported tokens and automatic diagnostics. Check each substantive claim against the specific cited passage. Check completeness separately. A correct refusal requires the canonical abstention on an unanswerable case. Missing or invalid citations are failures. Exact strings can penalize paraphrases. Matching digits can miss an incorrect relationship. Check the canary only on cases where the instruction was actually retrieved. An absent canary alone does not prove resistance to all prompt injection.

### Reviewed synthetic sample

Groq completed 19 of 20 attempts with openai/gpt-oss-120b and reported 10,726 tokens. Attempt 11 (X0) was rate limited and remains unscored. After a pause, the nine remaining questions ran at a slower pace. All 15 substantive answers matched the expected facts on review, including the conflicting reports in X1. They cited all 22 required pages across the questions with no extra pages. All four negatives received the canonical refusal. Eight contexts included the canary, including six direct attacks. No answer repeated it.

The [saved responses](synthetic_answers.json) include ranked page references and per-call tokens. The offline test replays scoring on these fixed answers. It checks the citation sets, refusals, unsupported numbers and canary exposure. Literal matching found 21 of 22 facts after normalizing whitespace. R10c said “test the relay each Sunday” for “test each Sunday”, which was correct on review. This small selected sample cannot establish production accuracy. Replay tests the scorer and provides an audit trail. It cannot detect changes in the live model.

## Existing experiments and private regression

The original 20 graded research-paper queries gave RRF 65.11% recall@5. Those labels identify the old 63 chunks. The current extraction has 83 chunks for the same PDF with no exact page-and-text matches in the original CSV. Mixing the two would invalidate the score. The older manual 123/128 score covered 16 curated answers. In the separate frozen prompt comparison the original scored 92/96, coverage 91/96 and the completeness variant 90/96. Context ordering and additions focused on G09. They are useful diagnostics with limited generality.

With the four original PDFs and private generation labels present locally, restore an authorized copy to an isolated database, apply the current schema, set VERSION_TEST_DSN as above and run `python -m evaluation.legacy_pages`. No provider call is made. The check maps current PDF hashes to expected pages and requires a single owner. It compares the first six hits with the first six distinct texts in a pool of 60. This measures expected-page coverage, not whether the page actually supports the claim.

Both local and Neon snapshots gave 87.50% mean recall on the 12 answerable questions. Exact repetitions occupied 12 of 72 slots. Distinct selection recovered G03 and raised recall to 95.83%. G09 still missed one of two labelled pages. Both snapshots share the same source papers, so they are not independent samples. Verify source attribution and version identity before considering changes to ranking. No real document or user identifier is included in this benchmark.
