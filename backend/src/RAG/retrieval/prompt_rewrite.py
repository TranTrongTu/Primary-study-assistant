import logging

from backend.src.core.ai_api import GlobalAPI
from backend.src.exceptions.core import ExceptionCustom
from backend.src.models_schema.RAG.augmentation import PromptRewriteParams
from backend.src.RAG.augmentation.core.specific_augmentations import (
    prompt_rewrite_augmentation,
)

logger = logging.getLogger(__name__)


async def rewrite_or_fail(raw_prompt: str, context_conversations: str) -> str:
    params = PromptRewriteParams(
        prompt=raw_prompt,
        context_conversations=context_conversations,
    )
    augmented_prompt = prompt_rewrite_augmentation(params)

    return await GlobalAPI.rewrite_prompt(augmented_prompt)


async def rewrite_prompt(raw_prompt: str, context_conversations: str) -> str:
    """The question to search with: the student's own words when rewriting fails."""
    try:
        rewritten_prompt = await rewrite_or_fail(raw_prompt, context_conversations)
    except ExceptionCustom as error:
        logger.warning("Question not rewritten (%s)", type(error).__name__)
        return raw_prompt

    return rewritten_prompt if rewritten_prompt.strip() else raw_prompt
