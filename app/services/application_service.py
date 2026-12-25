"""Service layer for Milestone 7 Application Management, History, Follow-ups, Interviews & Analytics."""

from collections import Counter
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.application import (
    APPLICATION_STATUSES,
    ApplicationFollowUp,
    ApplicationStatusHistory,
    Interview,
    JobApplication,
)
from app.models.job import Job
from app.models.tailored_resume import TailoredResume
from app.schemas.application import (
    ApplicationAnalyticsResponse,
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationStatusUpdateRequest,
    ApplicationSummaryResponse,
    ApplicationUpdateRequest,
    FollowUpCreateRequest,
    FollowUpUpdateRequest,
    InterviewCreateRequest,
    InterviewUpdateRequest,
    MonthlyCount,
)

_SUBMITTED_STATUSES = frozenset(
    {"Applied", "Online Assessment", "Interview", "Offer", "Rejected", "Withdrawn"}
)
_RESPONSE_STATUSES = frozenset({"Online Assessment", "Interview", "Offer", "Rejected"})
_INTERVIEW_REACHED_STATUSES = frozenset({"Interview", "Offer"})


def _get_owned_application(
    db: Session,
    user_id: int,
    application_id: UUID,
    *,
    with_relations: bool = False,
) -> JobApplication:
    stmt = select(JobApplication).where(
        JobApplication.id == application_id, JobApplication.user_id == user_id
    )
    if with_relations:
        stmt = stmt.options(
            selectinload(JobApplication.status_history),
            selectinload(JobApplication.follow_ups),
            selectinload(JobApplication.interviews),
        )
    app_row = db.scalar(stmt.limit(1))
    if app_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    return app_row


def _verify_optional_links(
    db: Session,
    user_id: int,
    job_id: UUID | None,
    tailored_resume_id: UUID | None,
) -> None:
    if job_id is not None:
        job = db.scalar(select(Job.id).where(Job.id == job_id, Job.user_id == user_id).limit(1))
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Linked job not found.")
    if tailored_resume_id is not None:
        tr = db.scalar(
            select(TailoredResume.id)
            .where(TailoredResume.id == tailored_resume_id, TailoredResume.user_id == user_id)
            .limit(1)
        )
        if tr is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Linked tailored resume not found."
            )


def _to_summary(row: JobApplication) -> ApplicationSummaryResponse:
    pending_follow_ups = sum(1 for f in row.follow_ups if not f.completed)
    return ApplicationSummaryResponse(
        id=row.id,
        job_id=row.job_id,
        tailored_resume_id=row.tailored_resume_id,
        company_name=row.company_name,
        job_title=row.job_title,
        job_url=row.job_url,
        application_status=row.application_status,  # type: ignore[arg-type]
        employment_type=row.employment_type,
        location=row.location,
        application_date=row.application_date,
        deadline=row.deadline,
        notes=row.notes,
        follow_ups_pending=pending_follow_ups,
        interviews_count=len(row.interviews),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_detail(row: JobApplication) -> ApplicationDetailResponse:
    summary = _to_summary(row)
    return ApplicationDetailResponse(
        **summary.model_dump(),
        status_history=row.status_history,  # type: ignore[arg-type]
        follow_ups=row.follow_ups,  # type: ignore[arg-type]
        interviews=row.interviews,  # type: ignore[arg-type]
    )


def create_application(
    db: Session,
    user_id: int,
    payload: ApplicationCreateRequest,
) -> ApplicationDetailResponse:
    _verify_optional_links(db, user_id, payload.job_id, payload.tailored_resume_id)

    if payload.job_id is not None:
        existing = db.scalar(
            select(JobApplication.id)
            .where(JobApplication.user_id == user_id, JobApplication.job_id == payload.job_id)
            .limit(1)
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This job is already in your Application Tracker.",
            )

    now = datetime.now(timezone.utc)
    app_date = payload.application_date
    if payload.application_status == "Applied" and app_date is None:
        app_date = now.date()

    app_row = JobApplication(
        user_id=user_id,
        job_id=payload.job_id,
        tailored_resume_id=payload.tailored_resume_id,
        company_name=payload.company_name,
        job_title=payload.job_title,
        job_url=payload.job_url,
        application_status=payload.application_status,
        employment_type=payload.employment_type,
        location=payload.location,
        application_date=app_date,
        deadline=payload.deadline,
        notes=payload.notes,
        created_at=now,
        updated_at=now,
    )
    db.add(app_row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This job is already in your Application Tracker.",
        ) from exc

    db.add(
        ApplicationStatusHistory(
            application_id=app_row.id,
            previous_status=None,
            new_status=payload.application_status,
            changed_at=now,
            notes="Application record created.",
        )
    )
    db.commit()
    return _to_detail(_get_owned_application(db, user_id, app_row.id, with_relations=True))


def list_applications(
    db: Session,
    user_id: int,
    *,
    search: str | None = None,
    application_status: str | None = None,
    employment_type: str | None = None,
) -> list[ApplicationSummaryResponse]:
    stmt = (
        select(JobApplication)
        .options(selectinload(JobApplication.follow_ups), selectinload(JobApplication.interviews))
        .where(JobApplication.user_id == user_id)
        .order_by(JobApplication.updated_at.desc(), JobApplication.created_at.desc())
    )
    if application_status:
        stmt = stmt.where(JobApplication.application_status == application_status)
    if employment_type:
        stmt = stmt.where(JobApplication.employment_type == employment_type)
    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                JobApplication.company_name.ilike(pat),
                JobApplication.job_title.ilike(pat),
                JobApplication.location.ilike(pat),
                JobApplication.notes.ilike(pat),
            )
        )
    rows = list(db.scalars(stmt).all())
    return [_to_summary(row) for row in rows]


def get_application_detail(
    db: Session, user_id: int, application_id: UUID
) -> ApplicationDetailResponse:
    return _to_detail(_get_owned_application(db, user_id, application_id, with_relations=True))


def update_application(
    db: Session,
    user_id: int,
    application_id: UUID,
    payload: ApplicationUpdateRequest,
) -> ApplicationDetailResponse:
    app_row = _get_owned_application(db, user_id, application_id)
    _verify_optional_links(db, user_id, None, payload.tailored_resume_id)

    previous_status = app_row.application_status
    app_row.tailored_resume_id = payload.tailored_resume_id
    app_row.company_name = payload.company_name
    app_row.job_title = payload.job_title
    app_row.job_url = payload.job_url
    app_row.application_status = payload.application_status
    app_row.employment_type = payload.employment_type
    app_row.location = payload.location
    app_row.application_date = payload.application_date
    app_row.deadline = payload.deadline
    app_row.notes = payload.notes

    now = datetime.now(timezone.utc)
    if payload.application_status != previous_status:
        if payload.application_status == "Applied" and app_row.application_date is None:
            app_row.application_date = now.date()
        db.add(
            ApplicationStatusHistory(
                application_id=app_row.id,
                previous_status=previous_status,
                new_status=payload.application_status,
                changed_at=now,
                notes="Updated via application edit.",
            )
        )

    app_row.updated_at = now
    db.commit()
    return _to_detail(_get_owned_application(db, user_id, app_row.id, with_relations=True))


def update_application_status(
    db: Session,
    user_id: int,
    application_id: UUID,
    payload: ApplicationStatusUpdateRequest,
) -> ApplicationDetailResponse:
    app_row = _get_owned_application(db, user_id, application_id)
    previous_status = app_row.application_status
    now = datetime.now(timezone.utc)

    if payload.application_date is not None:
        app_row.application_date = payload.application_date
    elif payload.application_status == "Applied" and app_row.application_date is None:
        app_row.application_date = now.date()

    if payload.application_status != previous_status or payload.notes:
        app_row.application_status = payload.application_status
        db.add(
            ApplicationStatusHistory(
                application_id=app_row.id,
                previous_status=previous_status,
                new_status=payload.application_status,
                changed_at=now,
                notes=payload.notes,
            )
        )

    app_row.updated_at = now
    db.commit()
    return _to_detail(_get_owned_application(db, user_id, app_row.id, with_relations=True))


def delete_application(db: Session, user_id: int, application_id: UUID) -> None:
    app_row = _get_owned_application(db, user_id, application_id)
    db.delete(app_row)
    db.commit()


# Follow-ups
def create_follow_up(
    db: Session, user_id: int, application_id: UUID, payload: FollowUpCreateRequest
) -> ApplicationFollowUp:
    _get_owned_application(db, user_id, application_id)
    row = ApplicationFollowUp(
        application_id=application_id,
        title=payload.title,
        description=payload.description,
        due_date=payload.due_date,
        completed=False,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_follow_ups(db: Session, user_id: int, application_id: UUID) -> list[ApplicationFollowUp]:
    app_row = _get_owned_application(db, user_id, application_id, with_relations=True)
    return list(app_row.follow_ups)


def update_follow_up(
    db: Session,
    user_id: int,
    application_id: UUID,
    followup_id: UUID,
    payload: FollowUpUpdateRequest,
) -> ApplicationFollowUp:
    _get_owned_application(db, user_id, application_id)
    row = db.scalar(
        select(ApplicationFollowUp)
        .where(
            ApplicationFollowUp.id == followup_id,
            ApplicationFollowUp.application_id == application_id,
        )
        .limit(1)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Follow-up not found.")
    if payload.title is not None:
        row.title = payload.title.strip()
    if payload.description is not None:
        row.description = payload.description.strip() or None
    if payload.due_date is not None:
        row.due_date = payload.due_date
    if payload.completed is not None:
        row.completed = payload.completed
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


# Interviews
def create_interview(
    db: Session, user_id: int, application_id: UUID, payload: InterviewCreateRequest
) -> Interview:
    _get_owned_application(db, user_id, application_id)
    row = Interview(
        application_id=application_id,
        interview_round=payload.interview_round,
        interview_type=payload.interview_type,
        scheduled_at=payload.scheduled_at,
        meeting_link=payload.meeting_link,
        interviewer=payload.interviewer,
        notes=payload.notes,
        feedback=payload.feedback,
        result=payload.result,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_interviews(db: Session, user_id: int, application_id: UUID) -> list[Interview]:
    app_row = _get_owned_application(db, user_id, application_id, with_relations=True)
    return list(app_row.interviews)


def update_interview(
    db: Session,
    user_id: int,
    application_id: UUID,
    interview_id: UUID,
    payload: InterviewUpdateRequest,
) -> Interview:
    _get_owned_application(db, user_id, application_id)
    row = db.scalar(
        select(Interview)
        .where(Interview.id == interview_id, Interview.application_id == application_id)
        .limit(1)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interview not found.")
    for field, value in payload.model_dump().items():
        setattr(row, field, value)
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def get_application_analytics(db: Session, user_id: int) -> ApplicationAnalyticsResponse:
    """Compute honest analytics avoiding misleading percentages when denominators are zero."""
    rows = list(
        db.scalars(
            select(JobApplication)
            .options(selectinload(JobApplication.status_history))
            .where(JobApplication.user_id == user_id)
        ).all()
    )

    by_status = {status_name: 0 for status_name in APPLICATION_STATUSES}
    month_counter: Counter[str] = Counter()
    submitted_count = 0
    interview_reached_count = 0
    offer_reached_count = 0
    response_deltas_days: list[float] = []

    for app_row in rows:
        if app_row.application_status in by_status:
            by_status[app_row.application_status] += 1

        ref_date = app_row.application_date or app_row.created_at.date()
        month_counter[ref_date.strftime("%Y-%m")] += 1

        hist_sorted = sorted(app_row.status_history, key=lambda h: h.changed_at)
        hist_statuses = {h.new_status for h in hist_sorted} | {app_row.application_status}

        if hist_statuses.intersection(_SUBMITTED_STATUSES) or app_row.application_date is not None:
            submitted_count += 1
            if hist_statuses.intersection(_INTERVIEW_REACHED_STATUSES):
                interview_reached_count += 1
            if "Offer" in hist_statuses:
                offer_reached_count += 1

        applied_entry = next((h for h in hist_sorted if h.new_status == "Applied"), None)
        response_entry = next((h for h in hist_sorted if h.new_status in _RESPONSE_STATUSES), None)
        if applied_entry is not None and response_entry is not None:
            delta_sec = (response_entry.changed_at - applied_entry.changed_at).total_seconds()
            if delta_sec >= 0:
                response_deltas_days.append(delta_sec / 86400.0)

    interview_rate = (
        round((interview_reached_count / submitted_count) * 100, 1)
        if submitted_count > 0
        else None
    )
    offer_rate = (
        round((offer_reached_count / submitted_count) * 100, 1)
        if submitted_count > 0
        else None
    )
    avg_resp = (
        round(sum(response_deltas_days) / len(response_deltas_days), 1)
        if response_deltas_days
        else None
    )

    by_month = [
        MonthlyCount(month=month, count=count)
        for month, count in sorted(month_counter.items())
    ]

    return ApplicationAnalyticsResponse(
        total_applications=len(rows),
        submitted_applications=submitted_count,
        interested_count=by_status["Interested"],
        preparing_count=by_status["Preparing"],
        applied_count=by_status["Applied"],
        online_assessment_count=by_status["Online Assessment"],
        interview_count=by_status["Interview"],
        offer_count=by_status["Offer"],
        rejected_count=by_status["Rejected"],
        withdrawn_count=by_status["Withdrawn"],
        by_status=by_status,
        by_month=by_month,
        interview_conversion_rate=interview_rate,
        offer_conversion_rate=offer_rate,
        avg_response_days=avg_resp,
        response_sample_size=len(response_deltas_days),
    )
