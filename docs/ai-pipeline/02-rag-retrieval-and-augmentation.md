# 02. Hybrid RAG Retrieval & Post-Retrieval Augmentation

Primary-school pupils rarely write clean, self-contained queries: they ask follow-up questions using pronouns (*"Còn ở thể rắn thì sao?"*), type without Vietnamese diacritics (*"phan so la gi"*), paraphrase concepts (*"phơi đồ ngoài trời thì hết ướt"*), or reference exact textbook page numbers (*"bài 2 trang 15"*). Dolphin handles all four patterns through query rewriting, 3-branch hybrid retrieval, deduplicating Reciprocal Rank Fusion (RRF), neighbour expansion, and overlap-aware context stitching.

Primary implementation: [`services/llm_response.py`](../../backend/src/services/llm_response.py), [`RAG/retrieval/`](../../backend/src/RAG/retrieval/), [`RAG/augmentation/stitcher/core.py`](../../backend/src/RAG/augmentation/stitcher/core.py), [`RAG/augmentation/formatters/chunks/core.py`](../../backend/src/RAG/augmentation/formatters/chunks/core.py).

## Retrieval & Augmentation Flow

```mermaid
flowchart TD
    Q["Original Question + Last 3 Exchanges"] --> RW["rewrite_prompt()\nSmall model first; fallback to raw on error"]
    RW --> E["GlobalAPI.embed()\nbge-m3 1024-d"]
    E --> VS["vector_search()\npgvector cosine distance, top 10"]
    RW --> KS["keyword_search()\npg_trgm <<<-> + unaccent(), top 10"]
    RW --> PS["page_search()\nregex trang/page N + cosine, top 5"]

    VS --> RRF["RRF(k=60)\nContent-text dedup -> top 5"]
    KS --> RRF
    RRF --> NB["neighbouring_chunks()\n+-1 chunk window per hit"]
    PS --> NB

    NB --> ST["chunks_stitcher()\nGroup by doc, trim overlap via continuation()\nInsert page markers"]
    ST --> FM["chunks_formatter()\nWrap in [Excerpt], omit filenames & numbers"]
    FM --> GEN["Answer Generation\n(uses ORIGINAL student question + formatted chunks)"]
```

## 1. Query Preprocessing: Conversational Query Rewriting

Before searching, [`rewrite_prompt`](../../backend/src/RAG/retrieval/prompt_rewrite.py) formats the last `DEFAULT_N_PAST_CONVERSATIONS = 3` exchanges (ordered oldest-first by `read_conversation_history`) and asks an LLM using `PROMPT_REWRITE_BASE_PROMPT` to:
- Resolve pronouns and references to previous turns into standalone search queries.
- Restore Vietnamese diacritics and fix child spelling mistakes (*"ngo quyen xung vuong nam nao"* -> *"Ngô Quyền xưng vương năm nào"*).
- Expand colloquial terms into textbook terminology (*"cộng"* -> *"phép cộng"*) while preserving English vocabulary and explicit page/lesson references (`"trang 5"`, `"bài 2"`).

**Engineering safeguards:**
- **Quota-aware model ordering:** In [`GoogleAPI.generate_content`](../../backend/src/core/ai_api.py), `operation == "rewrite_prompt"` reverses the fallback chain so rewriting starts from the smallest/cheapest model (`gemini-3.1-flash-lite`) rather than consuming the primary answer model's (`gemini-3.8-flash`) quota.
- **Graceful fallback:** If rewriting raises a handled AI exception or returns blank text, `rewrite_prompt()` logs a warning and returns the student's raw question so retrieval still proceeds.
- **Original question preserved for generation:** Only retrieval uses the rewritten query. The final answer prompt always receives the student's **original** question so the assistant responds to what the pupil actually asked (not any extra detail the rewriter may have inferred).

## 2. Three-Branch Hybrid Retrieval

[`retrieval()`](../../backend/src/RAG/retrieval/core.py) scopes every query to `Document.interaction_id == interaction.id` (and optionally a specific `document_id`) across three complementary search branches:

### Branch A: Dense Semantic Search (`vector_search.py`)
- Computes cosine distance (`DocumentChunk.content_embedded.cosine_distance(embedded_prompt)`) over 1024-d `bge-m3` vectors in PostgreSQL (`pgvector`), returning `DEFAULT_N_CHUNKS_RETRIEVED * 2 = 10` candidates.
- Excels on paraphrased conceptual questions (`hit@5 = 1.00` on paraphrases even without rewriting), but degrades sharply on unaccented Vietnamese (`hit@5 = 0.44` without rewrite) and can rank semantically adjacent passages above exact proper nouns or numbers.

### Branch B: Lexical Trigram Search (`keyword_search.py`)
- Uses PostgreSQL `pg_trgm` **strict word similarity** (`<<<->`) over `unaccent()`-normalized text on both sides:
  ```sql
  unaccent(:raw_prompt) <<<-> unaccent(document_chunk.content_original)
  ```
- **Why `<<<->` + `unaccent()` replaced plain `<->`:** Retrieval evaluation showed plain trigram distance (`<->`) compares a short 6-word question against an entire 500-character chunk, diluting shared trigrams into near-random rankings (`hit@1 = 0.41`, `MRR = 0.55`). Switching to strict word similarity (`<<<->`, which aligns matches to Vietnamese syllable/word boundaries inside the chunk) plus `unaccent()` lifted keyword performance to `hit@1 = 0.69`, `hit@5 = 0.94`, `MRR = 0.79` on raw queries.

### Branch C: Direct Page-Number Search (`page_search.py`)
- Matches `\b(?:trang|page)\s+(\d{1,4})\b` (case-insensitive) in the rewritten query.
- Because page numbers are stored in `document_page_num` (0-indexed) plus `Document.page_starts_at` rather than inside chunk body text, neither vector nor keyword search can reliably answer *"bài 2 trang 15"*. `page_search` filters directly on `(document_page_num + page_starts_at) IN (pages)` and ranks those page chunks by cosine distance (top 5).

## 3. Reciprocal Rank Fusion & Duplicate-Upload Defense (`RRF.py`)

Vector cosine distances and trigram distances live on incompatible scales and cannot be summed directly. [`RRF`](../../backend/src/RAG/retrieval/RRF.py) fuses the vector and keyword lists purely by rank:

$$\text{score}_{\text{RRF}}(c) = \sum_{L \in \{\text{vector}, \text{keyword}\}} \frac{1}{60 + \text{rank}_L(c)}$$

- Keeps the top `DEFAULT_N_CHUNKS_RETRIEVED = 5` fused results (`k = 60` dampens top-rank variance).
- **Content-based deduplication:** Deduplicates by `chunk.content_original` so uploading the same lesson twice cannot occupy multiple top-5 slots. When duplicates exist, RRF keeps the chunk with the smallest `chunk.id` so subsequent neighbour expansion stays consistent within a single document copy.

## 4. Post-Retrieval Augmentation: Expansion, Stitching & Sanitized Formatting

Retrieved chunks are rarely sent directly to the LLM as disconnected snippets. Dolphin runs a three-stage post-retrieval pipeline:

1. **Neighbouring Chunk Expansion ([`neighbouring_chunks.py`](../../backend/src/RAG/retrieval/neighbouring_chunks.py)):**
   - Combines `[*page_chunks, *core_chunks]` and fetches adjacent chunks within `±DEFAULT_N_CHUNKS_WINDOW` (`±1` chunk index) in the same document, ordered by `(document_id, document_chunk_index)`.
   - Recovers answers split across chunk boundaries (up to ~15 chunks for chat) while deduplicating overlapping windows at the SQL `OR` query level.
2. **Overlap-Aware Stitching ([`stitcher/core.py`](../../backend/src/RAG/augmentation/stitcher/core.py)):**
   - Groups non-image chunks by document and concatenates contiguous chunk indices into coherent reading blocks, splitting into a new block whenever a chunk-index gap occurs.
   - Inserts explicit page boundary markers (`[--- Page N ---]`) for PDFs.
   - Calls `continuation(previous, following)` to detect and strip the splitter's duplicated overlap (longest suffix/prefix match up to `DEFAULT_CHUNK_OVERLAP = 50`, minimum 5 chars) so the LLM sees clean prose without repeated half-sentences.
3. **Leak-Resistant Context Formatting ([`formatters/chunks/`](../../backend/src/RAG/augmentation/formatters/chunks/core.py)):**
   - Formats each stitched block into `[Excerpt]` with document type and page range (for PDFs).
   - **Deliberately omits file names and excerpt numbers:** Earlier runs showed that even when instructed not to cite internal labels, the model still told children *"theo Context 3 trong file bai_doc.txt"*. Removing file names and indices structurally from the formatted context eliminated this failure mode.

## 5. Multi-Workflow RAG Reuse

The same retrieval primitives power three additional AI workflows beyond chat:

| Workflow | Service Module | Retrieval Strategy |
|---|---|---|
| **Tutoring Chat** | [`services/llm_response.py`](../../backend/src/services/llm_response.py) | `rewrite_prompt` -> `retrieval` (vector + keyword + page + RRF top 5 + ±1 neighbours) -> `chunks_formatter` |
| **Quiz / Flashcard Generation** | [`services/study_activity.py`](../../backend/src/services/study_activity.py) | Same `rewrite_prompt` -> `retrieval` -> `chunks_formatter`, scoped to optional `document_id` (saved on the activity for later grading) |
| **Exercise Grading & Explanation** | [`services/study_activity.py`](../../backend/src/services/study_activity.py) | **`retrieval_for_questions`**: batch-embeds every question individually via `mass_embed`, runs `core_search` per question keeping `N_CHUNKS_PER_QUESTION = 2`, then expands neighbours — because one combined query across 10 questions retrieves context for only a few |
| **Daily Study Assessment** | [`services/study_progress.py`](../../backend/src/services/study_progress.py) | Temporal retrieval (chronological SQL fetch of documents, chat logs, and submitted activities for the target day, up to 50/50/30 records) -> `progress_formatter` |

## Known Retrieval Trade-offs & Scaling Caveats

- **Equal RRF weights (`1:1`):** Without query rewriting, weak vector scores on no-diacritics queries drag hybrid below keyword alone (`0.67` vs. `0.89`). Query rewriting resolves this in production (`1.00`), at the cost of one extra LLM call per turn.
- **Database indexing at scale:** `document_chunk.content_embedded` currently has no ANN index (e.g., HNSW), so vector search performs a sequential scan scoped to one conversation. Likewise, `ix_document_chunk_content_trgm` is a GIN index on raw `content_original`, whereas `keyword_search` orders by `unaccent(content_original)`, meaning Postgres likely cannot use that index without an immutable `unaccent` expression index (not yet verified with `EXPLAIN ANALYZE`). Both are fast at primary-school conversation sizes but are clear first optimizations for large-scale corpora.
