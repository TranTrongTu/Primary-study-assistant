# 01. Document Ingestion, Multimodal OCR & Text Preprocessing

Retrieval quality is capped by ingestion quality. Primary-school Vietnamese lessons frequently arrive as phone photos of textbooks, watermarked PDF scans, or older PDFs encoded in pre-Unicode Vietnamese fonts (`.VnTime`/TCVN3, `VNI-`). Dolphin routes every uploaded file through validation, multimodal extraction, Vietnamese-aware text normalization, and overlap-preserving chunking before embedding.

Primary implementation: [`services/document.py`](../../backend/src/services/document.py), [`RAG/chunking/PDF.py`](../../backend/src/RAG/chunking/PDF.py), [`RAG/chunking/local_ocr.py`](../../backend/src/RAG/chunking/local_ocr.py), [`RAG/chunking/clean.py`](../../backend/src/RAG/chunking/clean.py), [`RAG/chunking/base.py`](../../backend/src/RAG/chunking/base.py).

## Ingestion Pipeline

```mermaid
flowchart TD
    F["Uploaded File"] --> V["Magic-Byte Verification\n(PDF / JPEG-PNG-WEBP / UTF-8)"]
    V -->|"TEXT"| T1["Decode UTF-8 -> clean_text"]
    V -->|"IMAGE"| I1["Vision LLM caption_image -> clean_text"]
    V -->|"PDF"| P1["Per-page Routing (max 30 pages)"]

    P1 -->|"Text < 50 chars + Image"| S1["Scanned Page Queue (max 10)"]
    P1 -->|"Legacy Font (.Vn / VNI-)"| S1
    P1 -->|"Normal Text + Large Picture"| PIC["Picture Queue (max 5, >= 40k px)"]
    P1 -->|"Normal Text"| TXT["Extracted Page Text"]

    S1 --> R["Render via pdftoppm (max 1600 px)\nFallback: pypdf largest image"]
    PIC --> R
    R -->|"OCR_ENGINE=TESSERACT"| TS["even_lighting -> Tesseract vie+eng\nFallback to VLM if conf < 94"]
    R -->|"OCR_ENGINE=VISION_MODEL"| VLM["Gemini Vision (PAGE_PROMPT)\nBounded by Semaphore(3)"]
    R -->|"Picture pages"| PVLM["Gemini Vision (PICTURE_PROMPT)\nSkip NONE"]

    TXT --> CL["clean_text (NFC, strip invisibles)\n+ drop_repeated_lines (headers/footers)"]
    TS --> CL
    VLM --> CL
    CL --> MRG["Append Picture Descriptions"]
    PVLM --> MRG

    T1 --> CHK["RecursiveCharacterTextSplitter\n(500 chars, 50 overlap)"]
    MRG --> CHK
    CHK --> PRE["Add source info to each chunk\n(file name, page)"]
    PRE --> PAR["gather_or_cancel"]
    PAR --> EMB["Batch Embed (bge-m3, 1024-d, batch 50)"]
    PAR --> ANA["Document Analysis (Structured JSON)\nanalysis_or_none"]

    I1 --> IPRE["One chunk, no splitter\nAdd source info (file name)"]
    IPRE --> IPAR["asyncio.gather"]
    IPAR --> IEMB["Embed single chunk (bge-m3, 1024-d)"]
    IPAR --> IANA["Document Analysis (Structured JSON)\nanalysis_or_none"]

    EMB --> DB[("PostgreSQL")]
    IEMB --> DB
    ANA --> DB
    IANA --> DB
```

## 1. File Verification & Cost/Memory Guardrails

Before any extraction or AI call starts, [`save_document`](../../backend/src/services/document.py) selects an extractor by checking both MIME type and binary file headers (magic bytes), preventing spoofed extensions:

| Format | Extractor | Header Check |
|---|---|---|
| PDF | [`PdfExtractor`](../../backend/src/RAG/chunking/PDF.py) | First 5 bytes equal `b"%PDF-"` |
| Image | [`ImageExtractor`](../../backend/src/RAG/chunking/image.py) | JPEG (`\xff\xd8\xff`), PNG (`\x89PNG\r\n\x1a\n`), or WEBP (`RIFF....WEBP`) |
| Plain Text | [`TextExtractor`](../../backend/src/RAG/chunking/text.py) | First 512 bytes non-empty, no NUL byte (`\x00`), valid UTF-8 |

Hard resource limits enforced before decoding or embedding ([`core/config.py`](../../backend/src/core/config.py)):

| Guardrail | Default | Purpose |
|---|---|---|
| `MAX_UPLOAD_BYTES` | 10 MB | Enforced at ASGI streaming layer ([`body_limit.py`](../../backend/src/core/body_limit.py)) before full body buffering |
| `MAX_PDF_PAGES` | 30 pages | Prevents full textbooks from draining embedding/analysis quota |
| `MAX_OCR_PAGES` | 10 pages | Caps vision/OCR calls per file; charged against per-user AI rate limit |
| `MAX_PICTURE_PAGES` | 5 pages | Caps supplemental picture descriptions on text-bearing pages |
| `MAX_SCAN_PIXELS` | 40,000,000 px | Checked via PDF `/XObject` `/Width * /Height` dictionary **before decoding** to block decompression bombs |
| `MAX_DOCUMENT_CHARS` | 150,000 chars | Caps total extracted text sent to embedding and analysis |

## 2. Multimodal PDF Routing & Legacy Vietnamese Fonts

`PdfExtractor.extract` inspects each page in a worker thread (`asyncio.to_thread`) and handles four real-world Vietnamese textbook failure modes:

1. **Scanned pages with watermarks:** A page is classified as a scan if `len(page_text.strip()) < MIN_PAGE_TEXT_CHARS` (50) **and** it contains an image. Using a 50-character threshold instead of `0` catches scans stamped with strings such as `"Scanned with CamScanner"`.
2. **Pre-Unicode Vietnamese fonts (`.VnTime` / TCVN3 and `VNI-`):** `has_legacy_font()` scans the PDF page's `/Resources -> /Font -> /BaseFont` entries against `r"/(?:[A-Z]{6}\+)?(?:\.Vn|VNI-)"`. These fonts map Vietnamese characters onto Latin-1 codepoints (extracting `"Tiếng Việt"` as `"TiÕng ViÖt"`), so matching pages are routed to visual rendering and OCR.
3. **Charts, clocks, and diagrams next to selectable text:** If a page already has normal text and contains an image of at least `MIN_PICTURE_PIXELS` (`40,000` px, ignoring small icons/logos), up to `MAX_PICTURE_PAGES = 5` pages are also passed to `describe_pictures()` using `PICTURE_PROMPT`. Failures on picture descriptions degrade gracefully to `""` because the page text is already available.
4. **Full-page rendering via `pdftoppm`:** When Poppler's `pdftoppm` is installed (included in the Docker image), pages are rendered as a single JPEG scaled to `MAX_SCAN_SIDE = 1600` px. This avoids missing content on scanned PDFs stored as multiple horizontal image strips, falling back to `pypdf`'s largest embedded image when `pdftoppm` is absent locally.

## 3. Dual-Tier OCR & Local Lighting Normalization

`read_scanned_page()` supports two configurable engines via `OCR_ENGINE`:

- **`VISION_MODEL` (default):** Sends the 1600 px JPEG directly to Google Gemini (`gemini-3.1-flash-lite`, fallback `gemini-3.5-flash-lite`) with `PAGE_PROMPT` (exact reading-order transcription, LaTeX formulas for maths exercises, tables preserved, concrete values stated for charts/clocks/diagrams). Using a general VLM directly handles 2D math notation (fractions, stacked arithmetic, units) and visual diagrams in one pass without deploying separate layout/equation models on a 512 MB server. Calls run concurrently under `asyncio.Semaphore(MAX_CONCURRENT_LLM_CALLS)` (`3`) wrapped in `gather_or_cancel()` so one failed page cancels remaining queued pages instead of burning quota.
- **`TESSERACT` (hybrid local-first):** Runs Tesseract 5 (`vie+eng`, TSV output, serialized by a threading lock to fit small-RAM containers) after local image preprocessing in [`local_ocr.py`](../../backend/src/RAG/chunking/local_ocr.py):
  - **`even_lighting()`** converts the image to grayscale, computes a heavy `GaussianBlur(25)` background estimate, subtracts the foreground from the background (`ImageChops.subtract`), and amplifies ink contrast (`255 - min(255, darkness * 3)`). This eliminated severe shadow drop-outs on photo-like pages (CER dropped from **57.34%** to **6.27%**).
  - If Tesseract's mean word confidence falls below `OCR_MIN_CONFIDENCE` (`94.0`) or yields fewer than 50 characters, the page automatically escalates to the vision model.
  - *Trade-off:* Because Tesseract is a linear 1D text OCR, it struggles with 2D math notation (fractions, geometry figures) and cannot describe diagrams; additionally, `PdfExtractor` currently charges per-page AI quota upfront (`charge_ai_requests`) even when `OCR_ENGINE=TESSERACT` resolves a page locally.

> **Why Google Vision is the default over Cloudflare Vision:** Real-API OCR evaluation uncovered that Cloudflare's `@cf/meta/llama-3.2-11b-vision-instruct` returns HTTP `403` until an account-level license (excluding EU residents) is accepted — a failure unit-test mocks could not catch.

## 4. Vietnamese Text Cleaning (`clean.py`)

Before chunking, every extracted text runs through [`clean.py`](../../backend/src/RAG/chunking/clean.py):

1. **`clean_text()`:**
   - Normalizes Unicode to **NFC** (`unicodedata.normalize("NFC", text)`). Vietnamese diacritics can be encoded as a single precomposed codepoint (NFC) or base letter + combining marks (NFD); both look identical to humans but fail string/trigram equality without normalization.
   - Strips invisible/control artifacts (`\x00`, `\u200b`, `\u200c`, `\u200d`, `\ufeff`, `\u00ad`) produced by broken PDF fonts (PostgreSQL rejects NUL bytes).
   - Collapses irregular inline whitespace and limits consecutive blank lines to at most one.
2. **`drop_repeated_lines()` (PDFs >= 3 pages):**
   - Inspects only the first two and last two non-empty lines of each page (where running headers/footers live).
   - Normalizes page numbers (`"Trang 12"` -> `"Trang #"`, `"- 12 -"` -> `"- # -"`) while deliberately preserving exercise titles (`"Bài 1"`, `"Bài 2"`) and skipping lines > 80 chars or containing math operators (`[=+×÷<>]`) so repeated worksheet equations are never deleted.
   - Drops any edge header/footer key appearing on more than half of the pages.
   - Picture descriptions are appended **after** `drop_repeated_lines()` so footers remain at page boundaries during detection.

## 5. Chunking, Parallel Embedding & Document Analysis

- **Splitter ([`RAG/chunking/base.py`](../../backend/src/RAG/chunking/base.py)):** `RecursiveCharacterTextSplitter` with `DEFAULT_CHUNK_SIZE = 500` characters, `DEFAULT_CHUNK_OVERLAP = 50`, and separators `["\n\n", "\n", ". ", " ", ""]`. Note the trailing space in `". "` — Vietnamese writes thousands separators with periods (`12.000`), so splitting on bare `"."` would break numbers in half.
- **Embedding vs. Original Text Separation:** Before embedding, each chunk is prefixed with metadata (e.g., `Source: PDF file <name>, page <N>:\n<chunk_text>`), while `DocumentChunk.content_original` stores only the clean chunk text.
- **Parallel Execution (`gather_or_cancel`):**
  - **Batch Embedding:** `GlobalAPI.mass_embed` sends batches of `EMBED_BATCH_SIZE = 50` chunks to Cloudflare Workers AI (`@cf/baai/bge-m3`, fixed `Vector(1024)` schema in [`document_chunk.py`](../../backend/src/models_schema/document/document_chunk.py)). Length parity is strictly verified so `zip()` can never silently drop chunks.
  - **Document Analysis:** Concurrently generates a structured JSON summary, auto-detected subject type, and recommended questions/study activities. Wrapped in `analysis_or_none()` so an analysis failure degrades gracefully without discarding already-embedded chunks.
- **Single-Image Upload (`ImageExtractor`) vs. PDF Differences:** Unlike `PdfExtractor`, standalone image uploads ([`RAG/chunking/image.py`](../../backend/src/RAG/chunking/image.py)) currently forward the raw uploaded image (up to 10 MB) without `MAX_SCAN_PIXELS` validation or 1600 px resizing, store the entire cleaned vision description as a single `DocumentChunk` without `smart_splitter`, and run embedding + analysis with `asyncio.gather` rather than `gather_or_cancel`. Aligning `ImageExtractor` with `PdfExtractor` is a tracked hardening item.
- **Storage Trade-off:** Only extracted text and embeddings are stored in PostgreSQL; original uploaded binaries are not persisted (reloading does not re-render original PDFs/images, and downstream chat answers rely solely on extracted text/descriptions rather than re-inspecting raw page images).
