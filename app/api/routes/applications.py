"""Protected routes for Milestone 7 Application Management & Tracking."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.schemas.application import (
    ApplicationAnalyticsResponse,
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationStatusUpdateRequest,
    ApplicationSummaryResponse,
    ApplicationUpdateRequest,
    FollowUpCreateRequest,
    FollowUpResponse,
    FollowUpUpdateRequest,
    InterviewCreateRequest,
    InterviewResponse,
    InterviewUpdateRequest,
)
from app.services.application_service import (
    create_application,
    create_follow_up,
    create_interview,
    delete_application,
    get_application_analytics,
    get_application_detail,
    list_applications,
    list_follow_ups,
    list_interviews,
    update_application,
    update_application_status,
    update_follow_up,
    update_interview,
)

router = APIRouter(prefix="/applications", tags=["Applications"])


@router.get(
    "/analytics/summary",
    response_model=ApplicationAnalyticsResponse,
    summary="Get honest application tracker analytics",
)
def read_analytics_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationAnalyticsResponse:
    return get_application_analytics(db, current_user.id)


@router.post(
    "",
    response_model=ApplicationDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an application record (manual or from discovered job)",
)
def create_application_endpoint(
    payload: ApplicationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return create_application(db, current_user.id, payload)


@router.get(
    "",
    response_model=list[ApplicationSummaryResponse],
    summary="List tracked applications with search and status filters",
)
def list_applications_endpoint(
    search: str | None = Query(default=None, max_length=150),
    application_status: str | None = Query(default=None, max_length=40),
    employment_type: str | None = Query(default=None, max_length=60),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApplicationSummaryResponse]:
    return list_applications(
        db,
        current_user.id,
        search=search,
        application_status=application_status,
        employment_type=employment_type,
    )


@router.get(
    "/{application_id}",
    response_model=ApplicationDetailResponse,
    summary="Get full application details, history, follow-ups, and interviews",
)
def read_application_endpoint(
    application_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return get_application_detail(db, current_user.id, application_id)


@router.put(
    "/{application_id}",
    response_model=ApplicationDetailResponse,
    summary="Update application fields",
)
def update_application_endpoint(
    application_id: UUID,
    payload: ApplicationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return update_application(db, current_user.id, application_id, payload)


@router.patch(
    "/{application_id}/status",
    response_model=ApplicationDetailResponse,
    summary="Manually update application status and record history",
)
def patch_application_status_endpoint(
    application_id: UUID,
    payload: ApplicationStatusUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApplicationDetailResponse:
    return update_application_status(db, current_user.id, application_id, payload)


@router.delete(
    "/{application_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an application record",
)
def delete_application_endpoint(
    application_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    delete_application(db, current_user.id, application_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{application_id}/follow-ups",
    response_model=FollowUpResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a follow-up reminder to an application",
)
def create_follow_up_endpoint(
    application_id: UUID,
    payload: FollowUpCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FollowUpResponse:
    return FollowUpResponse.model_validate(create_follow_up(db, current_user.id, application_id, payload))


@router.get(
    "/{application_id}/follow-ups",
    response_model=list[FollowUpResponse],
    summary="List follow-ups for an application",
)
def list_follow_ups_endpoint(
    application_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[FollowUpResponse]:
    return [FollowUpResponse.model_validate(r) for r in list_follow_ups(db, current_user.id, application_id)]


@router.patch(
    "/{application_id}/follow-ups/{followup_id}",
    response_model=FollowUpResponse,
    summary="Update or complete a follow-up",
)
def patch_follow_up_endpoint(
    application_id: UUID,
    followup_id: UUID,
    payload: FollowUpUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FollowUpResponse:
    return FollowUpResponse.model_validate(
        update_follow_up(db, current_user.id, application_id, followup_id, payload)
    )


@router.post(
    "/{application_id}/interviews",
    response_model=InterviewResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an interview round to an application",
)
def create_interview_endpoint(
    application_id: UUID,
    payload: InterviewCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InterviewResponse:
    return InterviewResponse.model_validate(create_interview(db, current_user.id, application_id, payload))


@router.get(
    "/{application_id}/interviews",
    response_model=list[InterviewResponse],
    summary="List interviews for an application",
)
def list_interviews_endpoint(
    application_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[InterviewResponse]:
    return [InterviewResponse.model_validate(r) for r in list_interviews(db, current_user.id, application_id)]


@router.put(
    "/{application_id}/interviews/{interview_id}",
    response_model=InterviewResponse,
    summary="Update an interview round",
)
def update_interview_endpoint(
    application_id: UUID,
    interview_id: UUID,
    payload: InterviewUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InterviewResponse:
    return InterviewResponse.model_validate(
        update_interview(db, current_user.id, application_id, interview_id, payload)
    )
