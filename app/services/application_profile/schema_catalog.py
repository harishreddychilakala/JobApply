"""Canonical schema catalog for M14.1 Centralized Application Profile."""

from dataclasses import dataclass

from app.models.application_profile import PROFILE_SECTIONS


@dataclass(frozen=True)
class FieldDefinition:
    field_name: str
    section: str
    label: str
    description: str
    input_type: str = "text"  # text | textarea | select | email | url | number | date
    options: tuple[str, ...] = ()
    is_sensitive: bool = False
    is_country_scoped: bool = False
    is_optional: bool = True
    required_for_completeness: bool = False
    placeholder: str = ""


@dataclass(frozen=True)
class SectionDefinition:
    key: str
    title: str
    description: str
    is_sensitive: bool = False
    is_optional: bool = False


SECTION_DEFINITIONS: tuple[SectionDefinition, ...] = (
    SectionDefinition(
        key="personal_information",
        title="Personal Information",
        description="Core identity and contact details used on job applications.",
        is_sensitive=False,
        is_optional=False,
    ),
    SectionDefinition(
        key="employment_information",
        title="Employment Information",
        description="Current employment status, employer history notes, notice period, and experience.",
        is_sensitive=False,
        is_optional=False,
    ),
    SectionDefinition(
        key="work_authorization",
        title="Work Authorization & Visa Sponsorship",
        description="Country-specific authorization and sponsorship declarations. Never inferred from nationality or location.",
        is_sensitive=True,
        is_optional=False,
    ),
    SectionDefinition(
        key="military_background",
        title="Military Service & Background Declarations",
        description="Protected legal, military, veteran, background check, and consent declarations.",
        is_sensitive=True,
        is_optional=True,
    ),
    SectionDefinition(
        key="referrals_references",
        title="Referrals & Professional References",
        description="Only genuine, confirmed employee referrals and references explicitly provided by you.",
        is_sensitive=False,
        is_optional=True,
    ),
    SectionDefinition(
        key="education_certifications",
        title="Education & Certifications",
        description="Academic credentials, graduation dates, GPA/percentage, and active certifications.",
        is_sensitive=False,
        is_optional=False,
    ),
    SectionDefinition(
        key="preferences_availability",
        title="Job Preferences & Availability",
        description="Start date availability, salary expectations, relocation, and work mode preferences.",
        is_sensitive=False,
        is_optional=False,
    ),
    SectionDefinition(
        key="voluntary_demographics",
        title="Voluntary Demographic Information",
        description="Optional self-identification fields. You may leave these blank or select 'Prefer not to disclose'.",
        is_sensitive=True,
        is_optional=True,
    ),
)

SUPPORTED_COUNTRIES: tuple[tuple[str, str], ...] = (
    ("IN", "India"),
    ("US", "United States"),
    ("GB", "United Kingdom"),
    ("CA", "Canada"),
    ("DE", "Germany"),
    ("AU", "Australia"),
    ("SG", "Singapore"),
    ("IE", "Ireland"),
    ("NL", "Netherlands"),
    ("FR", "France"),
)

COUNTRY_NAME_TO_CODE: dict[str, str] = {
    "in": "IN",
    "ind": "IN",
    "india": "IN",
    "us": "US",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "united states": "US",
    "united states of america": "US",
    "america": "US",
    "gb": "GB",
    "uk": "GB",
    "u.k.": "GB",
    "gbr": "GB",
    "united kingdom": "GB",
    "great britain": "GB",
    "england": "GB",
    "ca": "CA",
    "can": "CA",
    "canada": "CA",
    "de": "DE",
    "deu": "DE",
    "germany": "DE",
    "au": "AU",
    "aus": "AU",
    "australia": "AU",
    "sg": "SG",
    "sgp": "SG",
    "singapore": "SG",
    "ie": "IE",
    "irl": "IE",
    "ireland": "IE",
    "nl": "NL",
    "nld": "NL",
    "netherlands": "NL",
    "fr": "FR",
    "fra": "FR",
    "france": "FR",
}

FIELD_DEFINITIONS: tuple[FieldDefinition, ...] = (
    # 1. Personal Information
    FieldDefinition("full_name", "personal_information", "Full Legal Name", "Legal name as used on applications.", required_for_completeness=True, is_optional=False),
    FieldDefinition("preferred_name", "personal_information", "Preferred Name", "Optional preferred name."),
    FieldDefinition("email", "personal_information", "Primary Email", "Contact email address for applications.", input_type="email", required_for_completeness=True, is_optional=False),
    FieldDefinition("phone_number", "personal_information", "Phone Number", "Phone number with country code.", required_for_completeness=True, is_optional=False, placeholder="+91 ..."),
    FieldDefinition("current_address", "personal_information", "Current Location / Address", "City, state/region, country.", required_for_completeness=True, is_optional=False),
    FieldDefinition("linkedin_url", "personal_information", "LinkedIn URL", "Full public LinkedIn profile URL.", input_type="url"),
    FieldDefinition("github_url", "personal_information", "GitHub URL", "Full GitHub profile URL.", input_type="url"),
    FieldDefinition("portfolio_url", "personal_information", "Portfolio / Website URL", "Personal website or portfolio URL.", input_type="url"),
    # 2. Employment Information
    FieldDefinition("employment_status", "employment_information", "Current Employment Status", "Current role or student status.", input_type="select", options=("Student", "Fresher / Recent Graduate", "Employed Full-Time", "Employed Part-Time", "Intern", "Self-Employed / Freelance", "Not Currently Employed"), required_for_completeness=True, is_optional=False),
    FieldDefinition("current_company", "employment_information", "Current / Most Recent Company", "Leave blank if no prior employment."),
    FieldDefinition("current_title", "employment_information", "Current / Most Recent Title", "Leave blank if no prior employment."),
    FieldDefinition("years_of_experience", "employment_information", "Total Years of Experience", "Accurate numeric total (0 for freshers/students).", required_for_completeness=True, is_optional=False, placeholder="0"),
    FieldDefinition("notice_period", "employment_information", "Notice Period", "Exact notice period or 'Immediate'.", required_for_completeness=True, is_optional=False, placeholder="Immediate / 30 days"),
    FieldDefinition("prior_employment_summary", "employment_information", "Employment History Notes", "Optional verified summary notes.", input_type="textarea"),
    # 3. Work Authorization & Visa Sponsorship
    FieldDefinition("work_authorized", "work_authorization", "Authorized to Work in Country", "Country-specific legal work authorization. Never inferred from nationality or location.", input_type="select", options=("Yes", "No"), is_sensitive=True, is_country_scoped=True, required_for_completeness=True, is_optional=False),
    FieldDefinition("requires_sponsorship", "work_authorization", "Requires Visa Sponsorship", "Country-specific sponsorship requirement.", input_type="select", options=("Yes", "No"), is_sensitive=True, is_country_scoped=True, required_for_completeness=True, is_optional=False),
    FieldDefinition("visa_status", "work_authorization", "Current Visa / Permit Status", "Optional country-specific visa/permit label.", is_sensitive=True, is_country_scoped=True),
    FieldDefinition("citizenship_country", "work_authorization", "Country of Citizenship", "Stored strictly for explicit questions; never used to infer work authorization.", is_sensitive=True),
    # 4. Military Service & Background Declarations
    FieldDefinition("military_service", "military_background", "Have You Ever Served in the Military?", "Explicitly confirmed military service declaration.", input_type="select", options=("Yes", "No"), is_sensitive=True, required_for_completeness=True),
    FieldDefinition("veteran_status", "military_background", "Protected Veteran Status", "Optional protected veteran self-identification.", input_type="select", options=("I am not a protected veteran", "I identify as one or more classifications of protected veteran", "Prefer not to disclose"), is_sensitive=True),
    FieldDefinition("background_check_consent", "military_background", "Background Check Consent", "Consent to standard employer background checks when required.", input_type="select", options=("Yes", "No"), is_sensitive=True, required_for_completeness=True),
    FieldDefinition("security_clearance", "military_background", "Active Security Clearance", "Only confirm 'Yes' if you hold a current active clearance.", input_type="select", options=("Yes", "No"), is_sensitive=True),
    FieldDefinition("criminal_history_disclosure", "military_background", "Criminal History / Conviction Disclosure", "Sensitive legal disclosure. Always requires explicit owner confirmation.", input_type="select", options=("Yes", "No"), is_sensitive=True),
    FieldDefinition("non_compete_agreement", "military_background", "Bound by Non-Compete / Restrictive Covenant?", "Confirm whether an active non-compete applies.", input_type="select", options=("Yes", "No"), is_sensitive=True),
    FieldDefinition("legal_accuracy_consent", "military_background", "Accuracy & Data Processing Consent", "Confirm accuracy of submitted statements and employer data consent.", input_type="select", options=("Yes", "No"), is_sensitive=True),
    # 5. Referrals & Professional References
    FieldDefinition("has_general_reference", "referrals_references", "Can Provide Professional References?", "Whether verified references are available upon request.", input_type="select", options=("Yes", "No", "Upon request")),
    FieldDefinition("professional_references", "referrals_references", "Professional References Details", "Only genuine, consenting references (name, role, org, contact).", input_type="textarea"),
    # 6. Education & Certifications
    FieldDefinition("highest_degree", "education_certifications", "Highest Degree", "e.g., B.Tech, B.S., M.S., MCA.", required_for_completeness=True, is_optional=False),
    FieldDefinition("education_specialization", "education_certifications", "Major / Specialization", "e.g., Computer Science, AI & ML.", required_for_completeness=True, is_optional=False),
    FieldDefinition("university_name", "education_certifications", "Institution / University", "Official institution name.", required_for_completeness=True, is_optional=False),
    FieldDefinition("graduation_year", "education_certifications", "Graduation Year (or Expected)", "Four-digit year.", input_type="number", required_for_completeness=True, is_optional=False),
    FieldDefinition("gpa_or_percentage", "education_certifications", "GPA / CGPA / Percentage", "Exact value from transcript, if shared."),
    FieldDefinition("certifications_summary", "education_certifications", "Verified Certifications", "Only earned certifications with issuer and year.", input_type="textarea"),
    # 7. Job Preferences & Availability
    FieldDefinition("earliest_start_date", "preferences_availability", "Earliest Start Date / Availability", "Date or phrase such as 'Immediately' or 'June 2027'.", required_for_completeness=True, is_optional=False),
    FieldDefinition("willing_to_relocate", "preferences_availability", "Willing to Relocate?", "Explicit relocation answer.", input_type="select", options=("Yes", "No", "Open to discussion"), required_for_completeness=True, is_optional=False),
    FieldDefinition("work_mode_preference", "preferences_availability", "Preferred Work Mode", "Remote, Hybrid, On-site, or Flexible.", input_type="select", options=("Remote", "Hybrid", "On-site", "Flexible"), required_for_completeness=True, is_optional=False),
    FieldDefinition("salary_expectation", "preferences_availability", "Salary / Compensation Expectations", "Exact range and currency.", required_for_completeness=True, is_optional=False, placeholder="e.g., INR 800000 - 1200000 per year"),
    FieldDefinition("employment_type_preference", "preferences_availability", "Preferred Employment Types", "e.g., Internship, Full-Time."),
    FieldDefinition("preferred_locations", "preferences_availability", "Preferred Work Locations", "Comma-separated cities or countries."),
    FieldDefinition("how_did_you_hear", "preferences_availability", "Default Source Answer ('How did you hear?')", "e.g., Company career page / Job board."),
    # 8. Voluntary Demographic Information
    FieldDefinition("gender", "voluntary_demographics", "Gender", "Optional voluntary self-identification.", input_type="select", options=("Male", "Female", "Non-binary", "Self-describe", "Prefer not to disclose"), is_sensitive=True),
    FieldDefinition("race_ethnicity", "voluntary_demographics", "Race / Ethnicity", "Optional voluntary self-identification.", is_sensitive=True),
    FieldDefinition("disability_status", "voluntary_demographics", "Disability Status", "Optional voluntary self-identification.", input_type="select", options=("Yes, I have a disability (or previously had a disability)", "No, I do not have a disability", "Prefer not to disclose"), is_sensitive=True),
    FieldDefinition("lgbtq_status", "voluntary_demographics", "LGBTQ+ Self-Identification", "Optional voluntary self-identification.", input_type="select", options=("Yes", "No", "Prefer not to disclose"), is_sensitive=True),
)

FIELD_BY_NAME: dict[str, FieldDefinition] = {f.field_name: f for f in FIELD_DEFINITIONS}
FIELDS_BY_SECTION: dict[str, list[FieldDefinition]] = {s: [] for s in PROFILE_SECTIONS}
for _field in FIELD_DEFINITIONS:
    FIELDS_BY_SECTION[_field.section].append(_field)


def normalize_country_code(raw: str | None) -> str:
    """Normalize a country name or ISO code to uppercase 2-letter ISO code where known."""
    if not raw or not isinstance(raw, str):
        return ""
    cleaned = raw.strip().lower()
    if not cleaned:
        return ""
    if cleaned in COUNTRY_NAME_TO_CODE:
        return COUNTRY_NAME_TO_CODE[cleaned]
    if len(cleaned) == 2 and cleaned.isalpha():
        return cleaned.upper()
    return cleaned.upper()[:10]
