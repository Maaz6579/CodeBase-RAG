# Phase 2 evaluation

`questions.json` contains 15 questions covering exact symbols, paraphrases, multi-file relationships, fallback behavior, security, and insufficient evidence. Run retrieval against a known fixture repository and serialize one result per question with `retrieved_paths`, `latency_ms`, and citations:

```json
{"question":"...","expected_paths":["auth.py"],"retrieved_paths":["auth.py"],"latency_ms":12.4}
```

Then calculate `recall_at_k`, MRR, and citation line validity with `metrics.py`. Faithfulness is intentionally a manual rubric: two reviewers independently label each answer as fully supported, partially supported, or unsupported, checking every repository claim against the cited lines; report agreement and disagreements with the result artifact. Do not publish metrics until the fixture has actually been indexed and the evaluation has been run.
