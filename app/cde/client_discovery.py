"""Client Discovery Engine: discover, verify, enrich, and chain a target company's clients.

Given a target company (e.g. a digital agency, IT vendor, or B2B service provider), this module:
1. Crawls the company's website prioritizing /clients, /portfolio, /case-studies, /testimonials, /work, and /about.
2. Extracts verifiable client signals from:
   - Case-study & testimonial text blocks
   - Client logo <img> metadata (alt, title, cleaned filenames inside client/brand sections)
   - Outbound links to client websites on portfolio/client pages
3. Filters out technology/certification badges (Google Partner, Meta, AWS, WordPress, Shopify, etc.)
   and the target company's own brand/domain.
4. Optionally runs Gemini AI structured extraction (strictly evidence-gated against crawled content)
   and merges with deterministic extraction for zero-fabrication reliability.
5. Enriches any discovered client via Dakini's public-web discovery + website crawler + extraction
   into the master `companies` table, and optionally launches a full CDE qualification run on that client.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag
from pydantic import BaseModel, Field

from app.logging_config import log_execution

cd_logger = logging.getLogger("dakini.cde.client_discovery")

from app.config import DATABASE_PATH
from app.services.crawler import crawl_website
from app.services.extraction import extract_business_data
from app.services.persistence import (
    get_discovered_client,
    save_companies_batch,
    save_discovered_clients,
    update_discovered_client_enrichment,
)
from app.services.scoring import score_lead
from app.services.validation import validate_lead

from .llm import LLMProvider, LLMUnavailable, NullProvider

logger = logging.getLogger("dakini.client_discovery")

# Section markers indicating a DOM container showcases clients, brands, case studies, or testimonials
CLIENT_SECTION_RE = re.compile(
    r"\b(our\s+clients?|clients?|trusted\s+by|brands?\s+we\s+work|our\s+brands?|featured\s+clients?|"
    r"portfolio|case\s+stud(?:y|ies)|our\s+work|featured\s+work|testimonials?|who\s+we\s+work\s+with|"
    r"companies\s+we|worked\s+with|partners?|customers?|success\s+stories)\b",
    re.I,
)

# Technology platforms, social networks, certifications, and generic UI labels that must NEVER be reported as clients
NOISE_BRAND_TOKENS: set[str] = {
    "google", "google partner", "google premier partner", "google ads", "google analytics",
    "google cloud", "google workspace", "meta", "meta business partner", "facebook",
    "instagram", "linkedin", "twitter", "x", "youtube", "whatsapp", "pinterest", "snapchat",
    "tiktok", "reddit", "quora", "medium", "github", "gitlab", "bitbucket", "behance", "dribbble",
    "clutch", "goodfirms", "designrush", "trustpilot", "g2", "capterra", "glassdoor", "ambitionbox",
    "justdial", "indiamart", "sulekha", "yellow pages", "yelp",
    "wordpress", "shopify", "shopify plus", "shopify partner", "woocommerce", "magento", "webflow",
    "wix", "squarespace", "drupal", "joomla", "hubspot", "salesforce", "zoho", "zoho partner",
    "mailchimp", "klaviyo", "activecampaign", "marketo", "semrush", "ahrefs", "moz", "hotjar",
    "mixpanel", "segment", "amplitude", "tableau", "power bi", "looker",
    "aws", "amazon web services", "azure", "microsoft azure", "cloudflare", "digitalocean",
    "vercel", "netlify", "heroku", "docker", "kubernetes", "firebase", "supabase", "mongodb",
    "stripe", "razorpay", "payu", "cashfree", "paypal", "paytm", "phonepe", "instamojo",
    "react", "reactjs", "angular", "vue", "nextjs", "next.js", "nodejs", "node.js", "python",
    "django", "flask", "fastapi", "laravel", "php", "java", "flutter", "swift", "kotlin",
    "figma", "adobe", "photoshop", "illustrator", "canva", "sketch", "blender",
    "iso", "iso 9001", "iso 27001", "soc 2", "gdpr", "dpdp", "ssl", "dmca", "msme", "startup india",
    "award", "winner", "badge", "certified", "certification", "rating", "stars", "review",
    "logo", "icon", "image", "banner", "hero", "background", "bg", "placeholder", "avatar",
    "arrow", "chevron", "menu", "close", "search", "phone", "email", "location", "map", "home",
    "about", "contact", "services", "blog", "careers", "privacy", "terms", "sitemap", "login",
    "client", "clients", "client logo", "brand", "brand logo", "partner", "partner logo",
    "customer", "testimonial", "case study", "portfolio", "work", "project", "read more",
    "view more", "learn more", "get started", "book a call", "contact us", "visit website",
    "contact sales", "talk to sales", "book a demo", "book demo", "request a demo", "request demo",
    "schedule a demo", "schedule demo", "schedule a call", "get a demo", "try for free", "try free",
    "try now", "start free", "sign up", "sign in", "log in", "login", "register", "pricing",
    "partner program", "become a partner", "apply now", "join us", "join now", "watch demo",
    "watch video", "read case study", "view case study", "see all", "view all", "know more",
    "api docs", "documentation", "docs", "changelog", "status", "support", "help center",
}

NOISE_DOMAINS: set[str] = {
    "facebook.com", "fb.com", "instagram.com", "linkedin.com", "twitter.com", "x.com",
    "youtube.com", "youtu.be", "wa.me", "whatsapp.com", "api.whatsapp.com", "t.me", "telegram.me",
    "pinterest.com", "tiktok.com", "reddit.com", "medium.com", "github.com", "behance.net",
    "dribbble.com", "vimeo.com", "google.com", "goo.gl", "maps.google.com", "g.page",
    "play.google.com", "apps.apple.com", "apple.com", "calendly.com", "cal.com", "acuityscheduling.com",
    "typeform.com", "forms.gle", "docs.google.com", "drive.google.com", "notion.so", "notion.site",
    "airtable.com", "loom.com", "zoom.us", "meet.google.com", "discord.gg", "discord.com", "slack.com",
    "ycombinator.com", "producthunt.com", "crunchbase.com", "wellfound.com", "angel.co",
    "clutch.co", "goodfirms.co", "designrush.com", "trustpilot.com", "g2.com", "capterra.com",
    "glassdoor.com", "glassdoor.co.in", "ambitionbox.com", "justdial.com", "indiamart.com", "sulekha.com",
    "wordpress.org", "wordpress.com", "wix.com", "shopify.com", "webflow.com", "squarespace.com",
    "cloudflare.com", "hubspot.com", "zoho.com", "salesforce.com", "razorpay.com", "stripe.com",
    "intercom.com", "zendesk.com", "freshdesk.com", "w3.org", "schema.org", "creativecommons.org",
    "wikipedia.org",
}

AVATAR_SRC_RE = re.compile(
    r"(?:avatars\.githubusercontent\.com|pbs\.twimg\.com|gravatar\.com|lh3\.googleusercontent\.com|"
    r"/avatars?/|/profile[-_]?pic|/users?/|/author[-_]?|avatar|profile)",
    re.I,
)

CTA_PATH_RE = re.compile(
    r"/(?:book|demo|schedule|meeting|partner-program|contact|signup|sign-up|login|register|pricing|apply|careers|docs|blog)(?:/|$|-)",
    re.I,
)

GENERIC_FILENAME_RE = re.compile(
    r"^(?:img|image|pic|photo|logo|client|brand|partner|slide|slider|banner|hero|icon|thumb|"
    r"thumbnail|untitled|screenshot|asset|vector|group|frame|rectangle|ellipse|mask|layer|"
    r"whatsapp\s+image|dsc|pxl|copy|final|new|test)[\s_-]*\d*$",
    re.I,
)

CAMPAIGN_CAPTION_RE = re.compile(
    r"\b(?:campaign|awareness|influencer|metaverse|repositioning|comeback|launch|film|video|"
    r"strategy|emojis?|streamline|noto|illustration|icon|thumbnail|cover|banner|poster|creative)\b",
    re.I,
)

# Patterns for testimonial/case-study attributions in text
TESTIMONIAL_ATTR_RE = re.compile(
    r"(?:—|–|-|,)\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s*,\s*"
    r"(?:Founder|Co-Founder|CEO|CTO|COO|CMO|VP|Head\s+of\s+[A-Za-z &]+|Director|Managing\s+Director|Manager|Owner|Partner)\s+"
    r"(?:at|of|,)\s+([A-Z][A-Za-z0-9&.'\-\s]{1,45}?)(?:[.!|\n]|$)"
)

CASE_STUDY_FOR_RE = re.compile(
    r"(?:case\s+study\s*[:\-–—]\s*|how\s+we\s+(?:helped|grew|scaled|built|redesigned|transformed)\s+|"
    r"project\s+for\s+|client\s*[:\-–—]\s*)([A-Z][A-Za-z0-9&.'\-]+(?:\s+[A-Z0-9][A-Za-z0-9&.'\-]+){0,3})",
)


def _host_of(url: str) -> str:
    if not url:
        return ""
    try:
        return urlsplit(url if "//" in url else f"https://{url}").netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


def _clean_brand_candidate(raw: str) -> str:
    """Clean raw alt/filename/anchor text into a human-readable company name."""
    text = (raw or "").strip()
    if not text:
        return ""
    # Reject social/GitHub handles (e.g. @amansrivstv) and email addresses
    if text.startswith("@") or "@" in text:
        return ""
    # Strip file extensions and common logo suffixes
    text = re.sub(r"\.(?:png|jpe?g|webp|svg|gif|avif|ico|bmp)$", "", text, flags=re.I)
    text = re.sub(r"^(?:client|brand|partner|customer|logo)[\s_-]+", "", text, flags=re.I)
    text = re.sub(r"[\s_-]+(?:logo|client|brand|partner|icon|white|black|dark|light|color|colour|png|svg|webp|small|large|final|\d{2,4}x\d{2,4}|\d+)$", "", text, flags=re.I)
    text = re.sub(r"[_\-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" |•·—–-,:;()[]!.?")
    if not text or len(text) < 2 or len(text) > 60:
        return ""
    # Reject 2-letter strings unless originally an uppercase acronym (e.g. HP, LG, EY)
    if len(text) == 2 and not raw.strip().isupper():
        return ""
    # Reject strings that are purely numbers or hashes
    if re.fullmatch(r"[\d\s.\-_]+", text) or re.fullmatch(r"[0-9a-f]{8,}", text, re.I):
        return ""
    if GENERIC_FILENAME_RE.match(text):
        return ""
    if len(text.split()) > 5:
        return ""
    # Title-case all-lower or all-upper multi-char strings (keep short acronyms like LIC, HDFC, TVS)
    if text.islower() or (text.isupper() and len(text) > 5):
        text = text.title()
    return text


def _is_noise_or_self(candidate: str, target_company: str, target_host: str, candidate_url: str = "") -> bool:
    norm = _norm_key(candidate)
    if not norm or len(norm) < 2:
        return True
    if norm in NOISE_BRAND_TOKENS:
        return True
    # Check if any exact noise token or compliance/certification badge dominates the string
    for tok in (
        "google partner", "meta business", "shopify partner", "iso 9001", "iso 27001",
        "all rights reserved", "copyright", "privacy policy", "terms of",
        "compliant", "compliance", "certified", "certification", "dpdp", "gdpr", "hipaa", "soc 2", "soc2", "pci dss",
    ):
        if tok in norm:
            return True
    # Filter out generic CTA / navigation phrases
    words = norm.split()
    if words and words[0] in {
        "click", "view", "read", "learn", "get", "book", "schedule", "download", "explore",
        "contact", "talk", "request", "watch", "try", "start", "join", "apply", "sign", "log",
        "our", "the", "best", "top", "why", "how", "what", "who",
    }:
        return True
    # Exclude target company itself
    target_norm = _norm_key(target_company)
    if target_norm and (norm == target_norm or (len(norm) >= 4 and (norm in target_norm or target_norm in norm))):
        return True
    target_stem = target_host.split(".")[0] if target_host else ""
    if target_stem and len(target_stem) >= 4 and norm.replace(" ", "") == target_stem:
        return True
    if candidate_url:
        cand_host = _host_of(candidate_url)
        if not cand_host or cand_host == target_host or cand_host.endswith("." + target_host):
            return True
        if any(cand_host == nd or cand_host.endswith("." + nd) for nd in NOISE_DOMAINS):
            return True
        try:
            if CTA_PATH_RE.search(urlsplit(candidate_url).path or ""):
                return True
        except Exception:
            pass
    return False


def _container_is_client_section(tag: Tag) -> bool:
    """Check if an HTML element or its nearest section/div ancestor looks like a client/portfolio showcase."""
    cur: Tag | None = tag
    for _ in range(5):
        if cur is None or not isinstance(cur, Tag):
            break
        attrs_blob = " ".join(
            [
                str(cur.get("id") or ""),
                " ".join(cur.get("class") or []) if isinstance(cur.get("class"), list) else str(cur.get("class") or ""),
                str(cur.get("aria-label") or ""),
            ]
        )
        if CLIENT_SECTION_RE.search(attrs_blob):
            return True
        # Check direct heading inside this container
        heading = cur.find(["h1", "h2", "h3", "h4", "h5"])
        if heading and len(heading.get_text(" ", strip=True)) < 90:
            if CLIENT_SECTION_RE.search(heading.get_text(" ", strip=True)):
                return True
        cur = cur.parent if isinstance(cur.parent, Tag) else None
    return False


def _extract_dom_signals(
    crawled_pages: list[dict[str, Any]],
    target_company: str,
    target_website: str,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Extract deterministic client signals and compact text digests from crawled pages."""
    target_host = _host_of(target_website)
    deterministic_clients: list[dict[str, Any]] = []
    llm_digests: list[dict[str, str]] = []

    for page in crawled_pages:
        p_url = page.get("url") or target_website
        p_type = page.get("page_type") or "page"
        p_title = page.get("title") or ""
        p_text = page.get("text") or ""
        soup: BeautifulSoup | None = page.get("soup")

        is_client_page = p_type == "case_studies" or bool(CLIENT_SECTION_RE.search(p_url + " " + p_title))
        logo_hints: list[str] = []
        link_hints: list[str] = []

        if soup is not None:
            # 1. Client logo <img> metadata inside client/portfolio sections (or on dedicated client pages)
            for img in soup.find_all("img"):
                if not is_client_page and not _container_is_client_section(img):
                    continue
                alt = (img.get("alt") or "").strip()
                title = (img.get("title") or "").strip()
                src = (img.get("src") or img.get("data-src") or img.get("data-lazy-src") or "").strip()
                img_cls = " ".join(img.get("class") or []) if isinstance(img.get("class"), list) else str(img.get("class") or "")
                # Skip user/author/social avatars (GitHub, Twitter/X, Gravatar, @handles)
                if alt.startswith("@") or title.startswith("@") or AVATAR_SRC_RE.search(src + " " + img_cls):
                    continue
                filename = src.split("?")[0].rstrip("/").split("/")[-1] if src else ""

                raw_label = alt or title or filename
                snippet = f"Client logo on {p_type} page (alt={alt!r}, file={filename!r})"

                # If alt is a descriptive campaign caption (e.g. "iQOO Internet Therapy influencer campaign"),
                # pass it to the LLM digest so Gemini extracts the clean brand name, instead of emitting raw caption.
                if alt and (len(alt.split()) > 4 or CAMPAIGN_CAPTION_RE.search(alt)):
                    if not re.search(r"\b(?:emoji|streamline|noto|icon|arrow|chevron)\b", alt, re.I):
                        logo_hints.append(f"caption={alt[:120]!r} (page={p_url})")
                    continue

                cand = _clean_brand_candidate(raw_label)
                if not cand or CAMPAIGN_CAPTION_RE.search(cand) or _is_noise_or_self(cand, target_company, target_host):
                    continue

                # Check if image is wrapped in an outbound link to the client's website
                parent_a = img.find_parent("a", href=True)
                ext_url = ""
                if parent_a:
                    href = (parent_a.get("href") or "").strip()
                    if href.startswith(("http://", "https://")) and not _is_noise_or_self(cand, target_company, target_host, href):
                        ext_url = href

                logo_hints.append(f"{cand} (url={ext_url or 'none'}, proof={snippet})")
                deterministic_clients.append({
                    "client_name": cand,
                    "client_website": ext_url,
                    "client_industry": "",
                    "service_provided": "",
                    "relationship_type": "client",
                    "evidence_type": "client_logo",
                    "evidence_url": p_url,
                    "evidence_snippet": snippet[:280],
                    "confidence": 0.72 if alt else 0.58,
                })

            # 2. Outbound client/portfolio links
            for a_tag in soup.find_all("a", href=True):
                href = (a_tag.get("href") or "").strip()
                if not href.startswith(("http://", "https://")):
                    continue
                if not is_client_page and not _container_is_client_section(a_tag):
                    continue
                cand_host = _host_of(href)
                if not cand_host or cand_host == target_host or cand_host.endswith("." + target_host):
                    continue
                if any(cand_host == nd or cand_host.endswith("." + nd) for nd in NOISE_DOMAINS):
                    continue

                anchor_txt = a_tag.get_text(" ", strip=True)
                cand = _clean_brand_candidate(anchor_txt)
                if not cand:
                    # Derive clean brand from external domain stem
                    stem = cand_host.split(".")[0]
                    cand = _clean_brand_candidate(stem)
                if not cand or _is_noise_or_self(cand, target_company, target_host, href):
                    continue

                snippet = f"Outbound portfolio/client link: {anchor_txt or cand} -> {href}"
                link_hints.append(f"{cand} -> {href}")
                deterministic_clients.append({
                    "client_name": cand,
                    "client_website": href,
                    "client_industry": "",
                    "service_provided": "",
                    "relationship_type": "case_study" if "case" in p_url.lower() else "client",
                    "evidence_type": "portfolio_link",
                    "evidence_url": p_url,
                    "evidence_snippet": snippet[:280],
                    "confidence": 0.78,
                })

        # 3. Testimonial & Case-study text patterns
        chunks = re.split(r"\s*\|\s*|\n+", p_text)
        relevant_lines: list[str] = []
        for chunk in chunks:
            line = re.sub(r"\s+", " ", chunk).strip()
            if len(line) < 20 or len(line) > 500:
                continue
            if is_client_page or CLIENT_SECTION_RE.search(line):
                relevant_lines.append(line)

            for m in TESTIMONIAL_ATTR_RE.finditer(line):
                comp_raw = _clean_brand_candidate(m.group(2))
                if comp_raw and not _is_noise_or_self(comp_raw, target_company, target_host):
                    deterministic_clients.append({
                        "client_name": comp_raw,
                        "client_website": "",
                        "client_industry": "",
                        "service_provided": "",
                        "relationship_type": "testimonial",
                        "evidence_type": "testimonial",
                        "evidence_url": p_url,
                        "evidence_snippet": line[:280],
                        "confidence": 0.84,
                    })

            for m in CASE_STUDY_FOR_RE.finditer(line):
                comp_raw = _clean_brand_candidate(m.group(1))
                if comp_raw and not _is_noise_or_self(comp_raw, target_company, target_host):
                    deterministic_clients.append({
                        "client_name": comp_raw,
                        "client_website": "",
                        "client_industry": "",
                        "service_provided": "",
                        "relationship_type": "case_study",
                        "evidence_type": "case_study_text",
                        "evidence_url": p_url,
                        "evidence_snippet": line[:280],
                        "confidence": 0.80,
                    })

        # Build compact LLM digest for this page (keep concise for fast Gemini responses)
        digest_parts: list[str] = []
        if logo_hints:
            digest_parts.append("CLIENT LOGO / CAPTION HINTS: " + "; ".join(logo_hints[:20]))
        if link_hints:
            digest_parts.append("PORTFOLIO LINKS: " + "; ".join(link_hints[:15]))
        if relevant_lines:
            digest_parts.append("RELEVANT TEXT:\n" + "\n".join(relevant_lines[:10]))
        elif is_client_page and p_text:
            digest_parts.append("PAGE TEXT:\n" + p_text[:1200])

        if digest_parts:
            llm_digests.append({
                "url": p_url,
                "page_type": p_type,
                "title": p_title,
                "content": "\n".join(digest_parts)[:1600],
            })

    return deterministic_clients, llm_digests


class _LLMClientItem(BaseModel):
    client_name: str
    client_website: str = ""
    client_industry: str = ""
    service_provided: str = ""
    relationship_type: str = "client"
    evidence_type: str = "case_study_text"
    evidence_url: str = ""
    evidence_snippet: str = ""
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)


class _LLMClientBatch(BaseModel):
    clients: list[_LLMClientItem] = Field(default_factory=list)


def _llm_extract_clients(
    llm: LLMProvider | None,
    target_company: str,
    target_website: str,
    digests: list[dict[str, str]],
    all_evidence_blob: str,
) -> tuple[list[dict[str, Any]], str | None]:
    """Use configured LLM (e.g., Gemini 3.8 Flash) to structure client records strictly from crawled evidence."""
    if llm is None or isinstance(llm, NullProvider) or not digests:
        return [], None

    target_host = _host_of(target_website)
    known_urls = {d["url"] for d in digests}
    default_url = digests[0]["url"]

    pages_block = "\n\n".join(
        f"=== PAGE ({d['page_type']}): {d['url']} | {d['title']} ===\n{d['content']}"
        for d in digests[:5]
    )[:7500]

    system_msg = (
        "You are a strict factual B2B client intelligence analyst. "
        "Extract ONLY real client/customer companies that the target company serves, strictly from the provided website evidence. "
        "NEVER fabricate client names or URLs. "
        "NEVER include technology platforms, ad networks, certifications, or tools (e.g., Google, Meta, Facebook, AWS, Shopify, WordPress, HubSpot, ISO, Razorpay, Clutch) as clients. "
        "NEVER include the target company itself. "
        "For relationship_type use one of: client, case_study, testimonial, partner. "
        "For evidence_type use one of: case_study_text, testimonial, client_logo, portfolio_link. "
        "Include service_provided and client_industry ONLY when supported by the text, otherwise leave empty."
    )
    user_msg = (
        f"Target Company: {target_company} ({target_website})\n"
        f"Crawled Evidence:\n{pages_block}\n\n"
        "Return up to 25 verified client companies served by the target company."
    )

    try:
        batch = llm.structured(_LLMClientBatch, system_msg, user_msg)
    except LLMUnavailable as exc:
        return [], f"LLM client extraction skipped: {exc}"
    except Exception as exc:
        return [], f"LLM client extraction error: {exc}"

    evidence_lower = all_evidence_blob.lower()
    verified: list[dict[str, Any]] = []
    for item in batch.clients[:25]:
        name = _clean_brand_candidate(item.client_name)
        if not name or _is_noise_or_self(name, target_company, target_host):
            continue
        # Anti-hallucination check: name (or its primary word) must exist in the crawled evidence/hints
        name_low = name.lower()
        name_compact = re.sub(r"[^a-z0-9]", "", name_low)
        evidence_compact = re.sub(r"[^a-z0-9]", "", evidence_lower)
        if name_low not in evidence_lower and (len(name_compact) < 4 or name_compact not in evidence_compact):
            continue

        c_web = (item.client_website or "").strip()
        if c_web:
            if not c_web.startswith(("http://", "https://")):
                c_web = ""
            elif _is_noise_or_self(name, target_company, target_host, c_web):
                c_web = ""
            elif _host_of(c_web) not in evidence_lower:
                # Never allow an LLM-invented URL that wasn't in the crawled content
                c_web = ""

        ev_url = item.evidence_url if item.evidence_url in known_urls else default_url
        rel = item.relationship_type if item.relationship_type in ("client", "case_study", "testimonial", "partner") else "client"
        ev_type = item.evidence_type if item.evidence_type in ("case_study_text", "testimonial", "client_logo", "portfolio_link") else "case_study_text"
        verified.append({
            "client_name": name,
            "client_website": c_web,
            "client_industry": (item.client_industry or "").strip()[:80],
            "service_provided": (item.service_provided or "").strip()[:140],
            "relationship_type": rel,
            "evidence_type": ev_type,
            "evidence_url": ev_url,
            "evidence_snippet": (item.evidence_snippet or f"Verified client mention for {name} on {ev_url}").strip()[:280],
            "confidence": round(min(0.95, max(0.3, float(item.confidence))), 2),
        })

    return verified, None


def _merge_client_records(
    llm_clients: list[dict[str, Any]],
    det_clients: list[dict[str, Any]],
    extraction_method: str,
    llm_succeeded: bool = False,
) -> list[dict[str, Any]]:
    """Merge and deduplicate LLM + deterministic client records.

    When the LLM succeeded and returned verified clients, trust the LLM's semantic judgment
    to exclude non-client UI elements, and use deterministic records only to enrich those
    LLM-verified clients (e.g. attaching verified outbound URLs) rather than blindly adding noise.
    """
    merged: dict[str, dict[str, Any]] = {}

    def _upsert(rec: dict[str, Any], from_llm: bool, enrich_only: bool = False) -> None:
        key = _norm_key(rec["client_name"])
        if not key:
            return
        if key not in merged:
            if enrich_only:
                return
            merged[key] = {**rec, "extraction_method": extraction_method if from_llm else "deterministic"}
            return
        cur = merged[key]
        # Prefer richer fields without losing verified links or quotes
        if not cur.get("client_website") and rec.get("client_website"):
            cur["client_website"] = rec["client_website"]
        if not cur.get("client_industry") and rec.get("client_industry"):
            cur["client_industry"] = rec["client_industry"]
        if not cur.get("service_provided") and rec.get("service_provided"):
            cur["service_provided"] = rec["service_provided"]
        if float(rec.get("confidence", 0)) > float(cur.get("confidence", 0)):
            cur["confidence"] = rec["confidence"]
            if rec.get("evidence_snippet"):
                cur["evidence_snippet"] = rec["evidence_snippet"]
                cur["evidence_url"] = rec.get("evidence_url") or cur.get("evidence_url", "")
                cur["evidence_type"] = rec.get("evidence_type") or cur.get("evidence_type", "")
        if from_llm:
            cur["extraction_method"] = extraction_method

    for r in llm_clients:
        _upsert(r, from_llm=True)
    # If Gemini ran and cleanly returned clients, enrich them from deterministic links/logos
    # without dumping low-precision deterministic guesses Gemini intentionally skipped.
    enrich_only = bool(llm_succeeded and llm_clients)
    for r in det_clients:
        _upsert(r, from_llm=False, enrich_only=enrich_only)

    out = list(merged.values())
    out.sort(key=lambda x: (-float(x.get("confidence", 0.0)), x.get("client_name", "").lower()))
    return out


def discover_company_clients(
    company: str,
    website: str,
    *,
    company_id: str = "",
    parent_cde_run_id: str = "",
    max_pages: int = 8,
    use_llm: bool = True,
    llm: LLMProvider | None = None,
    tenant_id: str = "default",
    db_path: str = DATABASE_PATH,
    crawl_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the full Client Discovery flow for a target company and persist discovered clients."""
    clean_company = (company or "").strip()
    clean_website = (website or "").strip()
    if not clean_company or not clean_website:
        raise ValueError("Both 'company' and 'website' are required for client discovery.")

    log_execution(
        cd_logger,
        "CLIENT_DISCOVERY_STARTED",
        f"Starting client discovery for {clean_company}",
        company=clean_company,
        website=clean_website,
        max_pages=max_pages,
        llm_provider=getattr(llm, "name", "none") if use_llm else "disabled",
    )

    crawler = crawl_fn or crawl_website
    try:
        crawl_res = crawler(
            clean_website,
            max_pages=max(1, min(15, int(max_pages))),
            priority_types=("case_studies", "about"),
        )
    except TypeError:
        # Support custom test stubs that only accept (url, max_pages=...)
        crawl_res = crawler(clean_website, max_pages=max(1, min(15, int(max_pages))))

    crawled_pages = crawl_res.get("crawled_pages") or []
    warnings: list[str] = []
    if crawl_res.get("status") not in (None, "completed"):
        warnings.append(crawl_res.get("error") or f"Crawl status: {crawl_res.get('status')}")

    if not crawled_pages:
        return {
            "parent_company": clean_company,
            "parent_website": clean_website,
            "parent_company_id": company_id,
            "parent_cde_run_id": parent_cde_run_id,
            "pages_crawled": 0,
            "crawled_urls": [],
            "extraction_method": "none",
            "llm_calls": 0,
            "llm_input_tokens": 0,
            "llm_output_tokens": 0,
            "clients_discovered": 0,
            "clients": [],
            "warnings": warnings or ["No pages could be crawled from the target website."],
        }

    det_clients, digests = _extract_dom_signals(crawled_pages, clean_company, clean_website)

    # Build full evidence verification corpus (all crawled text + logo/link hints)
    evidence_blob = "\n".join(
        [p.get("text") or "" for p in crawled_pages]
        + [d["content"] for d in digests]
    )

    llm_clients: list[dict[str, Any]] = []
    llm_calls = 0
    llm_in = 0
    llm_out = 0
    extraction_method = "deterministic"

    if use_llm and llm is not None and not isinstance(llm, NullProvider):
        c0, in0, out0 = llm.usage.calls, llm.usage.input_tokens, llm.usage.output_tokens
        llm_clients, llm_warn = _llm_extract_clients(llm, clean_company, clean_website, digests, evidence_blob)
        llm_calls = max(0, llm.usage.calls - c0)
        llm_in = max(0, llm.usage.input_tokens - in0)
        llm_out = max(0, llm.usage.output_tokens - out0)
        if llm_warn:
            warnings.append(llm_warn)
        elif llm_calls > 0:
            extraction_method = "gemini+deterministic" if llm.name == "gemini" else f"{llm.name}+deterministic"

    merged_clients = _merge_client_records(
        llm_clients,
        det_clients,
        extraction_method,
        llm_succeeded=(llm_calls > 0),
    )

    saved_clients = save_discovered_clients(
        parent_company_name=clean_company,
        parent_website=clean_website,
        clients=merged_clients,
        parent_company_id=company_id,
        parent_cde_run_id=parent_cde_run_id,
        tenant_id=tenant_id,
        db_path=db_path,
    )

    log_execution(
        cd_logger,
        "CLIENT_DISCOVERY_COMPLETE",
        f"Client discovery finished for {clean_company} ({len(saved_clients)} clients)",
        company=clean_company,
        pages_crawled=len(crawled_pages),
        extraction_method=extraction_method,
        llm_calls=llm_calls,
        tokens_in=llm_in,
        tokens_out=llm_out,
        clients_discovered=len(saved_clients),
        warnings=warnings[:3],
    )

    return {
        "parent_company": clean_company,
        "parent_website": clean_website,
        "parent_company_id": company_id,
        "parent_cde_run_id": parent_cde_run_id,
        "pages_crawled": len(crawled_pages),
        "crawled_urls": [p.get("url") for p in crawled_pages if p.get("url")],
        "extraction_method": extraction_method,
        "llm_calls": llm_calls,
        "llm_input_tokens": llm_in,
        "llm_output_tokens": llm_out,
        "clients_discovered": len(saved_clients),
        "clients": saved_clients,
        "warnings": warnings,
    }


def _resolve_client_website(client_name: str, city: str = "") -> str:
    """Resolve a discovered client's official website via Dakini's public-web discovery gateway + direct domain check."""
    name_tokens = [t for t in _norm_key(client_name).split() if len(t) >= 2]
    compact = "".join(name_tokens)

    # 1. Live search via Dakini's PublicWebDiscoveryGateway (Bing / Yahoo / DuckDuckGo)
    try:
        from app.services.public_web_discovery import PublicWebDiscoveryGateway
        gateway = PublicWebDiscoveryGateway()
        query = f"{client_name} official website {city}".strip()
        candidates = gateway.run_discovery(
            queries=[{"query": query}],
            max_urls=10,
            city="",
            category="",
            include_seeds=False,
        )
        scored: list[tuple[int, str]] = []
        for cand in candidates:
            url = (cand.get("url") or "").strip()
            host = _host_of(url)
            if not host or any(host == nd or host.endswith("." + nd) for nd in NOISE_DOMAINS):
                continue
            host_stem = host.split(".")[0].replace("-", "")
            title_low = (cand.get("title") or "").lower()
            score = 0
            if compact and host_stem == compact:
                score += 100
            elif compact and compact in host_stem:
                score += 80
            elif name_tokens and all(tok in host.replace("-", "") for tok in name_tokens):
                score += 70
            elif len(name_tokens) == 1 and name_tokens[0] in host_stem:
                score += 45
            elif len(name_tokens) > 1 and client_name.lower() in title_low:
                score += 55
            if client_name.lower() in title_low:
                score += 20
            if score >= 45:
                scored.append((score, f"https://{host}/" if not url.startswith("http") else url))
        if scored:
            scored.sort(key=lambda x: -x[0])
            best_url = scored[0][1]
            # Normalize to root homepage so crawler starts at root
            parts = urlsplit(best_url)
            return f"{parts.scheme}://{parts.netloc}/"
    except Exception as exc:
        logger.debug("Search website resolution failed for %s: %s", client_name, exc)

    # 2. Fast fallback: probe clean brand domain candidates (.com, .co, .in, .ai, .io, .org) and verify title match
    if compact and 3 <= len(compact) <= 28:
        import requests
        from app.config import HEADERS
        for tld in (".com", ".co", ".in", ".ai", ".io", ".org"):
            probe_url = f"https://www.{compact}{tld}/"
            try:
                resp = requests.get(probe_url, headers=HEADERS, timeout=(2.0, 4.0), allow_redirects=True)
                if resp.ok and resp.text:
                    snippet = resp.text[:4000].lower()
                    if compact in re.sub(r"[^a-z0-9]", "", snippet) or any(tok in snippet for tok in name_tokens if len(tok) >= 4):
                        parts = urlsplit(resp.url)
                        return f"{parts.scheme}://{parts.netloc}/"
            except Exception:
                continue
    return ""


def enrich_discovered_client(
    client_id: str,
    *,
    website_override: str = "",
    city: str = "",
    industry: str = "",
    run_cde: bool = False,
    cde_engine: Any = None,
    db_path: str = DATABASE_PATH,
    crawl_fn: Callable[..., dict[str, Any]] | None = None,
    resolve_website_fn: Callable[[str, str], str] | None = None,
) -> dict[str, Any]:
    """Resolve website, crawl contacts/profile into `companies`, and optionally run full CDE qualification."""
    rec = get_discovered_client(client_id, db_path=db_path)
    if not rec:
        raise KeyError(f"Discovered client '{client_id}' not found.")

    client_name = rec["client_name"]
    target_website = (website_override or rec.get("client_website") or "").strip()
    if not target_website:
        resolver = resolve_website_fn or _resolve_client_website
        target_website = resolver(client_name, city or rec.get("client_city") or "")

    if not target_website:
        updated = update_discovered_client_enrichment(
            client_id=client_id,
            enrichment_status="failed",
            db_path=db_path,
        )
        return {
            "success": False,
            "error": f"Could not resolve an official website for '{client_name}'. Provide a website URL to enrich.",
            "client": updated,
            "company": None,
            "cde_run": None,
        }

    crawler = crawl_fn or crawl_website
    crawl_res = crawler(target_website, max_pages=4)
    crawled_pages = crawl_res.get("crawled_pages") or []
    if not crawled_pages:
        updated = update_discovered_client_enrichment(
            client_id=client_id,
            client_website=target_website,
            enrichment_status="failed",
            db_path=db_path,
        )
        return {
            "success": False,
            "error": crawl_res.get("error") or f"Unable to crawl {target_website}",
            "client": updated,
            "company": None,
            "cde_run": None,
        }

    eff_industry = (industry or rec.get("client_industry") or "Business Services").strip()
    eff_city = (city or rec.get("client_city") or "").strip()

    extracted = extract_business_data(
        root_url=target_website,
        crawled_pages=crawled_pages,
        industry_category=eff_industry,
        city=eff_city,
        country="India",
    )
    # Keep the discovered client's recognizable name if extraction fell back to generic domain text
    if client_name and (not extracted.get("company_name") or len(extracted["company_name"]) < 2):
        extracted["company_name"] = client_name

    extracted["source"] = f"client_discovery:{rec.get('parent_company_name', '')}"
    extracted["industry_category"] = eff_industry
    extracted["location_type"] = extracted.get("location_type") or "unverified"
    extracted["tenant_id"] = rec.get("tenant_id") or "default"

    validate_lead(extracted)
    score_val, score_reason = score_lead(extracted, target_category=eff_industry)
    extracted["lead_quality_score"] = score_val
    extracted["score_reason"] = score_reason

    # Save non-destructively into Dakini master `companies` table
    evidence_items = list(extracted.get("evidence_items") or [])
    evidence_items.append({
        "field_name": "client_relationship",
        "field_value": f"Client of {rec.get('parent_company_name', '')}",
        "source_url": rec.get("evidence_url") or rec.get("parent_website") or target_website,
        "evidence_excerpt": rec.get("evidence_snippet") or f"Discovered on {rec.get('parent_company_name', '')} website",
        "verification_status": "verified",
    })
    extracted["evidence_items"] = evidence_items

    save_companies_batch([extracted], db_path=db_path)

    from app.services.persistence import find_company_by_website_or_name
    saved_comp = find_company_by_website_or_name(
        website=target_website,
        company_name=extracted.get("company_name") or client_name,
        db_path=db_path,
    )
    comp_id = saved_comp.get("company_id", "") if saved_comp else ""

    cde_summary = None
    cde_run_id = rec.get("client_cde_run_id") or ""
    status = "enriched"

    if run_cde and cde_engine is not None:
        wf = cde_engine.start(
            company=extracted.get("company_name") or client_name,
            website=target_website,
            instruction=(
                f"Deep prospect discovery for {client_name}, discovered as a client of "
                f"{rec.get('parent_company_name', 'target agency')}."
            ),
            company_id=comp_id,
            city=extracted.get("city") or eff_city,
            industry=eff_industry,
            research_provider="dakini_crawler",
            tenant_id=rec.get("tenant_id") or "default",
            async_mode=False,
        )
        cde_run_id = wf.run_id
        status = "researched"
        from .api import _run_summary
        cde_summary = _run_summary(wf)

    updated = update_discovered_client_enrichment(
        client_id=client_id,
        client_website=target_website,
        client_company_id=comp_id,
        client_cde_run_id=cde_run_id,
        client_phone=extracted.get("phone") or "",
        client_email=extracted.get("email") or "",
        client_city=extracted.get("city") or eff_city,
        client_contact_person=extracted.get("contact_person") or "",
        client_contact_role=extracted.get("contact_role") or "",
        enrichment_status=status,
        db_path=db_path,
    )

    return {
        "success": True,
        "client": updated,
        "company": saved_comp,
        "cde_run": cde_summary,
    }
