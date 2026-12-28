# Phase 2 evaluation

See [the fresh Phase 4 and 5.2 comparison](HOLDOUT.md) for paired live results and the Phase 6 check.

See [Phase 5.2 verifier results](VERIFIER.md) for the completed 40-question comparison and offline replay.

See [Phase 5.1 compact answers](COMPACT.md) for the partial three-way comparison and checkpoint instructions.

See [Phase 5 answer safety](ANSWERS.md) for the expanded benchmark, paired Groq results and rollout switch.

The Phase 2 reference uses a single query, six candidates and a minimum best cosine similarity of 0.40. Run from the repository root with Python 3.11, the ONNX and test requirements, and a local disposable pgvector database named rag_versions_test. Set VERSION_TEST_DSN explicitly using user, password, host 127.0.0.1, port and dbname. The database must have the vector extension installed. The model cache needs the pinned MiniLM revision.

The [legacy manual scores](legacy-metrics.json) preserve totals from two earlier prompt reviews. Raw passages, source-specific questions and individual model responses stay local. Use fictional fixtures for public examples.

## Phase 3 retrieval

Run `python -m evaluation.benchmark --output .cache/phase3-01 --strategies --gate` to compare each feature alone, all four together and the configured API settings. The frozen Phase 2 reference is always measured. The strategies.json report includes per-case ranks, guard decisions and timings. CI checks each variant against the original baseline and rejects lost complete evidence with reranking, any blocked positive, or more than 16 admitted negatives with the guard. The optional Phase 2 live command still evaluates the reference only.

| Strategy | Synthetic page recall@6 | MRR@6 | Negatives admitted / 33 | Historical recall@6 | Synthetic median ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Phase 2 | 99.59% | .9512 | 27 | 87.50% | 4.46 |
| Duplicate filtering | 99.59% | .9512 | 27 | 95.83% | 4.61 |
| Hybrid | 99.59% | .9512 | 27 | 87.50% | 5.68 |
| Reranking | 100% | .9634 | 27 | 87.50% | 5.10 |
| Evidence check | 99.59% | .9512 | 16 | 87.50% | 4.37 |
| All four | 100% | .9634 | 16 | 95.83% | 6.11 |
| API defaults | 100% | .9634 | 16 | 95.83% | 5.27 |

Reranking recovered B02 and raised synthetic nDCG@6 from .9607 to .9684. No answerable question was blocked. The historical set has 12 answerable questions on each restored snapshot. Repeated slots fell from 12/72 to zero with duplicate filtering. G03 recovered and G09 still missed one page. Among four historical negatives, two passed on the local restore and one on the Neon restore under every strategy. These are retrieval and admission measures. The Phase 2 answers below predate the ranking changes. No new answer quality or provider savings were measured.

### API settings and rollback

Change the environment settings and restart the backend. Setting all four to false restores Phase 2. No migration, reindexing, new model or additional dependency is required.

- `RETRIEVAL_DEDUPLICATE=true` keeps the highest ranked row for each exact file hash, page and chunk text. Its source name, document ID and active version stay together. Other files with the same passage remain separate. The bounded pool can return fewer than six distinct hits.
- `RETRIEVAL_RERANK=true` uses up to 32 query terms to reward matches within a chunk and across candidates from its active document version. Scores only affect ordering. The generation threshold still uses raw cosine similarity. Candidate pools use the greater of 60 and the requested result count per branch.
- `RETRIEVAL_GUARD=true` skips generation for weak English lookups asking explicitly for prices or dates when no matching type of evidence appears. The rule applies below .65 best cosine and skips compound questions with common delimiters. Tables without units or unusual expressions can cause false refusals. The rule cannot resolve most forms of missing information.
- `RETRIEVAL_HYBRID=false` optionally adds English full-text results from the same owner and snapshot. It uses a capped lexical bonus with more weight for numeric identifiers. The initial stronger weighting lost G08. Reducing it recovered G08. A controlled integration test retrieves an identifier outside the first 60 vector candidates. Full-text search computes vectors at query time and can scan many chunks. Profile before enabling at scale.

The synthetic and historical questions informed tuning. Validate on new unseen libraries before generalizing. Warm local median retrieval with all four took 126 ms and 113 ms on the local and Neon restores respectively, versus 15 ms and 16 ms with defaults. These measurements use local PostgreSQL and exclude network and generation latency.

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

With the four original PDFs and private generation labels present locally, restore an authorized copy to an isolated database, apply the current schema, set VERSION_TEST_DSN as above and run `python -m evaluation.legacy_pages`. No provider call is made. The check maps current PDF hashes to expected pages and requires a single owner. It now compares all Phase 3 strategies, measuring page coverage separately from admission. A retrieved page may still lack support for a claim.

Both local and Neon snapshots gave 87.50% mean recall on the 12 answerable questions. Exact repetitions occupied 12 of 72 slots. Distinct selection recovered G03 and raised recall to 95.83%. G09 still missed one of two labelled pages. Both snapshots share the same source papers, so they are not independent samples. Verify source attribution and version identity before considering changes to ranking. No real document or user identifier is included in this benchmark.
