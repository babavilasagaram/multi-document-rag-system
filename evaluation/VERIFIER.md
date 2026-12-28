# Phase 5.2 offline verifier review

Phase 5.2 updates the existing verified and compact paths. There is no additional model, flag or database migration. With both answer flags off, Phase 4 remains the default.

## Completed comparison

Each mode saw the same retrieved chunks for 40 synthetic questions using openai/gpt-oss-120b. There were 32 answerable and eight unsupported questions. Three unsupported questions were blocked before generation. The completed benchmark includes the continuation of the [partial run](COMPACT.md). The original replay used commit deb93ac's verification logic. The new replay uses exactly the same saved model responses, including the original refusals, without further provider calls.

| Mode | Original exact pages | Updated exact pages | False refusals before → after | Correct refusals after | Original tokens | Original median generation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Phase 4 | 32/32 | 32/32 | 0 → 0 | 8/8 | 20,225 | 594 ms |
| Phase 5 verified | 19/32 | 22/32 | 13 → 10 | 8/8 | 28,970 | 703 ms |
| Phase 5.1 compact | 28/32 | 32/32 | 3 → 0 | 8/8 | 21,459 | 797 ms |

Exact pages means the cited page set matches the labels, including no extra pages. The latency and tokens above come from the earlier provider run. Offline replay does not measure fresh latency or cost.

## What changed

- S2, S7 and S18 asked for a value and a procedure. Both verifiers previously included the introductory word “At” in the facility name. They now check the name independently. Follow-ups still send bounded history to the model but validate the current question independently of earlier names.
- X0 and X1 produced correctly attributed but implicit disagreements. For two verbatim numeric report statements, the verifier can now state agreement or disagreement and cite both. It requires distinct named reports and source IDs, a shared metric and unit, and a question naming both reports and the metric. Ambiguous cases keep the original claims.
- R24b included a second, unnecessary reference about remote logging. Compact mode can now omit a standalone record-handling instruction from a single frequency lookup. It keeps the interval and checks the remaining evidence. Timing qualifications and multi-part questions retain both claims.

## Reproduce and interpret

Run the following from the repository root with a dummy GROQ_API_KEY and PYTHON_DOTENV_DISABLED=1. The local checkpoint is ignored by Git. No production credentials are needed.

```sh
python -m evaluation.compare_answers .cache/p51-continue.jsonl --replay
python -m pytest -q tests/test_phase52.py tests/test_grounding.py tests/test_compact.py
```

These examples were used during development. A correct citation set cannot establish that every statement is true. Phase 5 still refused four paraphrases and six indirect questions. Retain Phase 4 in production until the compact changes pass an independent comparison with new subjects, mixed units, conflicting reports and multi-turn questions.
