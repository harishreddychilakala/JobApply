"""Safe text/HTML sanitization, normalization, URL checks, and deduplication fingerprints."""

from datetime import datetime, timezone
from hashlib import sha256
import html
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_TRACKING_PARAM_PREFIXES = ("utm_", "ref", "gh_src", "lever-source", "ashby_jid")


def sanitize_description(raw: str | None, max_chars: int = 8000) -> str | None:
    """Convert HTML job descriptions to safe, clean plain text."""
    if not raw:
        return None
    text = html.unescape(raw)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|h[1-6]|tr)>", "\n", text, flags=re.IGNORECASE)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _MULTI_SPACE_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    text = _MULTI_NEWLINE_RE.sub("\n\n", text).strip()
    if not text:
        return None
    return text[:max_chars]


def validate_external_url(raw_url: str | None) -> str | None:
    """Allow only absolute http/https external URLs."""
    if not raw_url or not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned[:1000]


def canonicalize_url(raw_url: str | None) -> str:
    """Normalize a URL by removing tracking query params and fragments for deduplication."""
    safe = validate_external_url(raw_url)
    if not safe:
        return ""
    parsed = urlparse(safe)
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not any(k.lower().startswith(prefix) for prefix in _TRACKING_PARAM_PREFIXES)
    ]
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            "",
            urlencode(sorted(filtered_query)),
            "",
        )
    )


def parse_iso_datetime(value: object) -> datetime | None:
    """Parse ISO-8601 strings or Unix millisecond timestamps into UTC datetimes."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # Lever sometimes uses millisecond timestamps for createdAt.
        timestamp = value / 1000.0 if value > 10_000_000_000 else float(value)
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if cleaned.endswith("Z"):
            cleaned = f"{cleaned[:-1]}+00:00"
        try:
            dt = datetime.fromisoformat(cleaned)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def normalize_workplace_type(
    raw_value: str | None = None,
    *,
    is_remote: bool | None = None,
    location: str | None = None,
    title: str | None = None,
) -> str:
    """Map provider workplace flags/text to remote | hybrid | onsite | unknown."""
    if is_remote is True:
        return "remote"
    combined = " ".join(part for part in (raw_value, location, title) if part).lower()
    if "hybrid" in combined:
        return "hybrid"
    if "remote" in combined or "work from home" in combined or "wfh" in combined:
        return "remote"
    if any(token in combined for token in ("on-site", "onsite", "in-office", "in office")):
        return "onsite"
    return "unknown"


def normalize_employment_type(raw_value: str | None = None, *, title: str | None = None) -> str | None:
    """Normalize provider employment types into consistent snake_case tokens."""
    text = f"{raw_value or ''} {title or ''}".lower()
    if any(tok in text for tok in ("intern", "internship", "co-op", "coop")):
        return "internship"
    if any(tok in text for tok in ("full_time", "full-time", "fulltime", "full time", "permanent")):
        return "full_time"
    if any(tok in text for tok in ("part_time", "part-time", "parttime", "part time")):
        return "part_time"
    if any(tok in text for tok in ("contract", "freelance", "temporary", "temp")):
        return "contract"
    if "fellow" in text:
        return "fellowship"
    return None


def infer_experience_level(title: str | None) -> str | None:
    """Detect explicit seniority labels from job title only."""
    lower = (title or "").lower()
    if any(tok in lower for tok in ("intern", "internship", "co-op")):
        return "internship"
    if any(tok in lower for tok in ("junior", "jr.", "entry level", "new grad", "graduate")):
        return "entry_level"
    if any(tok in lower for tok in ("staff", "principal", "distinguished")):
        return "staff_principal"
    if any(tok in lower for tok in ("senior", "sr.", "sr ", "lead")):
        return "senior"
    return None


def _norm_token(value: str | None) -> str:
    return _NON_ALNUM_RE.sub(" ", (value or "").strip().lower()).strip()


def build_dedup_key(company_name: str, title: str, location: str | None) -> str:
    """Compute a stable SHA-256 fingerprint for cross-source deduplication."""
    raw = f"{_norm_token(company_name)}|{_norm_token(title)}|{_norm_token(location)}"
    return sha256(raw.encode("utf-8")).hexdigest()


def matches_search_filters(
    title: str,
    description: str | None,
    location: str | None,
    employment_type: str | None,
    workplace_type: str,
    keywords: list[str],
    preferred_locations: list[str],
    preferred_employment_types: list[str],
    preferred_workplace_types: list[str],
) -> bool:
    """Apply client-side filtering for public ATS boards that return all active postings."""
    haystack = f"{title} {description or ''}".lower()
    if keywords:
        if not any(kw.lower() in haystack for kw in keywords if kw.strip()):
            return False

    if preferred_locations:
        loc_lower = (location or "").lower()
        if not any(
            loc.lower() in loc_lower or (loc.lower() == "remote" and workplace_type == "remote")
            for loc in preferred_locations
            if loc.strip()
        ):
            return False

    if preferred_employment_types:
        norm_emp = (employment_type or "").lower()
        allowed = {
            normalize_employment_type(item) or item.lower().replace("-", "_").replace(" ", "_")
            for item in preferred_employment_types
        }
        if norm_emp and norm_emp not in allowed:
            return False

    if preferred_workplace_types:
        allowed_wp = {item.lower().replace("-", "").replace(" ", "") for item in preferred_workplace_types}
        norm_wp = workplace_type.lower().replace("-", "")
        if norm_wp != "unknown" and norm_wp not in allowed_wp:
            return False

    return True
