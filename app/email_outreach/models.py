"""Pydantic contracts for AI-Powered Personalized Email Outreach."""
from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class SenderProfileCreate(BaseModel):
    profile_id: Optional[str] = None
    profile_name: str = Field(min_length=1, max_length=120)
    sender_name: str = Field(min_length=1, max_length=120)
    sender_email: str = Field(min_length=3, max_length=254)
    company_name: str = Field(min_length=1, max_length=160)
    company_website: str = ""
    designation: str = ""
    company_description: str = ""
    products_services: str = ""
    usp: str = ""
    target_customer_profile: str = ""
    value_proposition: str = ""
    preferred_tone: str = "professional"
    default_signature: str = ""
    is_default: bool = True
    tenant_id: str = "default"


class SenderProfileUpdate(BaseModel):
    profile_name: Optional[str] = None
    sender_name: Optional[str] = None
    sender_email: Optional[str] = None
    company_name: Optional[str] = None
    company_website: Optional[str] = None
    designation: Optional[str] = None
    company_description: Optional[str] = None
    products_services: Optional[str] = None
    usp: Optional[str] = None
    target_customer_profile: Optional[str] = None
    value_proposition: Optional[str] = None
    preferred_tone: Optional[str] = None
    default_signature: Optional[str] = None
    is_default: Optional[bool] = None


class LeadSelectionFilters(BaseModel):
    source_scrape_campaign_id: str = ""
    city: str = ""
    industry: str = ""
    company_size: str = ""
    min_lead_quality_score: int = Field(default=0, ge=0, le=100)
    min_cde_score: float = Field(default=0.0, ge=0.0, le=100.0)
    allowed_cde_tiers: list[str] = Field(default_factory=list)
    allowed_priority_bands: list[str] = Field(default_factory=list)
    min_unified_priority: float = Field(default=0.0, ge=0.0, le=100.0)
    require_cde: bool = False
    require_email_evidence: bool = True
    require_verified_lead: bool = True
    exclude_not_qualified: bool = True
    tenant_id: str = "default"
    limit: int = Field(default=100, ge=1, le=2000)


class EmailCampaignCreate(BaseModel):
    campaign_name: str = Field(min_length=1, max_length=180)
    objective: str = ""
    source_scrape_campaign_id: str = ""
    sender_profile_id: str = ""
    sender_profile: Optional[SenderProfileCreate] = None
    target_industry: str = ""
    target_city: str = ""
    selected_company_ids: list[str] = Field(default_factory=list)
    qualification_filters: LeadSelectionFilters = Field(default_factory=LeadSelectionFilters)
    promoted_offering: str = ""
    value_proposition: str = ""
    email_tone: str = "professional"
    call_to_action: str = ""
    max_recipients: int = Field(default=50, ge=1, le=2000)
    daily_sending_limit: int = Field(default=25, ge=1, le=1000)
    generation_settings: dict[str, Any] = Field(default_factory=dict)
    approval_mode: Literal["manual", "automatic"] = "manual"
    auto_send_enabled: bool = False
    tenant_id: str = "default"


class EmailGenerateRequest(BaseModel):
    company_ids: list[str] = Field(default_factory=list)
    regenerate: bool = False
    use_llm: Optional[bool] = None
    max_recipients: Optional[int] = Field(default=None, ge=1, le=2000)


class EmailMessageUpdate(BaseModel):
    subject: Optional[str] = Field(default=None, min_length=1, max_length=250)
    body_text: Optional[str] = Field(default=None, min_length=1)


class EmailMessageApprovalRequest(BaseModel):
    action: Literal["approve", "reject"] = "approve"
    reason: str = ""


class EmailCampaignApprovalRequest(BaseModel):
    action: Literal["approve", "reject"] = "approve"
    email_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class EmailCampaignSendRequest(BaseModel):
    email_ids: list[str] = Field(default_factory=list)
    process_async: bool = True


class SuppressionCreateRequest(BaseModel):
    email_address: str = Field(min_length=3, max_length=254)
    reason: str = "manual_opt_out"
    source: str = "dashboard"
    company_id: str = ""
    campaign_id: str = ""
    notes: str = ""


class TestConnectionRequest(BaseModel):
    timeout_seconds: Optional[float] = Field(default=None, ge=1.0, le=60.0)


class FollowupScheduleRequest(BaseModel):
    email_ids: list[str] = Field(default_factory=list)
    delay_days: int = Field(default=3, ge=1, le=60)
    step_number: int = Field(default=1, ge=1, le=5)
    template_name: str = "gentle_checkin"


class FollowupReplyDetectedRequest(BaseModel):
    detection_source: str = "manual_operator_verification"
    notes: str = ""


class AutomationRuleCreate(BaseModel):
    rule_id: Optional[str] = None
    rule_name: str = Field(min_length=1, max_length=160)
    enabled: bool = True
    target_city: str = "*"
    target_industry: str = "*"
    sender_profile_id: str
    promoted_offering: str = ""
    value_proposition: str = ""
    email_tone: str = "professional"
    call_to_action: str = ""
    qualification_filters: dict[str, Any] = Field(default_factory=dict)
    max_recipients: int = Field(default=25, ge=1, le=500)
    daily_sending_limit: int = Field(default=25, ge=1, le=500)
    approval_mode: Literal["manual", "automatic"] = "manual"
    auto_send_enabled: bool = False
    tenant_id: str = "default"


class EvidenceCitation(BaseModel):
    source_type: str = "scraper"  # scraper | cde_claim | cde_doc | db
    source_id: str = ""
    field_name: str = ""
    url: str = ""
    quote: str = ""


class GeneratedEmailSections(BaseModel):
    """Structured personalization output enforced on both LLM and template generators."""

    subject: str = Field(min_length=3, max_length=180)
    greeting: str = Field(min_length=2, max_length=120)
    opening_observation: str = Field(min_length=10, max_length=600)
    business_relevance: str = Field(min_length=10, max_length=800)
    sender_value_proposition: str = Field(min_length=10, max_length=700)
    call_to_action: str = Field(min_length=5, max_length=350)
    closing: str = Field(min_length=2, max_length=160)
    communication_angle: str = ""
    personalization_explanation: str = ""
    cited_evidence_ids: list[str] = Field(default_factory=list)
