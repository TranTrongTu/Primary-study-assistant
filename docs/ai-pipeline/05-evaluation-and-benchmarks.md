# 05. Evaluation Framework, Benchmarks & Honest Limits

Rather than shipping an AI pipeline by eyeballing a few prompts, Dolphin maintains four reproducible evaluation harnesses in [`scripts/`](../../scripts/) backed by versioned datasets in [`evals/`](../../evals/). Each harness imports and executes **production code directly** rather than re-implementing simplified copies.

Primary implementation: [`scripts/rag_eval.py`](../../scripts/rag_eval.py), [`scripts/refusal_ablation.py`](../../scripts/refusal_ablation.py), [`scripts/generation_eval.py`](../../scripts/generation_eval.py), [`scripts/ocr_eval.py`](../../scripts/ocr_eval.py).

## Summary of All Evaluation Harnesses

| Harness | Dataset | Production Code Under Test | Primary Metrics | Status |
|---|---|---|---|---|
| **Retrieval Eval** | 10 Vietnamese lessons (40 chunks), 32 questions (paraphrase, keyword, no-diacritics) | `smart_splitter`, `bge-m3`, `vector_search`, `keyword_search`, `RRF`, optional `rewrite_prompt` | `hit@1`, `hit@3`, `hit@5`, `MRR` | Published (directional) |
| **Refusal Ablation** | 78 questions (40 unanswerable, 38 answerable) | `ANSWER_GENERATION_BASE_PROMPT` (with vs. without `CHECK_MATERIAL_RULES`) | Refusal rate, false-refusal rate, paired sign test | Published (single small model) |
| **End-to-End Generation** | 14 lessons, 111 questions (6 categories x 3 child/normal/no-diacritics styles) | Full `create_llm_response` service via instrumentation | `context_hit`, `key_fact_recall`, LLM-judge verdict | **Scores withheld** (judge uncalibrated) |
| **Multimodal OCR & Pictures** | 6 lessons x 2 variants (~10,171 chars each) + 8 drawn diagram pages | `read_scanned_page`, `local_ocr.read_text`, `describe_pictures` | CER (full & diacritic-ignored), word confidence, manual value check | Published (synthetic pages) |

---

## 1. Retrieval Evaluation (`scripts/rag_eval.py`)

**Label design:** Every question specifies an exact `evidence` substring from the source lesson. A retrieved chunk counts as relevant if it contains that phrase — keeping ground-truth labels valid even when `chunk_size` or `chunk_overlap` changes.

### Iteration 1: Fixing Keyword Search (Raw Queries, No Rewrite)
The initial baseline revealed that hybrid search barely beat vector search (`hit@5 = 0.84`), and unaccented Vietnamese failed more than half the time (`0.56`). Root-cause analysis traced this to plain trigram distance (`<->`) comparing short queries against full 500-character chunks. Switching to strict word similarity (`<<<->`) on `unaccent()`-ed text produced immediate gains:

| Method | hit@1 (Before -> After) | hit@5 (Before -> After) | MRR (Before -> After) | No-Diacritics hit@5 (Before -> After) |
|---|---|---|---|---|
| **Vector (`bge-m3`)** | 0.62 -> 0.62 | 0.84 -> 0.84 | 0.73 -> 0.73 | 0.44 -> 0.44 |
| **Keyword (`pg_trgm`)** | 0.41 -> **0.69** | 0.78 -> **0.94** | 0.55 -> **0.79** | 0.44 -> **0.89** |
| **Hybrid (RRF, k=60)** | 0.66 -> **0.75** | 0.84 -> **0.91** | 0.74 -> **0.82** | 0.56 -> **0.67** |

### Iteration 2: Matching Production (`--rewrite` Enabled)
Because the live chat always runs `rewrite_prompt` before retrieval, running `rag_eval --rewrite` revealed the true production behavior ([`RESULTS_REWRITE.md`](../../evals/retrieval/RESULTS_REWRITE.md)):

| Method (with `--rewrite`) | hit@1 | hit@3 | hit@5 | MRR | No-Diacritics hit@5 |
|---|---|---|---|---|---|
| **Vector** | 0.88 | 1.00 | 1.00 | 0.94 | 1.00 |
| **Keyword** | 0.50 | 0.84 | 0.91 | 0.67 | 0.78 |
| **Hybrid (RRF)** | 0.75 | 0.97 | **1.00** | **0.86** | **1.00** |

**Key diagnostic finding:** Query rewriting restored diacritics (`0.67 -> 1.00` on no-diacritics), making vector search jump from `0.62 -> 0.88` hit@1. However, rewriting also lengthened queries and occasionally hallucinated extra terms (e.g., adding `"Ngữ văn lớp 8"` and `"Lý Thái Tổ"` to a generic question), which degraded keyword `hit@1` from `0.69 -> 0.50`. **Lesson:** evaluation must mirror production pipelines, and component-level metrics expose trade-offs hidden by aggregate `hit@5`.

```sh
python -m scripts.rag_eval             # raw query baseline
python -m scripts.rag_eval --rewrite   # production pipeline with LLM query rewrite (cached)
```

---

## 2. Refusal Ablation Evaluation (`scripts/refusal_ablation.py`)

Measured the exact effect of adding `CHECK_MATERIAL_RULES` to `ANSWER_GENERATION_BASE_PROMPT` on 78 questions (the prompt was frozen before the 78 evaluation questions were authored):

| Metric | Before (`CHECK_MATERIAL_RULES` off) | After (`CHECK_MATERIAL_RULES` on) |
|---|---|---|
| Plainly states material lacks answer (all 40 unanswerable) | 10/40 (25.0%) | **35/40 (87.5%)** |
| — Missing detail from a story (20) | 6/20 | **16/20** |
| — Theory / maths data / English (20) | 4/20 | **19/20** |
| **False refusals** on answerable questions (38) | 0/38 (0.0%) | **0/38 (0.0%)** |

- **Statistical check (Paired Sign Test):** Across all 78 paired items, **25 improved and 0 regressed** ($p \approx 2 \times 0.5^{25} < 0.001$).
- **Two-sided measurement:** Measuring false refusals alongside refusal recall ensures the prompt did not trivially achieve high refusal by becoming overly cautious.

```sh
python -m scripts.refusal_ablation
```

---

## 3. End-to-End Generation Eval & Judge Calibration (`scripts/generation_eval.py`)

Evaluates 111 questions across 14 lessons covering 6 categories (`fact_lookup`, `theory`, `apply`, `synthesis`, `unanswerable`, `false_premise`) and 3 styles (`normal`, child-like `"cô ơi..."`, and `no_diacritics`).

### Harness Engineering Highlights
- **Zero-copy production instrumentation:** Wraps `rewrite_prompt` and `chunks_formatter` to capture the exact rewritten query and retrieved context seen by `create_llm_response`, attributing every failure cleanly to either `retrieval_miss` or `generation`.
- **Dual scoring:** Combines deterministic rules (Unicode NFC word-boundary `key_fact_recall` so `"5"` never falsely matches `"15"`, plus `context_hit`) with structured LLM-as-a-Judge verdicts (`JudgeVerdict` via any OpenAI-compatible judge configured in `evals/.env`).
- **Smart cache invalidation & cost guards:** Caches answers by `hash(pipeline_version, question, grade)` — where `pipeline_version` hashes models, chunk params, prompts, and corpus — so changing the judge reuses cached answers. Enforces hard request limits via `llm_retry.before_request = budget.spend` (`--max-calls`), quota stops, and early abort after 3 consecutive failures.

### Why Answer Quality Scores Are Intentionally Withheld
Before trusting the LLM judge, a 20-answer stratified review sample was audited against human-reviewed labels:
- **Overall success agreement:** **70%** (Cohen's $\kappa = 0.40$)
- **Hallucination agreement:** **85%** (Cohen's $\kappa = 0.32$)
- Error inspection showed the judge penalized valid Socratic hints as `"partial"`, passed two genuinely wrong answers, and missed two fabricated paragraph references.

> **Engineering Decision:** Dolphin deliberately **refuses to publish answer-accuracy numbers** until the judge is calibrated against blind human labels and deterministic consistency checks. Publishing an uncalibrated judge score would be misleading.

```sh
python -m scripts.generation_eval --max-calls 100
python -m scripts.generation_eval --review-sample 20
python -m scripts.generation_eval --agreement
```

---

## 4. Multimodal OCR & Picture Evaluation (`scripts/ocr_eval.py`)

Six Vietnamese lessons (~10,171 characters total) were rendered both as clean pages and degraded "phone-photo" pages (70% scale, 2-degree tilt, blur, noise, uneven lighting, JPEG quality 45) and scored with Character Error Rate (Levenshtein edit distance / reference length):

| OCR Engine | Clean CER | Photo-like CER | Photo CER (ignoring tone marks) | Mean Confidence |
|---|---|---|---|---|
| **Gemini (`gemini-3.1-flash-lite`)** | **0.03%** | **0.08%** | 0.08% | — |
| **Tesseract 5 raw (`vie+eng`)** | 1.37% | 57.34% | — | High (misleading — skipped dark lines) |
| **Tesseract 5 + `even_lighting()`** | 1.71% | **6.27%** | 2.85% | 95–96 (clean) / 91–93 (photo) |

**Three concrete engineering findings from this eval:**
1. **Confidence alone cannot catch skipped lines:** Raw Tesseract skipped most shadowed lines on photo-like pages (`57.34%` CER) while reporting high mean confidence on the few bright words it did read. Gaussian background subtraction (`even_lighting`) recovered those lines (`57.34% -> 6.27%`) and created a clean confidence separation (`95–96` vs. `91–93`), motivating `OCR_MIN_CONFIDENCE = 94` for hybrid fallback.
2. **Always inspect error diffs before trusting metrics:** An early run on maths pages showed `10%` CER — reading the diff revealed nearly all "errors" were `$...$` and `\times` LaTeX markup explicitly requested by `PAGE_PROMPT`, not misread characters. The scorer now strips LaTeX markup before computing CER.
3. **Pictures & charts spot check:** On 8 drawn test pages (bar chart, table, shapes, object counting, food chain, clocks, stars, ruler), Gemini read exact values correctly on **7/8** pages (reading a ruler as 10 instead of 11).

```sh
python -m scripts.ocr_eval --max-calls 12
python -m scripts.ocr_eval --engine tesseract
```

---

## 5. Honest Limitations

Every evaluation above has explicit boundaries that must be kept in mind:
- **Small datasets & no held-out split:** Retrieval has 32 questions (1 question = 3.1 percentage points) and the keyword variant was selected on the same set — treat numbers as directional rather than precise generalization scores.
- **Model mismatch on refusal eval:** Refusal ablation ran on `gemini-3.1-flash-lite` with ground-truth lessons injected directly (no retrieval noise), not yet re-measured on the primary `gemini-3.8-flash` model.
- **Synthetic OCR inputs:** Pages were computer-rendered printed fonts, not real smartphone photos of physical textbooks, handwriting, or complex multi-column tables.
- **Prompt injection not red-teamed:** Indirect prompt injection embedded in uploaded files has not been systematically benchmarked.
