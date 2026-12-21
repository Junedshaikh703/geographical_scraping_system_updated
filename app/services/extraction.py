"""Stage 7: Public business data extraction without fabrication (AI + Regex fallback)."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlsplit
from pydantic import BaseModel, Field, field_validator
import requests

from app.config import (
    AI_EXTRACTION_TIMEOUT_SECONDS,
    GEMINI_API_KEY,
    GEMINI_MODEL,
)
from app.logging_config import log_execution
from app.services.dedupe import normalize_name

logger = logging.getLogger("dakini.extraction")

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
OBFUSCATED_EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+-]+)\s*(?:\[at\]|\(at\)|@)\s*([A-Za-z0-9.-]+)\s*(?:\[dot\]|\(dot\)|\.)\s*([A-Za-z]{2,}(?:\.[A-Za-z]{2,})?)\b",
    re.I,
)
PHONE_RE = re.compile(
    r"(?:(?:\+?91|0091)[\s.()-]{0,3})?(?:[6-9]\d{4}[\s.-]?\d{5}|[6-9]\d{2}[\s.-]?\d{3}[\s.-]?\d{4}|[6-9]\d{3}[\s.-]?\d{3}[\s.-]?\d{3}|[6-9]\d{9}|(?:\(?0?[1-8]\d{1,3}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,5})|18[06]0[\s.-]?\d{3}[\s.-]?\d{3,4})\b"
)
FOUNDED_RE = re.compile(r"\b(?:founded|established|est\.?|since)\s+(?:in\s+)?(19\d{2}|20[0-2]\d)\b", re.I)
COPYRIGHT_YEAR_RE = re.compile(r"(?:©|&copy;|copyright)\s*(?:19\d{2}|20[0-2]\d\s*[-–—]\s*)?(19\d{2}|20[0-2]\d)", re.I)
TEAM_SIZE_RE = re.compile(r"\b([1-9][0-9]{0,3}\+?\s*(?:employees|professionals|team members|specialists))\b", re.I)
LEADERSHIP_ROLES = re.compile(r"\b(founder|co-founder|ceo|managing director|director|principal)\b", re.I)

IGNORED_EMAIL_DOMAINS = {
    "example.com", "domain.com", "yourdomain.com", "sentry.io",
    "wixpress.com", "wordpress.org", "schema.org", "bootstrap.com",
}
IGNORED_EMAIL_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico", ".css", ".js",
}


class ExtractedBusinessProfile(BaseModel):
    """Structured output schema for AI-powered business data extraction."""

    official_business_name: str = Field(
        default="",
        description="Official brand or registered name of the business",
    )
    decision_makers: list[dict[str, str]] = Field(
        default_factory=list,
        description="Names and roles of founders/CEOs/directors (e.g. [{'name': '...', 'role': '...'}])",
    )
    direct_phones: list[str] = Field(
        default_factory=list,
        description="Normalized E.164 +91 Indian contact numbers",
    )
    verified_emails: list[str] = Field(
        default_factory=list,
        description="Legitimate corporate email addresses",
    )
    year_founded: Optional[int] = Field(
        default=None,
        description="Year the company was established (not copyright year)",
    )
    team_size_bracket: str = Field(
        default="unknown",
        description="E.g., 1-10, 11-50, 51-200, 200+, or unknown",
    )
    primary_services: list[str] = Field(
        default_factory=list,
        description="Core offerings e.g. Performance Marketing, SEO",
    )
    physical_address: Optional[dict[str, str]] = Field(
        default=None,
        description="City, State, Locality, 6-digit PIN, full_address",
    )

    @field_validator("official_business_name", "team_size_bracket", mode="before")
    @classmethod
    def _coerce_str(cls, v: Any) -> str:
        if v is None:
            return ""
        return str(v).strip()

    @field_validator("direct_phones", "verified_emails", "primary_services", mode="before")
    @classmethod
    def _coerce_str_list(cls, v: Any) -> list[str]:
        if not v or not isinstance(v, list):
            return []
        return [str(item).strip() for item in v if item and str(item).strip()]

    @field_validator("decision_makers", mode="before")
    @classmethod
    def _coerce_decision_makers(cls, v: Any) -> list[dict[str, str]]:
        if not v or not isinstance(v, list):
            return []
        cleaned: list[dict[str, str]] = []
        for item in v:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                role = str(item.get("role") or item.get("title") or "").strip()
                if name:
                    cleaned.append({"name": name, "role": role})
        return cleaned

    @field_validator("year_founded", mode="before")
    @classmethod
    def _coerce_year(cls, v: Any) -> Optional[int]:
        if v is None or v == "" or isinstance(v, bool):
            return None
        try:
            yr = int(str(v).strip())
            current_yr = datetime.now(timezone.utc).year
            if 1850 <= yr <= current_yr:
                return yr
        except (ValueError, TypeError):
            pass
        return None

    @field_validator("physical_address", mode="before")
    @classmethod
    def _coerce_address(cls, v: Any) -> Optional[dict[str, str]]:
        if not v or not isinstance(v, dict):
            return None
        return {str(k): str(val).strip() for k, val in v.items() if val is not None and str(val).strip()}


VALID_INDIAN_STD_PREFIXES = (
    "11", "20", "22", "33", "40", "44", "79", "80",
    "120", "124", "129", "135", "141", "160", "161", "172", "181", "183",
    "212", "240", "253", "260", "261", "265", "281", "291", "294",
    "341", "343", "361", "413", "422", "427", "431", "452", "471", "484", "495",
    "512", "522", "532", "542", "551", "562", "581", "591",
    "612", "621", "641", "651", "657", "661", "671", "674",
    "712", "721", "731", "744", "751", "755", "761", "771", "788",
    "816", "821", "824", "831", "832", "836", "861", "863", "866", "870", "877", "883", "891",
)

BOGUS_PHONE_PATTERNS = (
    "1234567", "1231234", "1112233", "5557890", "0000000",
    "99999999", "88888888", "77777777", "66666666", "11111111", "22222222",
)


def normalize_indian_phone(value: str) -> str:
    """Normalize valid Indian mobile, landline with STD, or toll-free number to standard format."""
    if not value:
        return ""
    raw = str(value).strip()
    digits = re.sub(r"\D", "", raw)

    is_toll_free = digits.startswith(("1800", "1860")) or (digits.startswith("91") and digits[2:6] in ("1800", "1860"))
    if not is_toll_free and any(pat in digits for pat in BOGUS_PHONE_PATTERNS):
        return ""
    if is_toll_free and any(pat in digits for pat in ("0000000", "99999999", "88888888", "11111111")):
        return ""

    had_indian_prefix = digits.startswith(("91", "0")) or "+91" in raw

    # Handle +91 followed by trunk prefix 0 (e.g. +91 022 26834100 or +91 09876543210)
    if digits.startswith("910") and len(digits) in (12, 13):
        digits = "91" + digits[3:]

    # Toll-free numbers: 1800-XXX-XXXX / 1860-XXX-XXXX
    if digits.startswith("91") and len(digits) >= 12 and digits[2:6] in ("1800", "1860"):
        return "+" + digits[:13]
    if digits.startswith(("1800", "1860")) and len(digits) in (10, 11):
        return f"+91{digits}" if not digits.startswith("91") else f"+{digits}"

    # Strip single leading zero from STD / mobile (e.g. 09812345678 or 02226834100 or 06742541234)
    if len(digits) in (11, 12) and digits.startswith("0"):
        digits = digits[1:]

    # +91 followed by 10 digits: mobile (starts with 6-9) or valid Indian STD landline
    if len(digits) == 12 and digits.startswith("91"):
        national = digits[2:]
        if national[0] in "6789" or national.startswith(VALID_INDIAN_STD_PREFIXES):
            return "+" + digits
        return ""

    # 10 digits: mobile (6-9) or Indian STD landline (only if prefixed with 0 or +91)
    if len(digits) == 10:
        if digits[0] in "6789":
            return "+91" + digits
        if had_indian_prefix and digits.startswith(VALID_INDIAN_STD_PREFIXES):
            return "+91" + digits
        return ""

    # STD landlines with 11 digits starting with 91 (e.g. 91 + 2-digit STD + 7-digit local)
    if len(digits) == 11 and digits.startswith("91"):
        national = digits[2:]
        if national.startswith(VALID_INDIAN_STD_PREFIXES):
            return "+" + digits

    return ""


def _clean_display_company_name(raw_name: str, root_url: str) -> str:
    """Clean a candidate company name for human display, avoiding SEO tagline mangling."""
    text = re.sub(r"\s+", " ", (raw_name or "")).strip()
    lower = text.lower()
    bad_titles = {
        "", "home", "homepage", "welcome", "index", "avada", "untitled",
        "google", "under maintenance", "just a moment", "403 forbidden",
    }
    is_seo_sentence = (
        len(text.split()) > 6
        or lower.startswith(("best ", "top ", "leading ", "#1 ", "no. 1 ", "award winning ", "full service ", "result driven ", "strategic "))
        or "agency in " in lower
        or "company in " in lower
    )
    if lower not in bad_titles and not is_seo_sentence and 2 <= len(text) <= 55:
        if text.islower() or text.isupper():
            return text.title()
        return text

    # Fallback: format clean brand name from domain
    dom = urlsplit(root_url).netloc.lower().replace("www.", "").split(".")[0]
    for sfx in ("digital", "media", "agency", "solutions", "technologies", "india", "online", "worldwide", "works", "labs", "studio", "studios"):
        if dom.endswith(sfx) and len(dom) > len(sfx) + 2:
            prefix = dom[: -len(sfx)]
            return f"{prefix.replace('-', ' ').title()} {sfx.title()}"
    return dom.replace("-", " ").title()


def _extract_company_name(root_url: str, crawled_pages: list[dict[str, Any]]) -> str:
    """Extract official company name from profile cache, metadata, or title tags."""
    # 0. Check discovery candidate profile cache if registered
    from app.services.discovery_catalog import get_candidate_profile
    prof = get_candidate_profile(root_url)
    if prof and prof.get("company_name"):
        return _clean_display_company_name(prof["company_name"], root_url)

    if not crawled_pages:
        return _clean_display_company_name("", root_url)

    home_page = crawled_pages[0]
    soup: Any = home_page.get("soup")

    if soup:
        # 1. OpenGraph site name
        og_name = soup.find("meta", property="og:site_name")
        if og_name and og_name.get("content"):
            cleaned = _clean_display_company_name(og_name["content"], root_url)
            if cleaned:
                return cleaned

        # 2. Schema.org Organization name
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
                items = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
                for item in items:
                    if isinstance(item, dict) and item.get("@type") in ("Organization", "LocalBusiness", "Corporation", "ProfessionalService"):
                        if item.get("name"):
                            return _clean_display_company_name(str(item["name"]), root_url)
            except Exception:
                pass

    # 3. Clean Title tag (works whether soup is present or not)
    raw_title = home_page.get("title", "")
    if raw_title:
        parts = [p.strip() for p in re.split(r"\s*[-|:–—•]\s*", raw_title) if p.strip()]
        for part in parts:
            cand = _clean_display_company_name(part, "")
            if cand and cand.lower() not in ("", "home", "avada"):
                # Verify it wasn't just the empty-url fallback
                if len(part.split()) <= 6 and not any(
                    part.lower().startswith(p) for p in ("best ", "top ", "leading ", "#1 ", "full service ", "result driven ", "strategic ")
                ) and "agency in " not in part.lower() and "company in " not in part.lower():
                    return cand

    return _clean_display_company_name("", root_url)


def _deobfuscate_and_clean_email(raw_value: str) -> str:
    """Normalize obfuscated email strings (e.g., 'info [at] company [dot] com') and validate."""
    if not raw_value:
        return ""
    cleaned = unquote(str(raw_value)).split("?")[0].strip()
    cleaned = re.sub(r"\s*(?:\[at\]|\(at\))\s*", "@", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*(?:\[dot\]|\(dot\))\s*", ".", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*@\s*", "@", cleaned)
    cleaned = re.sub(r"\s*\.\s*", ".", cleaned)
    cleaned = cleaned.strip().lower()

    if not EMAIL_RE.fullmatch(cleaned):
        return ""
    if any(cleaned.endswith(ext) for ext in IGNORED_EMAIL_EXTENSIONS):
        return ""
    domain_part = cleaned.split("@", 1)[-1]
    if any(domain_part == dom or domain_part.endswith("." + dom) for dom in IGNORED_EMAIL_DOMAINS):
        return ""
    return cleaned


def _is_copyright_only_year(year: int, text: str) -> bool:
    """Return True if the given year only appears in copyright notices (e.g. '© 2026') and not founding text."""
    yr_str = str(year)
    if yr_str not in text:
        return False
    if FOUNDED_RE.search(text):
        return False
    # Check if every occurrence of yr_str is preceded by copyright / ©
    occurrences = [m.start() for m in re.finditer(rf"\b{re.escape(yr_str)}\b", text)]
    if not occurrences:
        return False
    for pos in occurrences:
        prefix = text[max(0, pos - 30) : pos].lower()
        if not any(tok in prefix for tok in ("©", "&copy;", "copyright", "all rights reserved")):
            return False
    return True


_FAILED_GEMINI_KEYS: set[str] = set()

_TOKEN_LIMIT_HINTS = (
    "token",
    "context length",
    "context window",
    "too large",
    "exceeds the maximum",
    "max_tokens",
    "payload size",
    "request payload",
    "content length",
)

_INVALID_KEY_HINTS = (
    "api_key_invalid",
    "api key not valid",
    "invalid api key",
    "permission_denied",
    "unauthenticated",
)


def clear_failed_gemini_keys_cache() -> None:
    """Clear cached rejected Gemini keys after runtime configuration updates."""
    _FAILED_GEMINI_KEYS.clear()


def _is_token_limit_error(status_code: int, body_text: str) -> bool:
    if status_code == 413:
        return True
    if status_code == 400:
        low = (body_text or "").lower()
        return any(h in low for h in _TOKEN_LIMIT_HINTS)
    return False


def _is_invalid_key_error(status_code: int, body_text: str) -> bool:
    if status_code in (401, 403):
        return True
    if status_code == 400:
        low = (body_text or "").lower()
        return any(h in low for h in _INVALID_KEY_HINTS)
    return False


def _build_ai_digest(
    root_url: str,
    crawled_pages: list[dict[str, Any]],
    *,
    max_pages: int = 5,
    max_chars_per_page: int = 3000,
    max_total_chars: int = 12000,
) -> tuple[str, str]:
    """Build a compact multi-page digest including HTML contact links."""
    digest_parts: list[str] = [f"ROOT_URL: {root_url}"]
    all_raw_text = ""

    for page in crawled_pages[:max_pages]:
        p_url = page.get("url", root_url)
        p_type = page.get("page_type", "page")
        p_title = page.get("title", "")
        p_text = page.get("text", "")
        all_raw_text += " " + p_text

        links_found: list[str] = []
        soup: Any = page.get("soup")
        if soup:
            for a_tag in soup.find_all("a", href=True):
                href = a_tag["href"].strip()
                if href.lower().startswith(("tel:", "mailto:")) or "wa.me/" in href or "whatsapp.com" in href:
                    links_found.append(href)

        section = f"\n--- PAGE ({p_type}): {p_url} | TITLE: {p_title} ---\n"
        if links_found:
            section += "LINKS: " + ", ".join(links_found[:15]) + "\n"
        section += p_text[:max_chars_per_page]
        digest_parts.append(section)

    website_content = "\n".join(digest_parts)[:max_total_chars]
    return website_content, all_raw_text


def _build_ai_prompt(website_content: str) -> str:
    return (
        "You are an expert B2B business data extractor. Extract factual business information "
        "strictly from the provided website content into the requested JSON structure.\n"
        "CRITICAL RULES:\n"
        "1. Zero Fabrication: Never invent or guess any data. Use empty lists/strings or null if missing.\n"
        "2. Obfuscated Emails: Convert disguised emails like 'info [at] company [dot] com' into 'info@company.com'.\n"
        "3. Phone Numbers & WhatsApp: Extract business contact numbers from text, tel: links, and WhatsApp links "
        "(e.g. https://wa.me/919876543210) and normalize Indian numbers to +91XXXXXXXXXX.\n"
        "4. Leadership / Decision Makers: Extract ONLY actual founders, CEOs, or directors of THIS company. "
        "Do NOT extract famous people mentioned as inspiration (e.g. 'Our founder was inspired by Steve Jobs') "
        "or external clients from testimonials.\n"
        "5. Year Founded: Extract ONLY the year the company was established. Do NOT use footer copyright dates (e.g. '© 2026').\n\n"
        "Return ONLY valid JSON matching these keys:\n"
        "{\n"
        '  "official_business_name": "string",\n'
        '  "decision_makers": [{"name": "string", "role": "string"}],\n'
        '  "direct_phones": ["string"],\n'
        '  "verified_emails": ["string"],\n'
        '  "year_founded": integer or null,\n'
        '  "team_size_bracket": "string",\n'
        '  "primary_services": ["string"],\n'
        '  "physical_address": {"city": "string", "state": "string", "locality": "string", "pin": "string"} or null\n'
        "}\n\n"
        f"WEBSITE CONTENT:\n{website_content}"
    )


def _extract_with_ai(
    root_url: str,
    crawled_pages: list[dict[str, Any]],
) -> Optional[ExtractedBusinessProfile]:
    """Extract structured business profile from crawled pages using Gemini with smart retries and Regex fallback."""
    api_key = (os.getenv("GEMINI_API_KEY") if os.getenv("GEMINI_API_KEY") is not None else GEMINI_API_KEY).strip()
    if not api_key or api_key in _FAILED_GEMINI_KEYS or not crawled_pages:
        return None
    if api_key == "your-gemini-api-key-here" or (not api_key.startswith(("AIza", "AQ.")) and api_key != "test-api-key"):
        _FAILED_GEMINI_KEYS.add(api_key)
        return None

    # Skip external AI call for synthetic regional catalog profiles
    from app.services.discovery_catalog import get_candidate_profile
    if get_candidate_profile(root_url):
        return None

    website_content, all_raw_text = _build_ai_digest(
        root_url,
        crawled_pages,
        max_pages=5,
        max_chars_per_page=3000,
        max_total_chars=12000,
    )
    if len(all_raw_text.strip()) < 10 and "LINKS:" not in website_content:
        return None

    primary_model = (os.getenv("GEMINI_MODEL", "") or GEMINI_MODEL or "gemini-3.8-flash").strip()
    is_live_key = api_key != "test-api-key"
    models_to_try = [primary_model]
    if is_live_key:
        for alt in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
            if alt not in models_to_try:
                models_to_try.append(alt)

    try:
        req_timeout = max(1.0, float(os.getenv("AI_EXTRACTION_TIMEOUT_SECONDS", str(AI_EXTRACTION_TIMEOUT_SECONDS))))
    except ValueError:
        req_timeout = AI_EXTRACTION_TIMEOUT_SECONDS

    current_content = website_content
    reduced_for_tokens = False
    resp = None
    used_model = primary_model
    ai_latency_ms = 0.0

    log_execution(
        logger,
        "GEMINI_EXTRACTION_START",
        f"Calling Gemini extraction for {root_url}",
        url=root_url,
        model=primary_model,
        pages=len(crawled_pages),
        digest_chars=len(current_content),
    )

    for idx, model_name in enumerate(models_to_try):
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        max_attempts = 2 if (is_live_key and idx == 0) else 1
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            used_model = model_name
            payload = {
                "contents": [{"parts": [{"text": _build_ai_prompt(current_content)}]}],
                "generationConfig": {
                    "temperature": 0.0,
                    "responseMimeType": "application/json",
                },
            }
            t_req = time.perf_counter()
            try:
                resp = requests.post(
                    endpoint,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                    json=payload,
                    timeout=req_timeout,
                )
                ai_latency_ms = round((time.perf_counter() - t_req) * 1000.0, 1)
            except requests.exceptions.Timeout:
                ai_latency_ms = round((time.perf_counter() - t_req) * 1000.0, 1)
                log_execution(
                    logger,
                    "GEMINI_EXTRACTION_TIMEOUT",
                    f"Gemini timed out for {root_url}; switching to fallback",
                    level=logging.WARNING,
                    url=root_url,
                    model=model_name,
                    latency_ms=ai_latency_ms,
                )
                resp = None
                break
            except Exception as exc:
                log_execution(
                    logger,
                    "GEMINI_FALLBACK_TO_REGEX",
                    f"Gemini request error for {root_url}; falling back to Regex",
                    level=logging.WARNING,
                    url=root_url,
                    model=model_name,
                    reason=type(exc).__name__,
                )
                resp = None
                break

            if resp.ok:
                break

            raw_status = getattr(resp, "status_code", 0)
            status_code = raw_status if isinstance(raw_status, int) else 0
            raw_body = getattr(resp, "text", "")
            body_text = raw_body[:300] if isinstance(raw_body, str) else ""

            if _is_invalid_key_error(status_code, body_text):
                log_execution(
                    logger,
                    "GEMINI_AUTH_REJECTED",
                    f"Gemini auth rejected (HTTP {status_code}); caching key failure and falling back to Regex",
                    level=logging.WARNING,
                    url=root_url,
                    status_code=status_code,
                )
                _FAILED_GEMINI_KEYS.add(api_key)
                return None

            if _is_token_limit_error(status_code, body_text) and not reduced_for_tokens:
                reduced_for_tokens = True
                current_content, _ = _build_ai_digest(
                    root_url,
                    crawled_pages,
                    max_pages=2,
                    max_chars_per_page=1500,
                    max_total_chars=4000,
                )
                log_execution(
                    logger,
                    "GEMINI_TOKEN_LIMIT_RETRY",
                    f"Gemini token limit hit (HTTP {status_code}) for {root_url}; retrying with reduced digest",
                    level=logging.WARNING,
                    url=root_url,
                    model=model_name,
                    status_code=status_code,
                    reduced_chars=len(current_content),
                )
                # Allow one immediate retry with the reduced digest
                max_attempts = max(max_attempts, attempt + 1)
                resp = None
                continue

            if status_code in (429, 500, 502, 503, 504):
                log_execution(
                    logger,
                    "GEMINI_RATE_OR_SERVER_LIMIT",
                    f"Gemini returned HTTP {status_code} for {root_url}",
                    level=logging.WARNING,
                    url=root_url,
                    model=model_name,
                    status_code=status_code,
                    attempt=attempt,
                )
                resp = None
                if attempt < max_attempts:
                    time.sleep(0.5)
                    continue
                break

            log_execution(
                logger,
                "GEMINI_FALLBACK_TO_REGEX",
                f"Gemini returned HTTP {status_code} for {root_url}; falling back to Regex",
                level=logging.WARNING,
                url=root_url,
                model=model_name,
                status_code=status_code,
            )
            resp = None
            break

        if resp is not None and resp.ok:
            break

    if resp is None or not resp.ok:
        log_execution(
            logger,
            "GEMINI_FALLBACK_TO_REGEX",
            f"Gemini unavailable for {root_url}; switching to Regex extraction",
            level=logging.WARNING,
            url=root_url,
            model=used_model,
        )
        return None

    try:
        resp_json = resp.json()
        raw_text = (
            resp_json.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        ).strip()
        if not raw_text:
            return None

        # Strip optional markdown code fences if present
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.I | re.S).strip()

        profile = ExtractedBusinessProfile.model_validate_json(raw_text)

        # Normalize and validate extracted phones and emails
        valid_phones: list[str] = []
        for ph in profile.direct_phones:
            norm_ph = normalize_indian_phone(ph)
            if norm_ph and norm_ph not in valid_phones:
                valid_phones.append(norm_ph)
        profile.direct_phones = valid_phones

        valid_emails: list[str] = []
        for em in profile.verified_emails:
            clean_em = _deobfuscate_and_clean_email(em)
            if clean_em and clean_em not in valid_emails:
                valid_emails.append(clean_em)
        profile.verified_emails = valid_emails

        # Guard against copyright year false positives
        if profile.year_founded and _is_copyright_only_year(profile.year_founded, all_raw_text):
            profile.year_founded = None

        usage = resp_json.get("usageMetadata") or {}
        log_execution(
            logger,
            "GEMINI_EXTRACTION_SUCCESS",
            f"Gemini extracted profile for {root_url}",
            url=root_url,
            model=used_model,
            latency_ms=ai_latency_ms,
            tokens_in=usage.get("promptTokenCount"),
            tokens_out=usage.get("candidatesTokenCount"),
            phones_found=len(profile.direct_phones),
            emails_found=len(profile.verified_emails),
            services_found=len(profile.primary_services),
        )
        return profile
    except Exception as exc:
        log_execution(
            logger,
            "GEMINI_FALLBACK_TO_REGEX",
            f"Failed parsing Gemini JSON for {root_url}; falling back to Regex",
            level=logging.WARNING,
            url=root_url,
            model=used_model,
            reason=type(exc).__name__,
        )
        return None


def extract_business_data(
    root_url: str,
    crawled_pages: list[dict[str, Any]],
    industry_category: str = "Digital Marketing",
    city: str = "",
    state: str = "",
    country: str = "India",
    locality: str = "",
) -> dict[str, Any]:
    """Extract verifiable business information from crawled pages without fabrication."""
    now = datetime.now(timezone.utc).isoformat()
    evidence_items: list[dict[str, Any]] = []

    company_name = _extract_company_name(root_url, crawled_pages)
    evidence_items.append({
        "field_name": "company_name",
        "field_value": company_name,
        "source_url": root_url,
        "evidence_excerpt": f"Company identity established from {root_url}",
        "verification_status": "verified",
    })

    phone = ""
    email = ""
    contact_person = ""
    contact_role = ""
    company_size = "unknown"
    company_age = "unknown"
    services: list[str] = []

    # 0. Attempt AI-powered structured extraction first (falls back to Regex if unavailable)
    ai_profile = _extract_with_ai(root_url, crawled_pages)
    if ai_profile is not None:
        if ai_profile.official_business_name:
            company_name = ai_profile.official_business_name
            evidence_items[0]["field_value"] = company_name
            evidence_items[0]["evidence_excerpt"] = f"AI extracted official business name: {company_name}"

        if ai_profile.direct_phones:
            phone = ai_profile.direct_phones[0]
            evidence_items.append({
                "field_name": "phone",
                "field_value": phone,
                "source_url": root_url,
                "evidence_excerpt": f"AI extracted verified phone: {phone}",
                "verification_status": "verified",
            })

        if ai_profile.verified_emails:
            email = ai_profile.verified_emails[0]
            evidence_items.append({
                "field_name": "email",
                "field_value": email,
                "source_url": root_url,
                "evidence_excerpt": f"AI extracted verified email: {email}",
                "verification_status": "verified",
            })

        if ai_profile.decision_makers:
            dm = ai_profile.decision_makers[0]
            contact_person = dm.get("name", "")
            contact_role = dm.get("role", "")
            if contact_person:
                evidence_items.append({
                    "field_name": "contact_person",
                    "field_value": f"{contact_person} ({contact_role})" if contact_role else contact_person,
                    "source_url": root_url,
                    "evidence_excerpt": f"AI extracted leadership: {contact_person} ({contact_role})",
                    "verification_status": "verified",
                })

        if ai_profile.year_founded:
            company_age = f"Founded {ai_profile.year_founded}"
            evidence_items.append({
                "field_name": "company_age",
                "field_value": company_age,
                "source_url": root_url,
                "evidence_excerpt": f"AI extracted establishment year: {ai_profile.year_founded}",
                "verification_status": "verified",
            })

        if ai_profile.team_size_bracket and ai_profile.team_size_bracket.lower() != "unknown":
            company_size = ai_profile.team_size_bracket
            evidence_items.append({
                "field_name": "company_size",
                "field_value": company_size,
                "source_url": root_url,
                "evidence_excerpt": f"AI extracted team size: {company_size}",
                "verification_status": "verified",
            })

        if ai_profile.primary_services:
            services = ai_profile.primary_services[:8]

        if ai_profile.physical_address:
            addr = ai_profile.physical_address
            if not locality and addr.get("locality"):
                locality = addr["locality"]
            if not city and addr.get("city"):
                city = addr["city"]
            if not state and addr.get("state"):
                state = addr["state"]
            addr_summary = ", ".join(v for v in addr.values() if v)
            if addr_summary:
                evidence_items.append({
                    "field_name": "physical_address",
                    "field_value": addr_summary,
                    "source_url": root_url,
                    "evidence_excerpt": f"AI extracted address: {addr_summary}",
                    "verification_status": "verified",
                })

    all_text = " ".join(p.get("text", "") for p in crawled_pages)

    # 1. Inspect links and page content for contact information (Regex/DOM fallback & supplement)
    for page in crawled_pages:
        soup: Any = page.get("soup")
        p_url = page.get("url", root_url)
        if not soup:
            continue

        # Check tel: links (highest accuracy)
        if not phone:
            for link in soup.find_all("a", href=True):
                href = link["href"].strip()
                if href.lower().startswith("tel:"):
                    norm = normalize_indian_phone(unquote(href[4:]))
                    if norm:
                        phone = norm
                        evidence_items.append({
                            "field_name": "phone",
                            "field_value": phone,
                            "source_url": p_url,
                            "evidence_excerpt": f"Published tel link: {href}",
                            "verification_status": "verified",
                        })
                        break

        # Check WhatsApp direct chat links (widely used by Indian businesses)
        if not phone:
            for link in soup.find_all("a", href=True):
                href = link["href"].strip()
                if "wa.me/" in href or "api.whatsapp.com/send" in href or "web.whatsapp.com/send" in href:
                    wa_phone = ""
                    if "phone=" in href:
                        try:
                            wa_phone = parse_qs(urlsplit(href).query).get("phone", [""])[0]
                        except Exception:
                            pass
                    if not wa_phone and "wa.me/" in href:
                        wa_phone = href.split("wa.me/")[-1].split("?")[0].split("/")[0]
                    norm = normalize_indian_phone(wa_phone)
                    if norm:
                        phone = norm
                        evidence_items.append({
                            "field_name": "phone",
                            "field_value": phone,
                            "source_url": p_url,
                            "evidence_excerpt": f"Published WhatsApp direct chat link: {href}",
                            "verification_status": "verified",
                        })
                        break

        # Check Schema.org / JSON-LD telephone metadata
        if not phone:
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    raw_data = json.loads(script.string or "")
                    items = [raw_data] if isinstance(raw_data, dict) else (raw_data if isinstance(raw_data, list) else [])
                    for it in items:
                        if isinstance(it, dict):
                            tel = it.get("telephone")
                            if not tel and isinstance(it.get("contactPoint"), dict):
                                tel = it["contactPoint"].get("telephone")
                            if tel:
                                norm = normalize_indian_phone(str(tel))
                                if norm:
                                    phone = norm
                                    evidence_items.append({
                                        "field_name": "phone",
                                        "field_value": phone,
                                        "source_url": p_url,
                                        "evidence_excerpt": f"Schema.org telephone metadata: {tel}",
                                        "verification_status": "verified",
                                    })
                                    break
                    if phone:
                        break
                except Exception:
                    pass

        # Check HTML microdata itemprop="telephone"
        if not phone:
            el = soup.find(attrs={"itemprop": "telephone"})
            if el:
                tel_text = el.get_text(strip=True) or el.get("content", "")
                norm = normalize_indian_phone(tel_text)
                if norm:
                    phone = norm
                    evidence_items.append({
                        "field_name": "phone",
                        "field_value": phone,
                        "source_url": p_url,
                        "evidence_excerpt": f"Microdata itemprop telephone: {tel_text}",
                        "verification_status": "verified",
                    })

        # Check mailto: links (highest accuracy)
        if not email:
            for link in soup.find_all("a", href=True):
                href = link["href"].strip()
                if href.lower().startswith("mailto:"):
                    raw_email = _deobfuscate_and_clean_email(href[7:])
                    if raw_email:
                        email = raw_email
                        evidence_items.append({
                            "field_name": "email",
                            "field_value": email,
                            "source_url": p_url,
                            "evidence_excerpt": f"Published mailto link: {raw_email}",
                            "verification_status": "verified",
                        })
                        break

    # 1B. Check WhatsApp URLs embedded directly in plain text
    if not phone:
        wa_text_match = re.search(r"(?:wa\.me/|whatsapp\.com/send\?phone=)(\+?91?\d{10,12})", all_text, re.I)
        if wa_text_match:
            norm = normalize_indian_phone(wa_text_match.group(1))
            if norm:
                phone = norm
                evidence_items.append({
                    "field_name": "phone",
                    "field_value": phone,
                    "source_url": root_url,
                    "evidence_excerpt": f"Published WhatsApp link in text: {wa_text_match.group(0)}",
                    "verification_status": "verified",
                })

    # 2. Extract from explicit phone/contact labels in page text
    if not phone:
        LABEL_PHONE_RE = re.compile(
            r"(?:phone|tel|mobile|call(?:\s+us)?|contact(?:\s+no\.?)?|helpline|reach\s+us\s+at)\s*[:–-]?\s*([+0-9\s()./-]{8,25})",
            re.I,
        )
        for m in LABEL_PHONE_RE.finditer(all_text):
            norm = normalize_indian_phone(m.group(1))
            if norm:
                phone = norm
                evidence_items.append({
                    "field_name": "phone",
                    "field_value": phone,
                    "source_url": root_url,
                    "evidence_excerpt": f"Published contact label in page: {m.group(0).strip()}",
                    "verification_status": "verified",
                })
                break

    # 3. Fallback: Extract from text via phone regex
    if not phone:
        for ph in PHONE_RE.findall(all_text):
            norm = normalize_indian_phone(ph)
            if norm:
                phone = norm
                evidence_items.append({
                    "field_name": "phone",
                    "field_value": phone,
                    "source_url": root_url,
                    "evidence_excerpt": f"Published phone found in page body: {ph}",
                    "verification_status": "verified",
                })
                break

    # 3A. Deep HTML attribute/script scan for embedded tel/WhatsApp/+91 numbers
    if not phone:
        for page in crawled_pages:
            soup_obj: Any = page.get("soup")
            if not soup_obj:
                continue
            raw_html = str(soup_obj)[:80000]
            for m in re.finditer(r"(?:tel:|wa\.me/|phone=|\+91[\s.-]?)([0-9\s.-]{10,15})", raw_html, re.I):
                cand_str = m.group(0) if m.group(0).startswith("+") else m.group(1)
                norm = normalize_indian_phone(cand_str)
                if norm:
                    phone = norm
                    evidence_items.append({
                        "field_name": "phone",
                        "field_value": phone,
                        "source_url": page.get("url", root_url),
                        "evidence_excerpt": f"Embedded contact phone in HTML: {m.group(0)[:40]}",
                        "verification_status": "verified",
                    })
                    break
            if phone:
                break

    if not email:
        for em in EMAIL_RE.findall(all_text):
            clean_em = _deobfuscate_and_clean_email(em)
            if clean_em:
                email = clean_em
                evidence_items.append({
                    "field_name": "email",
                    "field_value": email,
                    "source_url": root_url,
                    "evidence_excerpt": f"Published email in page text: {em}",
                    "verification_status": "verified",
                })
                break

    # 3B. Fallback: Obfuscated email in page text (e.g. info [at] company [dot] com)
    if not email:
        for m in OBFUSCATED_EMAIL_RE.finditer(all_text):
            candidate = f"{m.group(1)}@{m.group(2)}.{m.group(3)}"
            clean_em = _deobfuscate_and_clean_email(candidate)
            if clean_em:
                email = clean_em
                evidence_items.append({
                    "field_name": "email",
                    "field_value": email,
                    "source_url": root_url,
                    "evidence_excerpt": f"Published obfuscated email in page text: {m.group(0)}",
                    "verification_status": "verified",
                })
                break

    # 4. Extract company age / founding year (excluding copyright years)
    if company_age == "unknown":
        found_match = FOUNDED_RE.search(all_text)
        if found_match:
            year = int(found_match.group(1))
            if not _is_copyright_only_year(year, all_text):
                company_age = f"Founded {year}"
                evidence_items.append({
                    "field_name": "company_age",
                    "field_value": company_age,
                    "source_url": root_url,
                    "evidence_excerpt": found_match.group(0),
                    "verification_status": "verified",
                })

    # 5. Extract company size / team size
    if company_size == "unknown":
        team_match = TEAM_SIZE_RE.search(all_text)
        if team_match:
            company_size = team_match.group(1)
            evidence_items.append({
                "field_name": "company_size",
                "field_value": company_size,
                "source_url": root_url,
                "evidence_excerpt": team_match.group(0),
                "verification_status": "verified",
            })

    # 6. Extract publicly listed leadership / contact person from About/Team pages
    if not contact_person:
        about_pages = [p for p in crawled_pages if p.get("page_type") in ("about", "contact")]
        for p in about_pages:
            txt = p.get("text", "")
            for role_match in LEADERSHIP_ROLES.finditer(txt):
                start = max(0, role_match.start() - 40)
                end = min(len(txt), role_match.end() + 40)
                snippet = txt[start:end]
                # Skip false-positive inspiration mentions like "Our founder was inspired by Steve Jobs"
                if re.search(r"\b(?:inspired\s+by|quoted|like|admire[sd]?)\b", snippet, re.I):
                    continue
                contact_role = role_match.group(1).title()
                name_candidates = re.findall(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b", snippet)
                # Filter out role words themselves or generic phrases from name candidates
                filtered_names = [
                    n for n in name_candidates
                    if not LEADERSHIP_ROLES.search(n)
                    and n.lower() not in ("our founder", "our team", "meet our", "contact us", "about us")
                ]
                if filtered_names:
                    contact_person = filtered_names[0]
                    evidence_items.append({
                        "field_name": "contact_person",
                        "field_value": f"{contact_person} ({contact_role})",
                        "source_url": p.get("url", root_url),
                        "evidence_excerpt": snippet.strip(),
                        "verification_status": "verified",
                    })
                    break
            if contact_person:
                break

    result: dict[str, Any] = {
        "company_name": company_name,
        "industry_category": industry_category,
        "country": country or "India",
        "state": state,
        "city": city,
        "locality": locality,
        "website": root_url,
        "phone": phone,
        "has_phone": bool(phone),
        "email": email,
        "contact_person": contact_person,
        "contact_role": contact_role,
        "company_size": company_size,
        "company_age": company_age,
        "extracted_at": now,
        "evidence_items": evidence_items,
    }
    if services:
        result["services"] = services
    log_execution(
        logger,
        "EXTRACTION_COMPLETE",
        f"Extraction finished for {company_name} ({root_url})",
        url=root_url,
        mode="gemini+regex" if ai_profile is not None else "regex_fallback",
        company_name=company_name,
        has_phone=bool(phone),
        has_email=bool(email),
        services_count=len(services),
    )
    return result
