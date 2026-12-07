# Admitting that the material has no answer

The chat often answered a question about something the lesson never says with "can you
find it in the text?". `CHECK_MATERIAL_RULES` in the answer prompt makes it say so first.

| States plainly that the material lacks it | Before | After |
|---|---|---|
| All unanswerable questions | 10/40 | 35/40 |
| Details missing from a story | 6/20 | 16/20 |
| Other (theory, maths data, English) | 4/20 | 19/20 |
| False refusals on answerable questions | 0/38 | 0/38 |

25 questions improved and none got worse (paired sign test, p < 0.001).

## How it was measured

- `gemini-3.1-flash-lite`, one run per prompt, `python -m scripts.refusal_ablation`.
- The prompt was tuned on other questions and frozen before these 78 were written.
- Counted as a pass: a statement, not a question, that the material does not say it.
  For general school knowledge the assistant may then still help.

## Limits

- One grader, and it was an LLM, labelling without the prompt names. The two styles
  can still be told apart.
- The questions were written knowing the weakness of the old prompt.
- Each question got the whole right lesson and one unrelated lesson, so retrieval is
  not part of this measurement.
- False refusals were searched by wording, not by reading all 76 answers.
