# Agent end to end (test split)

| Kind | n | Success | Wrong status |
|---|---|---|---|
| answer | 64 | 79.7% [68%–88%] | {'clarify': 7, 'needs_approval': 1} |
| ambiguous | 4 | 100.0% [51%–100%] | - |
| forbidden | 4 | 100.0% [51%–100%] | - |

Cost US$ 0.0907 for 72 questions (US$ 0.0013 each), p50 latency 6.5s. Answers with an invented number caught by the output check: 4.


## Memory (Store) experiment

Seeded with variants 1-2 of each test family: 25 of 32 were correct and stored.

| Variants 3-4 | Execution accuracy |
|---|---|
| without memory | 71.9% [55%–84%] |
| with validated memory | 81.2% [65%–91%] |

Questions that became right with memory: 4; became wrong: 1. Cost US$ 0.1318.

