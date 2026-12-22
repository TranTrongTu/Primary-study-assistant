from typing import Sequence

from backend.src.core.config import settings
from backend.src.models_schema.document.document_chunk import DocumentChunk


def RRF(
    vector_chunks: Sequence[DocumentChunk],
    keyword_chunks: Sequence[DocumentChunk],
) -> list[DocumentChunk]:
    """
    Selects a few best chunks from the vector search and keyword search chunks. Chunks
    with the same text count as one: a file uploaded twice would otherwise fill the
    selection with repeats. The oldest copy is kept, so neighbours come from one file.
    """
    fused_scores: dict[str, float] = {}
    chunk_map: dict[str, DocumentChunk] = {}
    k = 60

    for chunks in (vector_chunks, keyword_chunks):
        ranked: set[str] = set()
        for chunk in chunks:
            text = chunk.content_original
            assert chunk.id is not None
            if text not in chunk_map or chunk.id < chunk_map[text].id:  # type: ignore[operator]
                chunk_map[text] = chunk
            if text not in ranked:
                ranked.add(text)
                fused_scores[text] = fused_scores.get(text, 0.0) + 1.0 / (
                    len(ranked) + k
                )

    sorted_texts = sorted(fused_scores, key=lambda t: fused_scores[t], reverse=True)
    top_texts = sorted_texts[: settings.DEFAULT_N_CHUNKS_RETRIEVED]

    core_chunks = [chunk_map[text] for text in top_texts]

    return core_chunks
