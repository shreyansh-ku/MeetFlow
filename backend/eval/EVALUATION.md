# MeetFlow Live Evaluation

- **Model:** `openai/gpt-oss-120b`
- **Embedding model:** `all-MiniLM-L6-v2`
- **Minimum similarity:** 0.25
- **Generated:** 2026-11-26T07:09:06.973857+00:00
- **Runs:** 3
- **Synthetic transcripts per run:** 16
- **Groq API requests:** 125

## Metrics

| Run | Actions P | Actions R | Actions F1 | Decisions P | Decisions R | Owner accuracy | Due-date accuracy | Null-date preservation | Null-date hallucination |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 50.0% | 100.0% | 66.7% | 100.0% | 94.1% | 100.0% | 100.0% | 100.0% | 0.0% |
| 2 | 50.0% | 100.0% | 66.7% | 100.0% | 94.1% | 100.0% | 100.0% | 100.0% | 0.0% |
| 3 | 44.4% | 100.0% | 61.5% | 100.0% | 94.1% | 100.0% | 100.0% | 100.0% | 0.0% |

Action matching: normalized owner AND (normalized title similarity >= 0.80 OR normalized source quote matches).
Decision matching: normalized title similarity >= 0.72 OR normalized source quote matches.
Field accuracy is calculated on one-to-one title/quote matches, independently of owner.

## Conflict classification

### Run 1 confusion matrix (expected rows, predicted columns)

| Expected \ Predicted | consistent | contradicts | supersedes | unrelated | not retrieved |
|---|---:|---:|---:|---:|---:|
| consistent | 2 | 0 | 0 | 0 | 0 |
| contradicts | 0 | 1 | 0 | 0 | 0 |
| supersedes | 0 | 0 | 2 | 0 | 0 |
| unrelated | 0 | 0 | 0 | 0 | 0 |

| Class | Precision | Recall |
|---|---:|---:|
| consistent | 100.0% | 100.0% |
| contradicts | 100.0% | 100.0% |
| supersedes | 100.0% | 100.0% |
| unrelated | N/A | N/A |

Embedding retrieval hit rate: 5/5 (100.0%).
Token-overlap baseline hit rate: 4/5 (80.0%).
Negative-pair outcome (not retrieved or classified unrelated): 3/3 (100.0%).
Strict no-candidate exclusion: embedding 1/1 (100.0%); token overlap 1/1 (100.0%).
Retrieval hit-rate denominators include only consistent, contradicts, and supersedes pairs; unrelated/no-candidate pairs are evaluated separately.
An unrelated pair that was not retrieved is a correct negative outcome, not a classification false negative.
Three-meeting supersession fixture: applied.

### Run 2 confusion matrix (expected rows, predicted columns)

| Expected \ Predicted | consistent | contradicts | supersedes | unrelated | not retrieved |
|---|---:|---:|---:|---:|---:|
| consistent | 2 | 0 | 0 | 0 | 0 |
| contradicts | 0 | 0 | 0 | 0 | 1 |
| supersedes | 0 | 1 | 0 | 0 | 1 |
| unrelated | 0 | 0 | 0 | 0 | 0 |

| Class | Precision | Recall |
|---|---:|---:|
| consistent | 100.0% | 100.0% |
| contradicts | 0.0% | 0.0% |
| supersedes | N/A | 0.0% |
| unrelated | N/A | N/A |

Embedding retrieval hit rate: 3/5 (60.0%).
Token-overlap baseline hit rate: 3/5 (60.0%).
Negative-pair outcome (not retrieved or classified unrelated): 2/3 (66.7%).
Strict no-candidate exclusion: embedding 1/2 (50.0%); token overlap 1/2 (50.0%).
Retrieval hit-rate denominators include only consistent, contradicts, and supersedes pairs; unrelated/no-candidate pairs are evaluated separately.
An unrelated pair that was not retrieved is a correct negative outcome, not a classification false negative.
Three-meeting supersession fixture: not applied.

### Run 3 confusion matrix (expected rows, predicted columns)

| Expected \ Predicted | consistent | contradicts | supersedes | unrelated | not retrieved |
|---|---:|---:|---:|---:|---:|
| consistent | 2 | 0 | 0 | 0 | 0 |
| contradicts | 0 | 1 | 0 | 0 | 0 |
| supersedes | 0 | 2 | 0 | 0 | 0 |
| unrelated | 0 | 0 | 0 | 0 | 0 |

| Class | Precision | Recall |
|---|---:|---:|
| consistent | 100.0% | 100.0% |
| contradicts | 33.3% | 100.0% |
| supersedes | N/A | 0.0% |
| unrelated | N/A | N/A |

Embedding retrieval hit rate: 5/5 (100.0%).
Token-overlap baseline hit rate: 4/5 (80.0%).
Negative-pair outcome (not retrieved or classified unrelated): 3/3 (100.0%).
Strict no-candidate exclusion: embedding 1/1 (100.0%); token overlap 1/1 (100.0%).
Retrieval hit-rate denominators include only consistent, contradicts, and supersedes pairs; unrelated/no-candidate pairs are evaluated separately.
An unrelated pair that was not retrieved is a correct negative outcome, not a classification false negative.
Three-meeting supersession fixture: applied.

## Three worst failures

1. **conflict_classification_mismatch** — run 2, meeting `commerce-charging-postgres`: Free until year end (Anita) vs charging 499 rupees per month from December (Vikram): expected contradicts, predicted not_retrieved.
   Quote: > Earlier: Anita: We will keep the product free until year end.
   > Later: Vikram: Starting in December, we will charge 499 rupees per month.

2. **conflict_classification_mismatch** — run 2, meeting `passkeys-replace-sms`: SMS MFA for all employees vs passkeys replace SMS MFA: expected supersedes, predicted not_retrieved.
   Quote: > Earlier: Sara: All employees must use SMS MFA for every sign-in.
   > Later: Sara: Passkeys replace SMS MFA for every employee. Starting now, sign-in requires passkeys.

3. **conflict_classification_mismatch** — run 3, meeting `passkeys-replace-sms`: SMS MFA for all employees vs passkeys replace SMS MFA: expected supersedes, predicted contradicts.
   Quote: > Earlier: Sara: All employees must use SMS MFA for every sign-in.
   > Later: Sara: Passkeys replace SMS MFA for every employee. Starting now, sign-in requires passkeys.

## Limitations

- This is a small synthetic dataset; it does not estimate production accuracy.
- Results are sensitive to model variance; additional runs are needed for stability.
- Matching is string/quote based and may mis-score valid paraphrases.
- Retrieval metrics use only the labelled pairs and the configured similarity threshold.
- Results measure this dataset and model response only; no broader quality claim is implied.
