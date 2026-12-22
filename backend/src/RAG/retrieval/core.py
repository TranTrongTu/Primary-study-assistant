from typing import Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from backend.src.models_schema.document.document_chunk import DocumentChunk
from backend.src.models_schema.interaction.interaction import Interaction
from backend.src.RAG.retrieval.keyword_search import keyword_search
from backend.src.RAG.retrieval.neighbouring_chunks import neighbouring_chunks
from backend.src.RAG.retrieval.page_search import page_search
from backend.src.RAG.retrieval.RRF import RRF
from backend.src.RAG.retrieval.vector_search import vector_search


# Chunks kept for each question of an exercise; five for each would be a very long prompt
N_CHUNKS_PER_QUESTION = 2


async def core_search(
    session: AsyncSession,
    interaction: Interaction,
    raw_prompt: str,
    embedded_prompt: list[float],
    document_id: int | None,
) -> list[DocumentChunk]:
    """The chunks that answer one question, best first."""
    # Hybrid search
    vector_chunks = await vector_search(
        session, interaction, embedded_prompt, document_id
    )
    keyword_chunks = await keyword_search(session, interaction, raw_prompt, document_id)

    # Merge
    return RRF(vector_chunks, keyword_chunks)


async def retrieval(
    session: AsyncSession,
    interaction: Interaction,
    raw_prompt: str,
    embedded_prompt: list[float],
    document_id: int | None,
) -> Iterable[DocumentChunk]:
    """
    Retrieves relevant core chunks AND their surrounding chunks
    """
    core_chunks = await core_search(
        session, interaction, raw_prompt, embedded_prompt, document_id
    )
    page_chunks = await page_search(
        session, interaction, raw_prompt, embedded_prompt, document_id
    )

    # Get adjacent chunks
    return await neighbouring_chunks(session, [*page_chunks, *core_chunks])


async def retrieval_for_questions(
    session: AsyncSession,
    interaction: Interaction,
    questions: list[str],
    embedded_questions: list[list[float]],
    document_id: int | None,
) -> Iterable[DocumentChunk]:
    """
    The same for an exercise: each question is searched on its own, because one search
    for all of them together finds text for only a few.
    """
    core_chunks: list[DocumentChunk] = []
    for question, embedded_question in zip(questions, embedded_questions):
        found = await core_search(
            session, interaction, question, embedded_question, document_id
        )
        core_chunks += found[:N_CHUNKS_PER_QUESTION]

    return await neighbouring_chunks(session, core_chunks)
