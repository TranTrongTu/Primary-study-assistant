from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import Date, and_, cast, col, delete, func, or_, select
from sqlmodel.sql.expression import Select

from backend.src.core import rate_limit
from backend.src.core.ai_api import GlobalAPI
from backend.src.core.concurrency import gather_limited
from backend.src.core.config import settings
from backend.src.core.dependencies import Interaction, User
from backend.src.exceptions.core import ExceptionNotFound_404
from backend.src.models_schema.activity.exercise_item import ExerciseItem
from backend.src.models_schema.activity.review_item import ReviewItem
from backend.src.models_schema.activity.study_activity import StudyActivity
from backend.src.models_schema.document.document import Document
from backend.src.models_schema.llm_response.llm_response import LLMResponse
from backend.src.models_schema.miscellaneous.enums import (
    AggregateTarget,
    CriterionAttribute,
    OperatorType,
    StudyActivityType,
)
from backend.src.models_schema.RAG.augmentation import StudyAssessmentParams
from backend.src.models_schema.study_progress.assessment import StudyAssessment
from backend.src.models_schema.study_progress.criterion import Criterion
from backend.src.models_schema.user.check_in import CheckIn
from backend.src.RAG.augmentation.core.specific_augmentations import (
    study_assessment_augmentation,
)
from backend.src.RAG.augmentation.formatters.purpose_built.study_assessment import (
    progress_formatter,
)

# ----- CREATE ----- #

MAX_DAYS_PER_REQUEST = 3


async def create_study_assessment_prompt(
    user: User, session, day_to_be_assessed: date
) -> str:
    # === Fetches data === #

    # Fetches documents
    query_fetched_documents = (
        select(Document)
        .join(Interaction)
        .where(
            Interaction.user_id == user.id,
            func.cast(Document.created_at, Date) == day_to_be_assessed,  # type: ignore
        )
        .order_by(col(Document.created_at).desc())
        .limit(settings.DEFAULT_N_DOCUMENTS_FETCHED)
        .options(selectinload(Document.document_analysis))  # type: ignore
    )
    fetched_documents = (await session.execute(query_fetched_documents)).scalars().all()

    # Fetches LLM responses
    query_fetched_llm_responses = (
        select(LLMResponse)
        .join(Interaction)
        .where(
            Interaction.user_id == user.id,
            func.cast(col(LLMResponse.created_at), Date) == day_to_be_assessed,
        )
        .order_by(col(LLMResponse.created_at).desc())
        .limit(settings.DEFAULT_N_LLM_RESPONSES_FETCHED)
    )
    fetched_llm_responses = (
        (await session.execute(query_fetched_llm_responses)).scalars().all()
    )
    # formatted_llm_responses = conversations_formatter(fetched_llm_responses)

    # Fetches study activities
    query_fetched_study_activities = (
        select(StudyActivity)
        .join(Interaction)
        .where(
            Interaction.user_id == user.id,
            func.cast(col(StudyActivity.created_at), Date) == day_to_be_assessed,
            or_(
                StudyActivity.activity_type == StudyActivityType.REVIEW,
                and_(
                    StudyActivity.activity_type == StudyActivityType.EXERCISE,
                    or_(
                        StudyActivity.is_submitted == True,
                        StudyActivity.is_deleted == False,
                    ),
                ),
            ),
        )
        .order_by(col(StudyActivity.created_at).desc())
        .limit(settings.DEFAULT_N_STUDY_ACTIVITIES_FETCHED)
        .options(
            selectinload(
                StudyActivity.review_items.and_(ReviewItem.is_deleted == False)  # type: ignore
            ).selectinload(ReviewItem.contents),  # type: ignore
            selectinload(
                StudyActivity.exercise_items.and_(ExerciseItem.is_deleted == False)  # type: ignore
            ).selectinload(
                ExerciseItem.contents  # type: ignore
            ),
        )
    )
    fetched_study_activities = (
        (await session.execute(query_fetched_study_activities)).scalars().all()
    )

    # === Augmentation === #
    all_events = (
        list(fetched_documents)
        + list(fetched_llm_responses)
        + list(fetched_study_activities)
    )
    all_events.sort(key=lambda event: event.created_at)
    formatted_events = progress_formatter(all_events)

    params = StudyAssessmentParams(
        personal_information=user.description,
        context_events=formatted_events,
    )
    final_prompt = study_assessment_augmentation(params)

    return final_prompt


async def create_study_assessment(
    user: User,
    session: AsyncSession,
    current_datetime: datetime,
) -> StudyAssessment | None:
    today = current_datetime.date()

    # Checks check ins without assessment
    # Placeholders left by a request that died (restart, deploy) would count as done
    await session.execute(
        delete(StudyAssessment).where(
            col(StudyAssessment.user_id) == user.id,
            col(StudyAssessment.content) == "",
            col(StudyAssessment.created_at) < current_datetime - timedelta(minutes=10),
        )
    )

    query_last_check_in = (
        select(CheckIn)
        .outerjoin(
            StudyAssessment,
            # Match on user too: otherwise another user's assessment for the same
            # day makes this user's check-in look "already assessed".
            and_(
                col(CheckIn.time) == col(StudyAssessment.assessment_of),
                col(CheckIn.user_id) == col(StudyAssessment.user_id),
            ),
        )
        .where(
            CheckIn.user_id == user.id,
            CheckIn.time < today,
            col(StudyAssessment.id).is_(None),
        )
        .order_by(col(CheckIn.time).desc())
        # One AI call per day: a long backlog is worked off over several visits
        .limit(MAX_DAYS_PER_REQUEST)
    )
    check_ins_without_assessment = (
        (await session.execute(query_last_check_in)).scalars().all()
    )

    if not check_ins_without_assessment:
        return None

    # Counted only when there is something to generate
    rate_limit.limit_ai_requests(user)

    # Preserves space so race conditions don't happen
    study_assessments_preservation = [
        {
            "assessment_of": check_in.time,
            "content": "",  # Dummy text
            "user_id": user.id,
            "created_at": current_datetime,
        }
        for check_in in check_ins_without_assessment
    ]

    query_insert_preservation = (
        insert(StudyAssessment)
        .values(study_assessments_preservation)
        .on_conflict_do_nothing(index_elements=["user_id", "assessment_of"])
        .returning(StudyAssessment)
    )

    study_assessments_preserved = (
        (await session.execute(query_insert_preservation)).scalars().all()
    )
    await session.commit()

    if not study_assessments_preserved:
        return None

    contents: dict[int, str] = {}
    errors: list[Exception] = []

    async def generate(assessment_id: int, final_prompt: str) -> None:
        try:
            contents[assessment_id] = await GlobalAPI.generate_study_assessment(
                final_prompt
            )
        except Exception as error:
            errors.append(error)

    # Keeps every day that succeeded; the others are removed so they are retried.
    # "finally" also covers a cancelled request.
    try:
        final_prompts = [
            await create_study_assessment_prompt(
                user, session, assessment.assessment_of
            )
            for assessment in study_assessments_preserved
        ]
        await session.commit()

        await gather_limited(
            settings.MAX_CONCURRENT_LLM_CALLS,
            *(
                generate(assessment.id, final_prompt)  # type: ignore
                for assessment, final_prompt in zip(
                    study_assessments_preserved, final_prompts
                )
            ),
        )
    finally:
        done = []
        for assessment in study_assessments_preserved:
            if assessment.id in contents:
                assessment.content = contents[assessment.id]  # type: ignore
                done.append(assessment)
            else:
                await session.delete(assessment)
        await session.commit()

    if errors and not done:
        raise errors[0]

    return max(done, key=lambda a: a.assessment_of) if done else None


# ----- READ ----- #

# === Study progress === #


def process_group_bys(criteria: list[Criterion]) -> list[Any]:
    i = 0
    group_cols = []

    while i < len(criteria):
        if criteria[i].operator == OperatorType.GROUP_BY:
            criterion = criteria.pop(i)

            if criterion.attribute in (
                CriterionAttribute.CREATED_AT,
                CriterionAttribute.SUBMITTED_AT,
            ):
                raw_col = col(getattr(StudyActivity, criterion.attribute.value))
                utc_col = func.timezone("UTC", raw_col)
                group_cols.append(cast(utc_col, Date))
            else:
                group_cols.append(
                    col(getattr(StudyActivity, criterion.attribute.value))
                )
        else:
            i += 1

    return group_cols


def process_criteria(criteria: list[Criterion], query: Select) -> Select:
    for criterion in criteria:
        attr = col(getattr(StudyActivity, criterion.attribute.value))
        if criterion.attribute in (
            CriterionAttribute.CREATED_AT,
            CriterionAttribute.SUBMITTED_AT,
        ):
            attr = func.timezone("UTC", attr)
            attr = cast(attr, Date)

        if criterion.operator == OperatorType.EQ:
            query = query.where(attr == criterion.value)

        elif criterion.operator == OperatorType.NE:
            query = query.where(attr != criterion.value)

        elif criterion.operator == OperatorType.GT:
            query = query.where(attr > criterion.value)

        elif criterion.operator == OperatorType.GE:
            query = query.where(attr >= criterion.value)

        elif criterion.operator == OperatorType.LT:
            query = query.where(attr < criterion.value)

        elif criterion.operator == OperatorType.LE:
            query = query.where(attr <= criterion.value)

    return query


async def get_study_progress(
    user: User,
    session: AsyncSession,
    criteria: list[Criterion],
    target: AggregateTarget,
) -> list[tuple]:

    group_cols = process_group_bys(criteria)

    if target == AggregateTarget.COUNT_ITEM:
        query = (
            select(
                func.count(col(ExerciseItem.id)) + func.count(col(ReviewItem.id)),
                *group_cols,
            )
            .select_from(StudyActivity)
            .outerjoin(
                ExerciseItem,
                and_(
                    ExerciseItem.study_activity_id == StudyActivity.id,
                    or_(
                        ExerciseItem.is_deleted == False,
                        StudyActivity.is_submitted == True,
                    ),
                ),
            )
            .outerjoin(ReviewItem)
            .where(
                or_(
                    StudyActivity.is_deleted == False,
                    StudyActivity.activity_type == StudyActivityType.REVIEW,
                    StudyActivity.is_submitted == True,
                ),
            )
            .group_by(*group_cols)
        )
    elif target == AggregateTarget.COUNT_ACTIVITY:
        query = (
            select(func.count(col(StudyActivity.id)), *group_cols)
            .where(
                or_(
                    StudyActivity.is_deleted == False,
                    StudyActivity.activity_type == StudyActivityType.REVIEW,
                    StudyActivity.is_submitted == True,
                )
            )
            .group_by(*group_cols)
        )

    else:
        query = (
            select(
                func.sum(ExerciseItem.user_score),
                func.sum(ExerciseItem.max_score),
                *group_cols,
            )
            .select_from(StudyActivity)
            .join(ExerciseItem)
            .where(
                StudyActivity.activity_type == StudyActivityType.EXERCISE,
                StudyActivity.is_submitted == True,
            )
            .group_by(*group_cols)
        )
    query = query.join(Interaction).where(Interaction.user_id == user.id)
    query = process_criteria(criteria, query)

    result = (await session.execute(query)).all()
    result = [tuple(row) for row in result]

    return result


# === Study assessment === #


async def read_latest_study_assessment(
    user: User, session: AsyncSession
) -> StudyAssessment | None:
    query = (
        select(StudyAssessment)
        .where(StudyAssessment.user_id == user.id)
        .order_by(col(StudyAssessment.assessment_of).desc())
        .limit(1)
    )
    result = (await session.execute(query)).scalars().first()
    return result


async def read_study_assessment_by_date(
    user: User, session: AsyncSession, specific_date: date
) -> StudyAssessment:
    query = select(StudyAssessment).where(
        StudyAssessment.user_id == user.id,
        StudyAssessment.assessment_of == specific_date,
    )
    result = (await session.execute(query)).scalars().first()

    if result is None:
        raise ExceptionNotFound_404(
            "StudyAssessment",
            {
                "user_id": user.id,
                "assessment_of": str(specific_date),
            },
        )

    return result


async def read_study_assessments(
    user: User, session: AsyncSession, offset: int | None, limit: int | None
) -> list[StudyAssessment]:
    query = (
        select(StudyAssessment)
        .where(StudyAssessment.user_id == user.id)
        .order_by(col(StudyAssessment.assessment_of).desc())
    )
    if offset:
        query = query.offset(offset)
    if limit:
        query = query.limit(limit)

    result = (await session.execute(query)).scalars().all()
    return list(result)
