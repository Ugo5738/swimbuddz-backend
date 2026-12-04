"""Pydantic schemas for member service with nested structure.

The schemas mirror the decomposed Member model:
- MemberResponse: Core identity + nested sub-responses
- MemberProfileResponse: Personal info, swim profile
- MemberEmergencyContactResponse: Emergency contact, medical
- MemberAvailabilityResponse: Scheduling preferences
- MemberMembershipResponse: Tiers, billing, gamification
- MemberPreferencesResponse: User settings
"""

import uuid
from datetime import date, datetime
from typing import Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from services.members_service.services.membership_status import (
    build_membership_status_summary,
)

# ============================================================================
# SUB-TABLE RESPONSE SCHEMAS
# ============================================================================


class MemberProfileResponse(BaseModel):
    """Personal info, swim profile, and social links."""

    id: uuid.UUID
    member_id: uuid.UUID

    # Contact
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    time_zone: Optional[str] = None

    # Demographics
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    occupation: Optional[str] = None
    area_in_lagos: Optional[str] = None

    # Swim Profile
    swim_level: Optional[str] = None
    deep_water_comfort: Optional[str] = None
    strokes: Optional[list[str]] = None
    interests: Optional[list[str]] = None
    personal_goals: Optional[str] = None

    # Discovery
    how_found_us: Optional[str] = None
    acquisition_source: Optional[str] = None
    previous_communities: Optional[str] = None
    hopes_from_swimbuddz: Optional[str] = None

    # Social
    social_instagram: Optional[str] = None
    social_linkedin: Optional[str] = None
    social_other: Optional[str] = None

    # Directory
    show_in_directory: bool = True
    interest_tags: Optional[list[str]] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class MemberEmergencyContactResponse(BaseModel):
    """Emergency contact and medical information."""

    id: uuid.UUID
    member_id: uuid.UUID

    name: Optional[str] = None
    contact_relationship: Optional[str] = None
    phone: Optional[str] = None
    region: Optional[str] = None
    medical_info: Optional[str] = None
    safety_notes: Optional[str] = None

    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class MemberAvailabilityResponse(BaseModel):
    """Scheduling and location preferences."""

    id: uuid.UUID
    member_id: uuid.UUID

    available_days: Optional[list[str]] = None
    preferred_times: Optional[list[str]] = None
    preferred_locations: Optional[list[str]] = None
    accessible_facilities: Optional[list[str]] = None
    travel_flexibility: Optional[str] = None
    equipment_needed: Optional[list[str]] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class MemberTierStatusResponse(BaseModel):
    """Normalized status for one membership tier."""

    tier: str
    status: str
    label: str
    paid_until: Optional[datetime] = None
    requested: bool = False
    declared_active: bool = False
    direct_paid: bool = False
    inherited: bool = False
    inherited_from: Optional[str] = None
    effective_until: Optional[datetime] = None
    expiring_soon: bool = False
    days_remaining: Optional[int] = None
    access_source: Optional[str] = None


class MemberMembershipResponse(BaseModel):
    """Membership tiers, billing, and gamification."""

    id: uuid.UUID
    member_id: uuid.UUID

    # Tiers
    primary_tier: str = "community"
    active_tiers: Optional[list[str]] = None
    declared_tiers: list[str] = Field(default_factory=lambda: ["community"])
    requested_tiers: Optional[list[str]] = None

    # Billing
    community_paid_until: Optional[datetime] = None
    club_paid_until: Optional[datetime] = None
    academy_paid_until: Optional[datetime] = None
    post_academy_club_until: Optional[datetime] = None
    # Dynamic projection from current location-specific ClubEnrollment rows.
    # It is not persisted on MemberMembership and is never an authorization
    # substitute for the underlying dated enrollment.
    club_enrollment_until: Optional[datetime] = None
    club_billing_cycle_months: Optional[int] = None
    pending_payment_reference: Optional[str] = None
    pending_tier_payments: dict[str, str] = Field(default_factory=dict)

    # Normalized display/access summary
    declared_tiers: list[str] = Field(default_factory=list)
    effective_paid_tiers: list[str] = Field(default_factory=list)
    highest_paid_tier: str = "prospect"
    # Compatibility aliases for existing clients.
    paid_tier: str = "prospect"
    paid_tiers: list[str] = Field(default_factory=list)
    display_label: str = "Prospect"
    display_detail: Optional[str] = None
    payment_pending: bool = False
    tier_statuses: dict[str, MemberTierStatusResponse] = Field(default_factory=dict)

    # Club Gamification
    club_badges_earned: Optional[list[str]] = None
    club_challenges_completed: Optional[dict] = None
    punctuality_score: int = 0
    commitment_score: int = 0
    club_notes: Optional[str] = None

    # Academy
    academy_skill_assessment: Optional[dict] = None
    academy_goals: Optional[str] = None
    academy_preferred_coach_gender: Optional[str] = None
    academy_lesson_preference: Optional[str] = None
    academy_certifications: Optional[list[str]] = None
    academy_graduation_dates: Optional[dict] = None
    academy_alumni: bool = (
        False  # DEPRECATED: Use Enrollment.status == GRADUATED instead
    )
    academy_focus_areas: Optional[list[str]] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def populate_membership_status(self):
        summary = build_membership_status_summary(
            primary_tier=self.primary_tier,
            active_tiers=self.active_tiers,
            declared_tiers=self.declared_tiers,
            requested_tiers=self.requested_tiers,
            community_paid_until=self.community_paid_until,
            club_paid_until=self.club_paid_until,
            academy_paid_until=self.academy_paid_until,
            post_academy_club_until=self.post_academy_club_until,
            club_enrollment_until=self.club_enrollment_until,
            pending_payment_reference=self.pending_payment_reference,
            pending_tier_payments=self.pending_tier_payments,
        )
        self.declared_tiers = summary["declared_tiers"]
        self.effective_paid_tiers = summary["effective_paid_tiers"]
        self.highest_paid_tier = summary["highest_paid_tier"]
        self.paid_tier = self.highest_paid_tier
        self.paid_tiers = self.effective_paid_tiers
        self.display_label = summary["display_label"]
        self.display_detail = summary["display_detail"]
        self.payment_pending = summary["payment_pending"]
        self.tier_statuses = {
            tier: MemberTierStatusResponse(**status)
            for tier, status in summary["tier_statuses"].items()
        }
        return self


class MemberPreferencesResponse(BaseModel):
    """User settings and preferences."""

    id: uuid.UUID
    member_id: uuid.UUID

    language_preference: Optional[str] = None
    comms_preference: Optional[str] = None
    payment_readiness: Optional[str] = None
    currency_preference: Optional[str] = None
    consent_photo: Optional[str] = None
    community_rules_accepted: bool = False

    volunteer_interest: Optional[list[str]] = None
    volunteer_roles_detail: Optional[str] = None
    discovery_source: Optional[str] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ============================================================================
# COACH PROFILE SCHEMA
# ============================================================================


class CoachProfileResponse(BaseModel):
    """Coach-specific profile data."""

    id: uuid.UUID
    member_id: uuid.UUID

    # Identity
    display_name: Optional[str] = None
    coach_profile_photo_media_id: Optional[uuid.UUID] = None
    coach_profile_photo_url: Optional[str] = None  # Resolved from media_id
    short_bio: Optional[str] = None
    full_bio: Optional[str] = None

    # Professional
    certifications: Optional[list[str]] = None
    other_certifications_note: Optional[str] = None
    coaching_years: int = 0
    coaching_experience_summary: Optional[str] = None
    coaching_specialties: Optional[list[str]] = None
    levels_taught: Optional[list[str]] = None
    age_groups_taught: Optional[list[str]] = None
    preferred_cohort_types: Optional[list[str]] = None
    languages_spoken: Optional[list[str]] = None
    coaching_portfolio_link: Optional[str] = None
    coaching_document_link: Optional[str] = None
    coaching_document_file_name: Optional[str] = None

    # Safety
    has_cpr_training: bool = False
    cpr_expiry_date: Optional[datetime] = None
    lifeguard_expiry_date: Optional[datetime] = None
    background_check_status: Optional[str] = None
    background_check_document_media_id: Optional[uuid.UUID] = None
    background_check_document_url: Optional[str] = None  # Resolved from media_id
    insurance_status: Optional[str] = None
    is_verified: bool = False

    # Logistics
    pools_supported: Optional[list[str]] = None
    can_travel_between_pools: bool = False
    travel_radius_km: Optional[float] = None
    max_swimmers_per_session: int = 10
    max_cohorts_at_once: int = 1
    accepts_one_on_one: bool = True
    accepts_group_cohorts: bool = True
    availability_calendar: Optional[dict] = None

    # Pricing
    currency: str = "NGN"
    one_to_one_rate_per_hour: Optional[int] = None
    group_session_rate_per_hour: Optional[int] = None
    academy_cohort_stipend: Optional[int] = None

    # Platform
    status: str = "draft"
    show_in_directory: bool = False
    is_featured: bool = False
    average_rating: float = 0.0
    rating_count: int = 0

    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MembershipHistoryPeriodResponse(BaseModel):
    """One dated period shown in the member's own membership history."""

    id: str
    product: str
    label: str
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    status: str
    source: str
    dates_are_estimated: bool = False
    club_name: Optional[str] = None
    payment_mode: Optional[str] = None


class MembershipHistoryResponse(BaseModel):
    """Member-facing product history plus the current Club renewal state."""

    periods: list[MembershipHistoryPeriodResponse] = Field(default_factory=list)
    club_renewal_status: str
    club_renewal_due_at: Optional[datetime] = None
    club_action: str


# ============================================================================
# MEMBER RESPONSE SCHEMAS
# ============================================================================


class MemberResponse(BaseModel):
    """Full member response with nested sub-records."""

    # Core Identity
    id: uuid.UUID
    auth_id: str
    email: EmailStr
    first_name: str
    last_name: str

    # Status
    is_active: bool
    registration_complete: bool
    roles: Optional[list[str]] = None

    # Approval
    approval_status: str = "pending"
    approval_notes: Optional[str] = None
    approved_at: Optional[datetime] = None
    approved_by: Optional[str] = None

    # Profile Photo (on core for quick access)
    profile_photo_media_id: Optional[uuid.UUID] = None
    profile_photo_url: Optional[str] = None  # Resolved from media_id

    # Timestamps
    created_at: datetime
    updated_at: datetime

    # Nested sub-records (optional, may be None if not created yet)
    profile: Optional[MemberProfileResponse] = None
    emergency_contact: Optional[MemberEmergencyContactResponse] = None
    availability: Optional[MemberAvailabilityResponse] = None
    membership: Optional[MemberMembershipResponse] = None
    preferences: Optional[MemberPreferencesResponse] = None
    coach_profile: Optional[CoachProfileResponse] = None

    model_config = ConfigDict(from_attributes=True)


class MemberListResponse(BaseModel):
    """Member response for admin lists with flattened profile/membership fields."""

    id: uuid.UUID
    auth_id: str
    email: EmailStr
    first_name: str
    last_name: str
    is_active: bool
    registration_complete: bool
    roles: Optional[list[str]] = None
    approval_status: str = "pending"
    approval_notes: Optional[str] = None
    approved_at: Optional[datetime] = None
    approved_by: Optional[str] = None
    profile_photo_media_id: Optional[uuid.UUID] = None
    profile_photo_url: Optional[str] = None  # Resolved from media_id
    created_at: datetime

    # Convenience field
    is_coach: bool = False

    # Flattened from profile
    phone: Optional[str] = None
    swim_level: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    occupation: Optional[str] = None
    area_in_lagos: Optional[str] = None
    how_found_us: Optional[str] = None
    previous_communities: Optional[str] = None
    hopes_from_swimbuddz: Optional[str] = None
    goals_narrative: Optional[str] = None

    # Flattened from membership
    primary_tier: str = "community"
    active_tiers: Optional[list[str]] = None
    requested_tiers: Optional[list[str]] = None
    community_paid_until: Optional[datetime] = None
    club_paid_until: Optional[datetime] = None
    academy_paid_until: Optional[datetime] = None
    post_academy_club_until: Optional[datetime] = None

    # Canonical admin projection. These fields intentionally avoid the legacy
    # tier hierarchy: annual Membership, Academy, and Club are independent.
    annual_membership_status: str = "inactive"
    annual_membership_label: str = "Inactive"
    annual_membership_paid_until: Optional[datetime] = None
    club_programme_status: str = "inactive"
    club_programme_label: str = "Inactive"
    academy_programme_status: str = "inactive"
    academy_programme_label: str = "Inactive"
    pending_programmes: list[str] = Field(default_factory=list)

    # Current operational Club placement, sourced from dated ClubEnrollment
    # and active PodAssignment rows rather than legacy membership tiers.
    current_club_id: Optional[uuid.UUID] = None
    current_club_name: Optional[str] = None
    current_club_payment_mode: Optional[str] = None
    current_club_until: Optional[datetime] = None
    current_pod_id: Optional[uuid.UUID] = None
    current_pod_name: Optional[str] = None

    # Flattened from emergency contact
    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    medical_info: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class MemberDirectoryResponse(BaseModel):
    """Member info for the community directory."""

    id: uuid.UUID
    first_name: str
    last_name: str
    profile_photo_url: Optional[str] = None

    # From profile sub-record
    city: Optional[str] = None
    country: Optional[str] = None
    swim_level: Optional[str] = None
    interest_tags: Optional[list[str]] = None

    model_config = ConfigDict(from_attributes=True)


class MemberPublicResponse(BaseModel):
    """Public member info (minimal)."""

    id: uuid.UUID
    first_name: Optional[str] = None
    last_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class MemberBasicResponse(BaseModel):
    """Basic member info for service-to-service lookups."""

    id: uuid.UUID
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    profile_photo_media_id: Optional[uuid.UUID] = None
    profile_photo_url: Optional[str] = None
    community_paid_until: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# ============================================================================
# INPUT SCHEMAS
# ============================================================================


class MemberProfileInput(BaseModel):
    """Input for creating/updating profile."""

    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    time_zone: Optional[str] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    occupation: Optional[str] = None
    area_in_lagos: Optional[str] = None
    swim_level: Optional[str] = None
    deep_water_comfort: Optional[str] = None
    strokes: Optional[list[str]] = None
    interests: Optional[list[str]] = None
    personal_goals: Optional[str] = None
    how_found_us: Optional[str] = None
    acquisition_source: Optional[str] = None
    previous_communities: Optional[str] = None
    hopes_from_swimbuddz: Optional[str] = None
    social_instagram: Optional[str] = None
    social_linkedin: Optional[str] = None
    social_other: Optional[str] = None
    show_in_directory: Optional[bool] = None
    interest_tags: Optional[list[str]] = None

    @field_validator("date_of_birth")
    @classmethod
    def validate_date_of_birth(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        dob = value.date()
        today = date.today()
        if dob < date(1900, 1, 1):
            raise ValueError("Date of birth must be on or after 1900-01-01")
        if dob > today:
            raise ValueError("Date of birth cannot be in the future")
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if age < 3:
            raise ValueError(
                "Please enter a valid birth year (member must be at least 3 years old)"
            )
        return value


class MemberEmergencyContactInput(BaseModel):
    """Input for creating/updating emergency contact."""

    name: Optional[str] = None
    contact_relationship: Optional[str] = None
    phone: Optional[str] = None
    region: Optional[str] = None
    medical_info: Optional[str] = None
    safety_notes: Optional[str] = None


class MemberAvailabilityInput(BaseModel):
    """Input for creating/updating availability."""

    available_days: Optional[list[str]] = None
    preferred_times: Optional[list[str]] = None
    preferred_locations: Optional[list[str]] = None
    accessible_facilities: Optional[list[str]] = None
    travel_flexibility: Optional[str] = None
    equipment_needed: Optional[list[str]] = None


class MemberMembershipInput(BaseModel):
    """Input for creating/updating membership (admin only for most fields)."""

    primary_tier: Optional[str] = None
    active_tiers: Optional[list[str]] = None
    requested_tiers: Optional[list[str]] = None
    # Billing fields are typically set by payments_service
    club_notes: Optional[str] = None
    academy_skill_assessment: Optional[dict] = None
    academy_goals: Optional[str] = None
    academy_preferred_coach_gender: Optional[str] = None
    academy_lesson_preference: Optional[str] = None
    academy_focus_areas: Optional[list[str]] = None


class MemberPreferencesInput(BaseModel):
    """Input for creating/updating preferences."""

    language_preference: Optional[str] = None
    comms_preference: Optional[str] = None
    payment_readiness: Optional[str] = None
    currency_preference: Optional[str] = None
    consent_photo: Optional[str] = None
    community_rules_accepted: Optional[bool] = None
    volunteer_interest: Optional[list[str]] = None
    volunteer_roles_detail: Optional[str] = None
    discovery_source: Optional[str] = None


class MemberCreate(BaseModel):
    """Input for creating a new member."""

    auth_id: str
    email: EmailStr
    first_name: str
    last_name: str

    # Optional nested inputs
    profile: Optional[MemberProfileInput] = None
    emergency_contact: Optional[MemberEmergencyContactInput] = None
    availability: Optional[MemberAvailabilityInput] = None
    membership: Optional[MemberMembershipInput] = None
    preferences: Optional[MemberPreferencesInput] = None


class MemberUpdate(BaseModel):
    """Input for updating a member."""

    # Core fields
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[EmailStr] = None
    is_active: Optional[bool] = None
    profile_photo_media_id: Optional[uuid.UUID] = None

    # Nested updates
    profile: Optional[MemberProfileInput] = None
    emergency_contact: Optional[MemberEmergencyContactInput] = None
    availability: Optional[MemberAvailabilityInput] = None
    membership: Optional[MemberMembershipInput] = None
    preferences: Optional[MemberPreferencesInput] = None


# ============================================================================
# REGISTRATION SCHEMAS
# ============================================================================


class PendingRegistrationCreate(BaseModel):
    """Input for creating a pending registration."""

    email: EmailStr
    # Bound name lengths so an unauthenticated signup can't drop a multi-MB
    # blob into the JSON column. 100 is generous for Nigerian composite names.
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)

    return_to: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("return_to")
    @classmethod
    def local_return_path(cls, value):
        if value is None:
            return None
        from urllib.parse import unquote

        decoded = unquote(value)
        if (
            not value.startswith("/")
            or decoded.startswith("//")
            or any(c == "\\" or ord(c) <= 32 or ord(c) == 127 for c in decoded)
        ):
            raise ValueError("return_to must be a local path")
        return value

    # Profile data (stored as JSON, parsed on completion)
    profile: Optional[MemberProfileInput] = None
    emergency_contact: Optional[MemberEmergencyContactInput] = None
    availability: Optional[MemberAvailabilityInput] = None
    preferences: Optional[MemberPreferencesInput] = None

    # extra="allow" is load-bearing: the router reads requested_membership_tiers
    # and roles from model_dump(). Tightening this is a separate cleanup.
    model_config = ConfigDict(extra="allow")


class PendingRegistrationResponse(BaseModel):
    """Response for pending registration."""

    id: uuid.UUID
    email: EmailStr
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ============================================================================
# ADMIN SCHEMAS
# ============================================================================


class ApprovalAction(BaseModel):
    """Schema for approve/reject actions."""

    notes: Optional[str] = None


class ActivateCommunityRequest(BaseModel):
    """Request to activate community membership."""

    years: int = Field(default=1, ge=1, le=5)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)


class ExtendCommunityRequest(BaseModel):
    """Request to extend community membership by months."""

    months: int = Field(default=1, ge=1, le=24)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)


class ExtendClubRequest(BaseModel):
    """Request to extend club membership without eligibility checks.

    Intended for direct service/admin Club grants. The optional ``from_date``
    anchors the new period. Post-Academy access uses the dedicated bridge
    request so complimentary time stays distinguishable from direct Club time.
    """

    months: int = Field(default=1, ge=1, le=12)
    from_date: Optional[datetime] = Field(
        default=None,
        description=(
            "Anchor the new period at this date (defaults to NOW or current "
            "expiry, whichever is later)."
        ),
    )
    reason: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Audit note describing why the extension was granted.",
    )
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)


class GrantPostAcademyClubBridgeRequest(BaseModel):
    """Grant the distinct Club eligibility period earned at graduation."""

    months: int = Field(default=1, ge=1, le=12)
    from_date: Optional[datetime] = Field(
        default=None,
        description="Graduation/cohort end date that anchors the bridge.",
    )
    reason: Optional[str] = Field(default=None, max_length=200)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)


class ActivateClubRequest(BaseModel):
    """Request to activate club membership."""

    months: int = Field(default=1, ge=1, le=12)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)
    skip_community_check: bool = Field(
        default=False,
        description="Skip community active check (for bundle activations where community was just activated)",
    )
    extend_community_membership: bool = Field(
        default=True,
        description=(
            "Preserve the legacy policy that extends Community to one year. "
            "Location-plan purchases set this false because annual Community is paid separately."
        ),
    )


class ActivateAcademyRequest(BaseModel):
    """Request to activate (or extend) academy tier until a specific date.

    The caller passes the cohort end_date. The endpoint sets academy_paid_until
    to whichever is later: the current value or the supplied cohort_end_date,
    so that a member enrolled in multiple overlapping cohorts always retains
    access until their last cohort finishes.
    """

    cohort_end_date: datetime = Field(
        description="ISO datetime of the cohort end date (timezone-aware)"
    )
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    source_reference: Optional[str] = Field(default=None, max_length=160)


class ProjectAcademyRequest(BaseModel):
    """Replace the Academy tier projection with Academy's current truth.

    Unlike activation, projection does not extend Community or grant the
    post-graduation Club bridge. It is used by academy_service after
    withdrawals, cohort changes, and during reconciliation to repair derived
    member state.
    """

    paid_until: Optional[datetime] = Field(
        default=None,
        description=(
            "Latest end date across active Academy enrollments, or null when "
            "the member has no active Academy enrollment."
        ),
    )
    source_reference: Optional[str] = Field(default=None, max_length=160)


class PendingMemberResponse(MemberResponse):
    """Extended response for pending members (admin view)."""

    pass
