# 04. Post-Processing, Structured Output & Client Rendering

Raw LLM output is treated as untrusted, noisy data. Dolphin applies three distinct post-processing layers: provider-aware structured JSON enforcement, backend semantic cross-validation with bounded retries, and frontend rendering/speech normalization tailored for Vietnamese primary-school content.

Primary implementation: [`core/openai_compatible.py`](../../backend/src/core/openai_compatible.py), [`services/study_activity.py`](../../backend/src/services/study_activity.py), [`models_schema/activity/llm_return_json_schema.py`](../../backend/src/models_schema/activity/llm_return_json_schema.py), [`frontend/src/utils/formatContent.js`](../../frontend/src/utils/formatContent.js), [`frontend/src/utils/speech.js`](../../frontend/src/utils/speech.js), [`frontend/src/components/SmartContent.jsx`](../../frontend/src/components/SmartContent.jsx).

## Post-Processing Flow

```mermaid
flowchart LR
    LLM["Raw LLM Output"] --> TYPE{"Task Type"}
    TYPE -->|"Chat"| C1["Non-empty check -> Save DB"] --> FE1["SmartContent.jsx\nformatAIContent (KaTeX)\n+ Block <img>"]
    FE1 --> TTS["speech.js\ntoSpeakableText -> Sentence-split TTS"]
    TYPE -->|"Quiz / Flashcard / Gap-Fill"| J1["Pydantic JSON Validate\n+ Check $!BLANK!$ & $!CANCEL!$ tokens\n(up to 3 retries)"] --> DB1[("Save Activity & Items")]
    TYPE -->|"Grading (MCQ / Open-Ended)"| J2["json.loads + Cross-Validation\n(verify every ID & 0 <= score <= max)\n(up to 3 retries)"] --> DB2[("Save Grades & Explanations")]
    TYPE -->|"Document Analysis"| J3["Pydantic Validate\n(graceful None on failure)"] --> DB3[("Save Summary & Recs")]
```

## 1. Multi-Provider Structured Output Enforcement

Different providers implement JSON schema constraints differently. Dolphin abstracts this behind `response_schema` in `GlobalAPI` and three explicit modes in [`OpenAICompatibleClient`](../../backend/src/core/openai_compatible.py):

| Mode | Wire Format Sent to Provider | Target Providers |
|---|---|---|
| Native Gemini (`GoogleAPI`) | `response_mime_type="application/json"` + `response_schema=Model` | Google Gemini API |
| `json_schema_strict` | `response_format={"type": "json_schema", "json_schema": {"strict": true, "schema": strict_schema(schema)}}` | OpenAI, Anthropic compatible endpoints |
| `json_schema` (default compatible) | Raw Pydantic JSON schema without `strict: true` | Gemini OpenAI-compatible endpoint |
| `json_object` | `response_format={"type": "json_object"}` + schema appended to prompt text | Providers without schema-constrained decoding |

**`strict_schema()` transformation:** Rewrites Pydantic JSON schemas into the portable strict subset: keeps only universal keywords (`type`, `description`, `enum`, `const`, `$ref`), closes every object with `additionalProperties: false`, and places every property into `required`. Dropped constraints (such as `minLength`, `ge`, `le`) are still enforced locally by Pydantic post-validation.

## 2. Backend Validation, Semantic Cross-Validation & Retries

Schema-constrained decoding guarantees syntactic shape, not domain correctness. Dolphin therefore enforces strict post-generation verification across every structured task:

### Study Activity Creation ([`create_study_activity`](../../backend/src/services/study_activity.py))
- Validates raw output via `response_validator.model_validate_json(...)` (enforcing exact 4 MCQ choices and `0 <= correct <= 3` in `MCQItemSchema`).
- **Gap-fill structural invariant (`GapFillItemSchema`):** Verifies every item contains at least one `$!BLANK!$` placeholder and `text.count("$!BLANK!$") == len(corrects)`.
- **Cancellation token handling:** Inspects `name` and `description` against the four guardrail sentinels (`$!SUBJECT!$`, `$!FORMAT!$`, `$!SCOPE!$`, `$!KNOWLEDGE!$`). If multiple conflicting tokens appear, treats it as malformed LLM output (`502`); if one valid token appears, converts it into a clean user-facing `400` error. Rejects empty `activity_items`.
- Retries up to `DEFAULT_N_GENERATION_RETRIES = 3` times on `ValidationError` or `ExceptionLLMError_502`.

### Exercise Grading ([`grade_with_retries`](../../backend/src/services/study_activity.py))
- Explicitly catches `json.JSONDecodeError` (a `ValueError`, not a Pydantic `ValidationError` — previously escaped as an unhandled HTTP `500`), non-dict JSON payloads, and `ValidationError`, retrying up to 3 times.
- **Cross-validation against input (`OpenEndedGradedCrossValidation`, `MCQGradedCrossValidation` in [`llm_return_json_schema.py`](../../backend/src/models_schema/activity/llm_return_json_schema.py)):**
  - Injects the original `grading_input` alongside the LLM's `grading_results`.
  - Verifies **every** submitted question `id` is present in the output (no silently dropped questions).
  - For open-ended questions, verifies `0 <= user_score <= item.max_score` (prevents out-of-bounds or prompt-injected scores).
- For MCQs, scoring is computed **deterministically** in Python when answers are saved; the LLM only generates pedagogical explanations.

### Document Analysis & Vision Post-Processing
- **Document Analysis ([`RAG/chunking/base.py`](../../backend/src/RAG/chunking/base.py)):** Retries `DocumentAnalysisSchema` validation up to 3 times, then wraps the coroutine in `analysis_or_none()` — if analysis fails, the document is still saved and searchable instead of forcing the pupil to re-upload and pay OCR/embedding quota twice.
- **Picture Descriptions ([`RAG/chunking/PDF.py`](../../backend/src/RAG/chunking/PDF.py)):** Strips punctuation/whitespace and converts sentinel `"NONE"` into an empty string so decorative pages add zero noise to chunks.

## 3. Frontend Rendering & Accessibility Post-Processing

LLM outputs reaching the browser go through two specialized client utilities:

### Vietnamese Math & Safe Markdown Rendering ([`formatContent.js`](../../frontend/src/utils/formatContent.js), [`SmartContent.jsx`](../../frontend/src/components/SmartContent.jsx))
1. **Escaped backslash cleanup:** Normalizes accidental double backslashes (`\\` -> `\`) from JSON/LLM output.
2. **Vietnamese-in-KaTeX wrapping:** KaTeX renders raw Vietnamese text inside `$...$` math mode with broken spacing/italicization. `formatAIContent()` scans inline math segments and wraps only Vietnamese words containing diacritics in `\text{...}` while leaving LaTeX commands (`\times`, `\frac`) untouched.
3. **Delimiter standardization:** Converts `\(...\)` -> `$` and `\[...\]` -> `$$` for `remark-math` + `rehype-katex`.
4. **Markdown image blocking:** `SmartContent.jsx` passes `disallowedElements={["img"]}` to `ReactMarkdown`, blocking any model-generated image tag from triggering automatic HTTP requests.

### Speech-Ready Normalization for Primary-School Pupils ([`speech.js`](../../frontend/src/utils/speech.js))
Dolphin uses the browser's native Web Speech API (zero server cost, zero AI quota):
- **`toSpeakableText()`** strips code blocks, Markdown links/images, URLs, and syntax symbols so TTS does not read *"đô la, dấu sao"* aloud, while translating math notation into spoken Vietnamese:
  - `\frac{1}{2}` -> `"1 phần 2"`
  - `\times` / `*` between digits -> `"nhân"`
  - `\div` -> `"chia"`
  - `^{2}` -> `"mũ 2"`
- **`splitSentences()`** breaks responses into individual sentences (preserving decimal numbers like `3.5`) because Chrome's `speechSynthesis` silently truncates utterances longer than ~15 seconds.
- On the STT side (`useSpeechInput.js`), late speech recognition events arriving after a question is already submitted are discarded so stale transcripts do not repopulate the input box.
