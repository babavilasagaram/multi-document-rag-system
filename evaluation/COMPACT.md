# Phase 5.1 compact answers

Production stays on Phase 4. COMPACT_ANSWERS=true selects Phase 5.1 ahead of VERIFIED_ANSWERS. With compact disabled, VERIFIED_ANSWERS=true still selects Phase 5. Both default to false. Restart the API after changing settings. Explicit experimental prompt overrides retain the existing path. No database changes are needed.

The compact prompt asks the model to express paraphrases using document terminology and cite an indirect lookup's linking fact before its value. It sends numbered passages once and requests pairs of source ID and claim. It omits filenames and repeated quotes, so filename-dependent questions may lose context. The server checks claims against nearby sentences or a heading and table row, validates numeric units and negation, and labels comparisons when the source heading matches the named subject. A narrow English rule checks explicit indirect management and ownership questions for a shared name and requested field. Malformed or unsupported output causes a full refusal. These lexical checks cannot establish entailment. They may miss swapped relationships, reject paraphrases, or fail on uncommon names and layouts.

## Partial paired run

The 40-question plan combines the original live sample with 20 more cases. The three modes rotate order and share identical synthetic passages. Groq stopped the run at its daily request limit after 47 successful calls and 30,389 reported tokens on openai/gpt-oss-120b. The rankings below use only the first 18 complete triples. Two successful calls on the first indirect question are excluded. The figures are for the new run with the committed Phase 5 table fix. The initial Phase 5 experiment used an earlier verifier.

| Matched outcomes | Phase 4 | Phase 5 | Phase 5.1 |
| --- | ---: | ---: | ---: |
| Exact expected page sets | 14/14 | 14/14 | 14/14 |
| Paraphrase page sets | 2/2 | 2/2 | 2/2 |
| Multi-page page sets | 2/2 | 2/2 | 2/2 |
| Correct refusals | 4/4 | 4/4 | 4/4 |
| Mean literal fact recall | 96.43% | 96.43% | 100% |
| Model calls | 15 | 15 | 15 |
| Reported tokens | 8,285 | 11,895 | 8,560 |
| Median generation seconds on calls | 0.641 | 0.750 | 0.812 |

Three negative questions were blocked by retrieval. The baseline and Phase 5 paraphrased the Sunday procedure in R10c. The literal score penalized both. Full page coverage does not establish answer completeness or correctness. The compact model sometimes supplied the two conflicting figures without explicitly saying they differed. Token use fell 28.0% relative to Phase 5 and rose 3.3% relative to Phase 4. Median generation was slower. No complete indirect triples are available. Keep the feature opt-in.

The local quantity, comparison labeling and indirect checks were refined after launching the run. Offline replay on the matched sample kept the same page, refusal and literal scores. The offline suite also checks 216 controlled cases, 24 paraphrase fixtures and 24 indirect fixtures with deliberately incomplete and mismatched evidence. These fixture outputs are scripted.

## Resume and audit

Use the isolated local pgvector configuration from [the evaluation guide](README.md). Keep checkpoints private. The existing checkpoint lives in the ignored .cache directory on the original workstation. Copy it before resuming. Use the same model, corpus, prompt and retrieval settings. Only run the live command with renewed authorization and an explicit evaluation key.

- Review the matched subset with `python -m evaluation.compare_answers .cache/p51-resume.jsonl --partial`. Add `--replay` to recheck saved responses offline with a dummy key and PYTHON_DOTENV_DISABLED=1.
- Resume with `python -m evaluation.three_way --live --resume --output .cache/p51-resume.jsonl`. For an independent run omit --resume and choose a fresh filename.
- After completion omit --partial and use --replay for uniform verification. The scorer rejects incomplete triples by default and checks that the model and input chunks match.

The runner regenerates fictional evidence and verifies saved inputs before skipping completed pairs. The cumulative ceilings are 120 attempts and 100,000 tokens. Each new provider attempt reserves its maximum before the call. Interrupted attempts remain charged conservatively. The current checkpoint counts 48 attempts and 34,071 tokens including the rejected attempt's reservation. No automatic retries or scheduling. The resume path was exercised separately with mocked replies.
