# Text-to-SQL ablation (test split, execution accuracy, 95% Wilson CI)

64 questions with reference SQL, model `gpt-4.1-mini`.

| Variant | Execution accuracy | Ran without error | Cost (USD) | p50 latency |
|---|---|---|---|---|
| a_zero_shot | 18.8% [11%–30%] | 64/64 | 0.0268 | 2.7s |
| b_schema_rag | 34.4% [24%–47%] | 59/64 | 0.0391 | 3.4s |
| c_rules | 59.4% [47%–71%] | 61/64 | 0.0486 | 3.3s |
| d_fewshot | 78.1% [67%–86%] | 64/64 | 0.0573 | 3.6s |
| e_repair | 78.1% [67%–86%] | 64/64 | 0.0577 | 3.2s |
| f_full | 84.4% [74%–91%] | 64/64 | 0.0824 | 3.3s |

## Accuracy by trap (tag)

| Variant | local_time | exclude_test | money | tpv | chargeback_rate | window |
|---|---|---|---|---|---|---|
| a_zero_shot | 5/48 | 8/60 | 0/20 | 0/16 | 0/4 | 0/4 |
| b_schema_rag | 11/48 | 18/60 | 6/20 | 1/16 | 0/4 | 0/4 |
| c_rules | 27/48 | 34/60 | 17/20 | 10/16 | 3/4 | 0/4 |
| d_fewshot | 36/48 | 46/60 | 17/20 | 11/16 | 4/4 | 1/4 |
| e_repair | 36/48 | 46/60 | 17/20 | 11/16 | 4/4 | 1/4 |
| f_full | 42/48 | 50/60 | 18/20 | 14/16 | 3/4 | 4/4 |
