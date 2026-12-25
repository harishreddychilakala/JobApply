"""Answer Intelligence Service for M14.1.

Classifies ATS application questions across wording variations and retrieves ONLY
explicitly confirmed owner answers from the centralized application profile and
genuine referral records. Never guesses, infers work authorization from nationality
or location, fabricates referrals, or treats empty fields as confirmed negatives.
"""

from dataclasses import dataclass
import logging
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.application_profile import (
    ApplicationProfileAnswer,
    ApplicationReferralRecord,
)
from app.services.application_profile.schema_catalog import (
    COUNTRY_NAME_TO_CODE,
    FIELD_BY_NAME,
    normalize_country_code,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuestionIntent:
    section: str | None
    field_name: str | None
    is_sensitive: bool
    needs_country: bool = False
    is_referral: bool = False
    referral_detail: str = "yes_no"  # yes_no | name | email
    detected_country: str = ""
    confidence: str = "high"  # high | none


@dataclass(frozen=True)
class AnswerResolution:
    status: str  # answered | needs_user_input | needs_user_confirmation
    answer_text: str | None
    confirmation_status: str | None
    source: str | None
    section: str | None
    field_name: str | None
    country_scope: str
    is_sensitive: bool
    reason: str
    allow_autonomous_reuse: bool = False


# Ordered patterns from most specific to most general.
_INTENT_RULES: list[tuple[re.Pattern[str], str, str, bool, bool]] = [
    # Referrals (handled specially against genuine ApplicationReferralRecord rows)
    (re.compile(r"\b(referrer|referring employee|employee who referred)\b.*\b(email|e-mail)\b", re.I), "referrals_references", "__referral_email__", False, False),
    (re.compile(r"\b(who referred you|referrer'?s?\s*name|referring employee'?s?\s*name|name of (the )?(employee|person) who referred)\b", re.I), "referrals_references", "__referral_name__", False, False),
    (re.compile(r"\b(were you referred|referred by (an |any )?employee|have a referral|employee referral|did someone refer you)\b", re.I), "referrals_references", "__referral_yes_no__", False, False),
    (re.compile(r"\b(professional reference|provide references|contact references)\b", re.I), "referrals_references", "has_general_reference", False, False),
    # Work Authorization & Visa Sponsorship (strictly country-scoped)
    (re.compile(r"\b(require|need|seeking)\b.{0,40}\b(sponsorship|visa sponsor|work visa|h-?1b|immigration sponsor)\b|\bvisa sponsorship\b|\bsponsorship now or in the future\b", re.I), "work_authorization", "requires_sponsorship", True, True),
    (re.compile(r"\b(legally authorized|authorized to work|eligible to work|right to work|work authorization|work permit|unrestricted work rights)\b", re.I), "work_authorization", "work_authorized", True, True),
    (re.compile(r"\b(visa status|current visa|immigration status|work permit type)\b", re.I), "work_authorization", "visa_status", True, True),
    (re.compile(r"\b(country of citizenship|citizenship)\b", re.I), "work_authorization", "citizenship_country", True, False),
    # Military, Veteran & Background Declarations (sensitive)
    (re.compile(r"\b(ever served in (the )?military|military service|served in (the )?armed forces|active duty)\b", re.I), "military_background", "military_service", True, False),
    (re.compile(r"\b(protected veteran|veteran status|military veteran)\b", re.I), "military_background", "veteran_status", True, False),
    (re.compile(r"\b(background check|background screening|criminal background check|pre-?employment screening)\b", re.I), "military_background", "background_check_consent", True, False),
    (re.compile(r"\b(security clearance|secret clearance|active clearance)\b", re.I), "military_background", "security_clearance", True, False),
    (re.compile(r"\b(convicted of a|criminal history|felony|misdemeanor|criminal record)\b", re.I), "military_background", "criminal_history_disclosure", True, False),
    (re.compile(r"\b(non-?compete|non-?solicitation|restrictive covenant)\b", re.I), "military_background", "non_compete_agreement", True, False),
    (re.compile(r"\b(confirm accuracy|certify that.{0,30}(true|accurate)|data processing consent|privacy consent|employer data consent)\b", re.I), "military_background", "legal_accuracy_consent", True, False),
    # Voluntary Demographics (sensitive)
    (re.compile(r"\b(gender|gender identity)\b", re.I), "voluntary_demographics", "gender", True, False),
    (re.compile(r"\b(race|ethnicity|ethnic origin|hispanic or latino)\b", re.I), "voluntary_demographics", "race_ethnicity", True, False),
    (re.compile(r"\b(disability|disabled|handicap|self-?identify.{0,20}disabilit)\b", re.I), "voluntary_demographics", "disability_status", True, False),
    (re.compile(r"\b(lgbtq|sexual orientation)\b", re.I), "voluntary_demographics", "lgbtq_status", True, False),
    # Employment Information
    (re.compile(r"\b(notice period|how much notice|required notice)\b", re.I), "employment_information", "notice_period", False, False),
    (re.compile(r"\b(years of experience|how many years.{0,25}experience|total experience)\b", re.I), "employment_information", "years_of_experience", False, False),
    (re.compile(r"\b(current employment status|currently employed)\b", re.I), "employment_information", "employment_status", False, False),
    (re.compile(r"\b(current company|current employer|most recent employer|most recent company)\b", re.I), "employment_information", "current_company", False, False),
    (re.compile(r"\b(current (job )?title|most recent (job )?title)\b", re.I), "employment_information", "current_title", False, False),
    # Preferences & Availability
    (re.compile(r"\b(earliest start date|when can you start|available to start|availability|start date)\b", re.I), "preferences_availability", "earliest_start_date", False, False),
    (re.compile(r"\b(willing to relocate|open to relocation|relocate for this role)\b", re.I), "preferences_availability", "willing_to_relocate", False, False),
    (re.compile(r"\b(salary expectations?|expected salary|desired compensation|desired salary|compensation expectations?)\b", re.I), "preferences_availability", "salary_expectation", False, False),
    (re.compile(r"\b(work mode|remote.{0,10}hybrid|hybrid.{0,10}on-?site)\b", re.I), "preferences_availability", "work_mode_preference", False, False),
    (re.compile(r"\b(how did you hear about|where did you hear about|referral source)\b", re.I), "preferences_availability", "how_did_you_hear", False, False),
    # Education & Certifications
    (re.compile(r"\b(highest degree|highest level of education|degree earned|education level)\b", re.I), "education_certifications", "highest_degree", False, False),
    (re.compile(r"\b(graduation year|year of graduation|expected graduation)\b", re.I), "education_certifications", "graduation_year", False, False),
    (re.compile(r"\b(university|college|institution attended|school name)\b", re.I), "education_certifications", "university_name", False, False),
    (re.compile(r"\b(major|specialization|field of study)\b", re.I), "education_certifications", "education_specialization", False, False),
    (re.compile(r"\b(gpa|cgpa|grade point|percentage)\b", re.I), "education_certifications", "gpa_or_percentage", False, False),
    (re.compile(r"\b(certifications?|licenses?)\b", re.I), "education_certifications", "certifications_summary", False, False),
    # Personal Information
    (re.compile(r"\b(full name|legal name|first and last name)\b", re.I), "personal_information", "full_name", False, False),
    (re.compile(r"\b(preferred name)\b", re.I), "personal_information", "preferred_name", False, False),
    (re.compile(r"\b(email address|e-mail address|primary email|^email$)\b", re.I), "personal_information", "email", False, False),
    (re.compile(r"\b(phone number|mobile number|telephone|contact number|^phone$)\b", re.I), "personal_information", "phone_number", False, False),
    (re.compile(r"\b(linkedin)\b", re.I), "personal_information", "linkedin_url", False, False),
    (re.compile(r"\b(github)\b", re.I), "personal_information", "github_url", False, False),
    (re.compile(r"\b(portfolio|personal website|website url)\b", re.I), "personal_information", "portfolio_url", False, False),
    (re.compile(r"\b(current address|current location|where are you currently located|city and country)\b", re.I), "personal_information", "current_address", False, False),
]


def _detect_country_in_text(text: str) -> str:
    lowered = text.lower()
    # Sort longest names first so "united states of america" matches before "america".
    for name in sorted(COUNTRY_NAME_TO_CODE.keys(), key=len, reverse=True):
        if len(name) <= 2:
            # Only match short 2-letter codes when explicitly uppercased (avoid matching English "in"!).
            if re.search(rf"\b{re.escape(name.upper())}\b", text):
                return COUNTRY_NAME_TO_CODE[name]
        else:
            if re.search(rf"\b{re.escape(name)}\b", lowered):
                return COUNTRY_NAME_TO_CODE[name]
    return ""


def classify_question_intent(question_text: str) -> QuestionIntent:
    """Classify an ATS question into a canonical profile field and sensitivity flag."""
    cleaned = (question_text or "").strip()
    if not cleaned:
        return QuestionIntent(None, None, is_sensitive=False, confidence="none")

    detected_country = _detect_country_in_text(cleaned)
    for pattern, section, field_name, is_sensitive, needs_country in _INTENT_RULES:
        if pattern.search(cleaned):
            if field_name.startswith("__referral_"):
                detail = field_name.removeprefix("__referral_").removesuffix("__")
                return QuestionIntent(
                    section=section,
                    field_name="referral_record",
                    is_sensitive=False,
                    needs_country=False,
                    is_referral=True,
                    referral_detail=detail,
                    detected_country=detected_country,
                    confidence="high",
                )
            return QuestionIntent(
                section=section,
                field_name=field_name,
                is_sensitive=is_sensitive,
                needs_country=needs_country,
                detected_country=detected_country,
                confidence="high",
            )

    return QuestionIntent(None, None, is_sensitive=False, confidence="none")


def _resolve_referral(
    db: Session,
    user_id: int,
    company_name: str | None,
    detail: str,
) -> AnswerResolution:
    cleaned_company = (company_name or "").strip()
    if not cleaned_company:
        return AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=None,
            source=None,
            section="referrals_references",
            field_name="referral_record",
            country_scope="",
            is_sensitive=False,
            reason="Company name is required to check genuine employee referrals; refusing to guess.",
        )

    stmt = (
        select(ApplicationReferralRecord)
        .where(
            ApplicationReferralRecord.user_id == user_id,
            func.lower(ApplicationReferralRecord.company_name) == cleaned_company.lower(),
        )
        .order_by(ApplicationReferralRecord.updated_at.desc())
        .limit(1)
    )
    record = db.scalar(stmt)
    if record is None:
        return AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=None,
            source=None,
            section="referrals_references",
            field_name="referral_record",
            country_scope="",
            is_sensitive=False,
            reason="No confirmed referral record found for this company. Never fabricates referrals or assumes an answer.",
        )

    if record.confirmation_status != "confirmed":
        return AnswerResolution(
            status="needs_user_confirmation",
            answer_text=None,
            confirmation_status=record.confirmation_status,
            source="referral_record",
            section="referrals_references",
            field_name="referral_record",
            country_scope="",
            is_sensitive=False,
            reason="A referral record exists for this company but has not been confirmed by the owner.",
        )

    if detail == "email":
        if record.referrer_email and record.referrer_email.strip():
            return AnswerResolution(
                status="answered",
                answer_text=record.referrer_email.strip(),
                confirmation_status="confirmed",
                source="referral_record",
                section="referrals_references",
                field_name="referral_record",
                country_scope="",
                is_sensitive=False,
                reason="Confirmed employee referral email matched company.",
                allow_autonomous_reuse=True,
            )
        return AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status="confirmed",
            source="referral_record",
            section="referrals_references",
            field_name="referral_record",
            country_scope="",
            is_sensitive=False,
            reason="Confirmed referral exists, but referrer email is missing.",
        )

    if detail == "name":
        return AnswerResolution(
            status="answered",
            answer_text=record.referrer_name.strip(),
            confirmation_status="confirmed",
            source="referral_record",
            section="referrals_references",
            field_name="referral_record",
            country_scope="",
            is_sensitive=False,
            reason="Confirmed employee referrer name matched company.",
            allow_autonomous_reuse=True,
        )

    return AnswerResolution(
        status="answered",
        answer_text=f"Yes - referred by {record.referrer_name.strip()}",
        confirmation_status="confirmed",
        source="referral_record",
        section="referrals_references",
        field_name="referral_record",
        country_scope="",
        is_sensitive=False,
        reason="Confirmed genuine employee referral matched company.",
        allow_autonomous_reuse=True,
    )


def resolve_application_answer(
    db: Session,
    user_id: int,
    question_text: str,
    *,
    country_code: str | None = None,
    company_name: str | None = None,
) -> AnswerResolution:
    """Resolve an ATS application question strictly from confirmed profile data."""
    intent = classify_question_intent(question_text)
    if intent.confidence == "none" or not intent.field_name:
        logger.debug("app_profile.resolve_unclassified user_id=%s", user_id)
        return AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=None,
            source=None,
            section=None,
            field_name=None,
            country_scope="",
            is_sensitive=False,
            reason="Question intent is ambiguous or unsupported; owner input required.",
        )

    if intent.is_referral:
        res = _resolve_referral(db, user_id, company_name, intent.referral_detail)
        logger.debug(
            "app_profile.resolve_referral user_id=%s status=%s",
            user_id,
            res.status,
        )
        return res

    # Country-specific work authorization / sponsorship: NEVER infer from nationality or location.
    scope = ""
    if intent.needs_country:
        # Prefer explicit country mentioned in question text; otherwise use caller-supplied job country.
        scope = normalize_country_code(intent.detected_country or country_code)
        if not scope:
            return AnswerResolution(
                status="needs_user_input",
                answer_text=None,
                confirmation_status=None,
                source=None,
                section=intent.section,
                field_name=intent.field_name,
                country_scope="",
                is_sensitive=True,
                reason="Country scope is required for work authorization and sponsorship questions; refusing to infer from nationality or location.",
            )

    row = db.scalar(
        select(ApplicationProfileAnswer)
        .where(
            ApplicationProfileAnswer.user_id == user_id,
            ApplicationProfileAnswer.field_name == intent.field_name,
            ApplicationProfileAnswer.country_scope == scope,
        )
        .limit(1)
    )

    field_def = FIELD_BY_NAME.get(intent.field_name)
    is_sensitive = bool(
        intent.is_sensitive
        or (field_def and field_def.is_sensitive)
        or (row and row.is_sensitive)
    )

    if row is None:
        return AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=None,
            source=None,
            section=intent.section,
            field_name=intent.field_name,
            country_scope=scope,
            is_sensitive=is_sensitive,
            reason=(
                f"No saved answer for '{intent.field_name}' in country '{scope}'. Empty fields are never treated as negative."
                if scope
                else f"No saved answer for '{intent.field_name}'. Empty fields are never treated as negative."
            ),
        )

    cstatus = row.confirmation_status
    raw_val = (row.value_text or "").strip()

    if cstatus == "unknown":
        res = AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=cstatus,
            source="application_profile",
            section=row.section,
            field_name=row.field_name,
            country_scope=scope,
            is_sensitive=is_sensitive,
            reason="Field is explicitly marked as unknown; owner input required.",
        )
    elif cstatus == "prefer_not_to_disclose":
        display_val = "Prefer not to disclose"
        if is_sensitive and not row.allow_autonomous_reuse:
            res = AnswerResolution(
                status="needs_user_confirmation",
                answer_text=display_val,
                confirmation_status=cstatus,
                source="application_profile",
                section=row.section,
                field_name=row.field_name,
                country_scope=scope,
                is_sensitive=is_sensitive,
                reason="Marked 'Prefer not to disclose'; owner confirmation required before autonomous reuse.",
                allow_autonomous_reuse=False,
            )
        else:
            res = AnswerResolution(
                status="answered",
                answer_text=display_val,
                confirmation_status=cstatus,
                source="application_profile",
                section=row.section,
                field_name=row.field_name,
                country_scope=scope,
                is_sensitive=is_sensitive,
                reason="Owner selected 'Prefer not to disclose'.",
                allow_autonomous_reuse=row.allow_autonomous_reuse,
            )
    elif cstatus == "not_applicable":
        display_val = "Not applicable"
        if is_sensitive and not row.allow_autonomous_reuse:
            res = AnswerResolution(
                status="needs_user_confirmation",
                answer_text=display_val,
                confirmation_status=cstatus,
                source="application_profile",
                section=row.section,
                field_name=row.field_name,
                country_scope=scope,
                is_sensitive=is_sensitive,
                reason="Marked 'Not applicable'; owner confirmation required before autonomous reuse.",
                allow_autonomous_reuse=False,
            )
        else:
            res = AnswerResolution(
                status="answered",
                answer_text=display_val,
                confirmation_status=cstatus,
                source="application_profile",
                section=row.section,
                field_name=row.field_name,
                country_scope=scope,
                is_sensitive=is_sensitive,
                reason="Owner selected 'Not applicable'.",
                allow_autonomous_reuse=row.allow_autonomous_reuse,
            )
    elif not raw_val:
        res = AnswerResolution(
            status="needs_user_input",
            answer_text=None,
            confirmation_status=cstatus,
            source="application_profile",
            section=row.section,
            field_name=row.field_name,
            country_scope=scope,
            is_sensitive=is_sensitive,
            reason="Answer value is empty; empty fields are never treated as confirmed negative answers.",
        )
    elif cstatus == "unconfirmed":
        res = AnswerResolution(
            status="needs_user_confirmation",
            answer_text=raw_val,
            confirmation_status=cstatus,
            source="application_profile",
            section=row.section,
            field_name=row.field_name,
            country_scope=scope,
            is_sensitive=is_sensitive,
            reason="Saved value exists but is unconfirmed; owner confirmation required.",
            allow_autonomous_reuse=False,
        )
    elif is_sensitive and not row.allow_autonomous_reuse:
        res = AnswerResolution(
            status="needs_user_confirmation",
            answer_text=raw_val,
            confirmation_status=cstatus,
            source="application_profile",
            section=row.section,
            field_name=row.field_name,
            country_scope=scope,
            is_sensitive=True,
            reason="Sensitive declaration is confirmed but not authorized for autonomous reuse.",
            allow_autonomous_reuse=False,
        )
    else:
        res = AnswerResolution(
            status="answered",
            answer_text=raw_val,
            confirmation_status=cstatus,
            source="application_profile",
            section=row.section,
            field_name=row.field_name,
            country_scope=scope,
            is_sensitive=is_sensitive,
            reason="Retrieved confirmed owner answer from Application Profile.",
            allow_autonomous_reuse=row.allow_autonomous_reuse,
        )

    logger.debug(
        "app_profile.resolve user_id=%s section=%s field=%s country=%s status=%s confirm=%s sensitive=%s",
        user_id,
        res.section,
        res.field_name,
        res.country_scope,
        res.status,
        res.confirmation_status,
        res.is_sensitive,
    )
    return res
