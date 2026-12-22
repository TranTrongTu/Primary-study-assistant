# Evaluation

What was measured, how, and what the numbers do not show. The short version is in the [README](../README.md#results).

## Retrieval: does the right passage reach the model?

32 labelled questions over 10 Vietnamese lessons, run through the production search code. The first run showed that keyword search was weak, especially for questions typed without diacritics, which is how many pupils type. Switching to strict word similarity on `unaccent()`-ed text changed this:

| Method | hit@1 before → after | hit@5 before → after | MRR before → after |
|---|---|---|---|
| keyword | 0.41 → 0.69 | 0.78 → 0.94 | 0.55 → 0.79 |
| hybrid (RRF) | 0.66 → 0.75 | 0.84 → 0.91 | 0.74 → 0.82 |

These rows search the question as typed. The chat first rewrites it with an LLM, which also puts missing tone marks back. With that step:

| Method | hit@1 | hit@5 | MRR |
|---|---|---|---|
| vector | 0.88 | 1.00 | 0.94 |
| keyword | 0.50 | 0.91 | 0.67 |
| hybrid (RRF) | 0.75 | 1.00 | 0.86 |

The set is small (one question is 3 percentage points) and has no held-out part, so read the numbers as direction. Method, results and known weaknesses: [evals/retrieval](../evals/retrieval/README.md).

```sh
python -m scripts.rag_eval             # needs the database and the embedding API key
python -m scripts.rag_eval --rewrite   # also one Gemini request per question, cached
```

## Generation: is the answer right and honest?

`scripts/generation_eval.py` sends 111 questions about 14 lessons through the real chat service (query rewriting, retrieval, prompt, model). Besides ordinary questions the set has traps: questions the lesson **cannot answer** (the assistant should say so, not invent) and questions built on a **false premise** (it should correct it). Questions come in normal, child-like and no-diacritics styles.

- The retrieved context is recorded, so a wrong answer is attributed to retrieval or to generation.
- Answers are scored by rules (key facts, evidence in context) and by an LLM judge returning structured output. The judge can be any OpenAI-compatible endpoint, configured in `evals/.env`.
- Cost is bounded: answers and verdicts are cached, `--max-calls` is a hard limit on requests, and the run stops on a spent quota or repeated failures.

**No answer scores are published yet, because the judge did not hold up.** On a sample of 20 answers, labels proposed by a second LLM and then reviewed by the author agreed with the judge on success in 70% of cases (Cohen's kappa 0.40) and on hallucination in 85% (kappa 0.32). The judge marked clear hints as incomplete, passed two answers that should have failed and missed two wrong paragraph references. The labels were not assigned blind and the sample is small, so this is a screening check, not a validation.

```sh
python -m scripts.generation_eval --max-calls 100
python -m scripts.generation_eval --review-sample 20    # export answers for human labels
python -m scripts.generation_eval --agreement           # judge against those labels
```

## Refusal: does the chat admit that the material has no answer?

The chat often answered a question about something the lesson never says with "can you find it in the text?". A section of the prompt now makes it check the material first.

| | Before | After |
|---|---|---|
| Says plainly that the material does not have it | 10/40 | 35/40 |
| False refusals on answerable questions | 0/38 | 0/38 |

One run with `gemini-3.1-flash-lite`, graded by an LLM without the prompt names; the right lesson was given directly, so retrieval is not part of it. Method and limits: [evals/generation/REFUSAL.md](../evals/generation/REFUSAL.md).

## Scanned pages: is the text read correctly?

Each of 6 lessons is drawn as a page, once clean and once made to look like a quick phone photo (smaller, tilted, unevenly lit, blurred, noisy), and read by the same code that reads a scanned PDF. Character error rate with `gemini-3.1-flash-lite`: **0.03%** on clean pages and **0.08%** on photo-like ones (about 10,000 characters each).

The pages are printed text drawn by the computer, an easy case: photos of real books, handwriting and tables are not measured. A first run with another model scored 10% on the maths pages; reading the differences showed it was the LaTeX the prompt asks for, not misread text, so the score now ignores that markup. Results: [evals/ocr](../evals/ocr/RESULTS.md).

```sh
python -m scripts.ocr_eval --max-calls 12
python -m scripts.ocr_eval --engine tesseract   # no AI calls; needs the Dockerfile's programs
```

**Can the server read the pages itself?** Tesseract 5 (Vietnamese) on the same pages:

| Reader | Clean pages | Photo-like pages |
|---|---|---|
| Gemini (`gemini-3.1-flash-lite`) | 0.03% | 0.08% |
| Tesseract | 1.37% | 57.34% |
| Tesseract after evening out the lighting | 1.71% | 6.27% |

On the photo-like pages Tesseract first skipped most lines, while the words it did read had a high mean confidence, so confidence alone could not have caught it. Dividing out the uneven lighting fixed most of it ([evals/ocr](../evals/ocr/RESULTS_TESSERACT.md)). Tesseract is still far less accurate, so the default stays the vision model. `OCR_ENGINE=TESSERACT` reads each page on the server first and asks the model only when the mean word confidence is below `OCR_MIN_CONFIDENCE` (94: clean pages scored 95 to 96, photo-like ones 91 to 93). That threshold comes from 12 drawn pages and needs checking on real photos.

Before chunking, extracted text is cleaned: letters are turned into one Unicode form (NFC), invisible characters and extra spaces are removed, and a header or page number repeated at the top or bottom of most pages is dropped. None of the evaluation lessons changes under this cleaning, so the retrieval results above still hold.

**Pictures.** On 8 pages drawn for the purpose (chart, table, shapes, counting, food chain, clocks, stars, ruler), the values were right on 7, both for scanned pages and for pages with copyable text; a ruler was read as 10 instead of 11. One run, checked by hand against the drawings.

Images are read by Gemini by default. Cloudflare's vision model answers 403 until its license is accepted for the account, and that license excludes people living in the EU.
