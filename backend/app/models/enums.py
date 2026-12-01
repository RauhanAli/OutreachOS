from enum import StrEnum


class Role(StrEnum):
    owner = "owner"
    admin = "admin"
    member = "member"
    viewer = "viewer"


ROLE_RANK = {Role.viewer: 0, Role.member: 1, Role.admin: 2, Role.owner: 3}


class ProfileStatus(StrEnum):
    draft = "draft"
    analyzing = "analyzing"
    ready = "ready"  # extracted, awaiting approval
    approved = "approved"
    failed = "failed"


class ICPStatus(StrEnum):
    draft = "draft"
    approved = "approved"
    archived = "archived"


class EmailStatus(StrEnum):
    """Deliverability status of a contact's email address, as reported by the data provider."""

    verified = "verified"  # provider verified the mailbox
    unverified = "unverified"  # provider returned it without verification
    guessed = "guessed"  # pattern-derived; never presented as verified, never sent to by default
    unavailable = "unavailable"
    invalid = "invalid"
    demo = "demo"  # development fixture, reserved .example domain


class LeadStatus(StrEnum):
    new = "new"
    researched = "researched"
    qualified = "qualified"
    nurture = "nurture"
    disqualified = "disqualified"
    contacted = "contacted"
    replied = "replied"
    interested = "interested"
    meeting = "meeting"
    opportunity = "opportunity"
    customer = "customer"
    unsubscribed = "unsubscribed"
    bounced = "bounced"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class CampaignStatus(StrEnum):
    draft = "draft"
    pending_approval = "pending_approval"
    active = "active"
    paused = "paused"
    completed = "completed"
    archived = "archived"


class EnrollmentStatus(StrEnum):
    drafting = "drafting"
    pending_approval = "pending_approval"
    active = "active"
    completed = "completed"
    replied = "replied"
    bounced = "bounced"
    unsubscribed = "unsubscribed"
    stopped = "stopped"
    failed = "failed"


class MessageStatus(StrEnum):
    draft = "draft"
    pending_approval = "pending_approval"
    approved = "approved"
    rejected = "rejected"
    sending = "sending"
    sent = "sent"
    delivered = "delivered"
    bounced = "bounced"
    complained = "complained"
    failed = "failed"
    cancelled = "cancelled"


class ReplyCategory(StrEnum):
    interested = "interested"
    not_interested = "not_interested"
    meeting_requested = "meeting_requested"
    need_more_info = "need_more_info"
    follow_up_later = "follow_up_later"
    out_of_office = "out_of_office"
    unsubscribe = "unsubscribe"
    other = "other"


class OpportunityStage(StrEnum):
    new = "new"
    qualified = "qualified"
    meeting_scheduled = "meeting_scheduled"
    proposal = "proposal"
    won = "won"
    lost = "lost"


class SuppressionReason(StrEnum):
    unsubscribe = "unsubscribe"
    bounce = "bounce"
    complaint = "complaint"
    manual = "manual"
    erasure = "erasure"
