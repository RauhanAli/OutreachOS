// Shapes returned by the OutreachOS API (see backend/app/api/routes).

export type Role = "owner" | "admin" | "member" | "viewer";

export interface WorkspaceSummary {
  id: string;
  name: string;
  organization_id: string;
  organization_name: string;
  role: Role;
}

export interface Session {
  user: { id: string; email: string; full_name: string };
  workspaces: WorkspaceSummary[];
}

export interface WorkspaceSettings {
  sender_name?: string;
  sender_email?: string;
  reply_to?: string;
  company_legal_name?: string;
  postal_address?: string;
  daily_send_limit?: number;
  timezone?: string;
  auto_send_reply_categories?: string[];
  auto_send_min_confidence?: number;
  qualification_threshold?: number;
  scoring_weights?: Record<string, number>;
}

export interface Workspace {
  id: string;
  name: string;
  organization_id: string;
  organization_name: string;
  role: Role;
  settings: WorkspaceSettings;
  first_campaign_approved_at: string | null;
  environment: string;
  email_transport: "dev_sink" | "resend" | "ses";
  ai_mode: "live" | "simulated" | "unconfigured";
  demo_data_allowed: boolean;
}

export interface Job {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number;
  total: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  subject_type: string | null;
  subject_id: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface BusinessProfile {
  id: string;
  website_url: string;
  status: "draft" | "analyzing" | "ready" | "approved" | "failed";
  user_description: string;
  user_products: string;
  user_target_market: string;
  overview: string | null;
  value_proposition: string | null;
  products_services: { name: string; description: string }[];
  target_industries: string[];
  customer_types: string[];
  positioning: string | null;
  differentiators: string[];
  customer_pain_points: string[];
  sources: { url: string; title?: string; error?: string }[];
  simulated: boolean;
  error: string | null;
  approved_at: string | null;
  updated_at: string;
}

export interface ICP {
  id: string;
  name: string;
  description: string;
  status: "draft" | "approved" | "archived";
  industries: string[];
  company_sizes: string[];
  countries: string[];
  revenue_min_usd: number | null;
  revenue_max_usd: number | null;
  job_titles: string[];
  seniorities: string[];
  keywords: string[];
  personas: { name?: string; role?: string; goals?: string[]; pains?: string[] }[];
  pain_points: string[];
  buying_signals: string[];
  generated_by_ai: boolean;
  simulated: boolean;
  confidence: number | null;
  rationale: string | null;
  approved_at: string | null;
  created_at: string;
}

export type Provenance = { provider: string; ref?: string | null; fetched_at: string; fields?: string[]; email_status?: string }[];

export interface Signal {
  id: string;
  type: string;
  description: string;
  quote: string;
  source_url: string;
  verified: boolean;
}

export interface Research {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  summary: string | null;
  what_they_do: string | null;
  signals: Signal[];
  need_hypotheses: { hypothesis: string; signal_ids: string[] }[];
  sources: { url?: string; title?: string; kind?: string; fetched_at?: string; error?: string }[];
  confidence: number | null;
  discarded_signals: number;
  simulated: boolean;
  error: string | null;
  created_at: string;
  company_id?: string;
  company_name?: string;
  is_demo?: boolean;
}

export interface Company {
  id: string;
  name: string;
  domain: string | null;
  website: string | null;
  description: string | null;
  industry: string | null;
  employee_count: number | null;
  country: string | null;
  city: string | null;
  annual_revenue_usd: number | null;
  linkedin_url: string | null;
  provenance: Provenance;
  is_demo: boolean;
  contacts_count: number | null;
  created_at: string;
  research: Research | null;
  researched_at?: string | null;
  contacts?: Contact[];
  research_history?: Research[];
}

export type EmailStatus = "verified" | "unverified" | "guessed" | "unavailable" | "invalid" | "demo";

export interface Contact {
  id: string;
  full_name: string;
  first_name: string | null;
  last_name: string | null;
  title: string | null;
  seniority: string | null;
  department: string | null;
  email: string | null;
  email_status: EmailStatus;
  phone: string | null;
  linkedin_url: string | null;
  country: string | null;
  city: string | null;
  status: string;
  latest_score: number | null;
  source_provider: string | null;
  source_fetched_at: string | null;
  provenance: Provenance;
  is_demo: boolean;
  company_id: string | null;
  company_name: string | null;
  created_at: string;
}

export interface ScoreCriterion {
  criterion: string;
  label: string;
  points: number;
  max: number;
  basis: "provider_data" | "verified_evidence" | "ai_assessment" | string;
  detail: string;
}

export interface LeadScore {
  id: string;
  score: number;
  status: string;
  breakdown: ScoreCriterion[];
  reasoning: string;
  evidence: { signal_id?: string; quote?: string; source_url?: string; description?: string }[];
  missing_information: string[];
  scoring_version: string;
  created_at: string;
}

export interface TimelineItem {
  type: "email_out" | "email_in";
  at: string;
  id: string;
  subject: string;
  body: string;
  status?: string;
  step?: number;
  category?: string | null;
  simulated: boolean;
}

export interface ContactDetail extends Contact {
  company: Company | null;
  research: Research | null;
  scores: LeadScore[];
  timeline: TimelineItem[];
  notes: { id: string; body: string; created_at: string }[];
  tasks: { id: string; title: string; due_at: string | null; completed_at: string | null; kind: string }[];
  opportunities: { id: string; title: string; stage: string }[];
}

export interface Paged<T> {
  items: T[];
  total: number;
  page?: number;
  page_size?: number;
}

export interface DiscoveryRun {
  id: string;
  icp_id: string | null;
  provider: string;
  status: string;
  contacts_found: number;
  contacts_created: number;
  companies_created: number;
  duplicates_skipped: number;
  is_demo: boolean;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface CampaignStep {
  id?: string;
  step_number: number;
  delay_days: number;
  angle: string;
}

export interface Campaign {
  id: string;
  name: string;
  status: "draft" | "pending_approval" | "active" | "paused" | "completed" | "archived";
  icp_id: string | null;
  writing_style: string;
  sender_name: string;
  sender_email: string;
  reply_to: string | null;
  daily_limit: number;
  timezone: string;
  send_window_start: number;
  send_window_end: number;
  send_days: number[];
  stop_on_reply: boolean;
  approved_at: string | null;
  launched_at: string | null;
  created_at: string;
  steps: CampaignStep[];
  stats?: {
    messages: Record<string, number>;
    enrollments: Record<string, number>;
    sent: number;
    delivered: number;
    bounced: number;
    replies: number;
    pending_approval: number;
    approved: number;
  };
  readiness?: {
    ready: boolean;
    gaps: string[];
    approved_first_emails: number;
    requires_first_campaign_approval: boolean;
    transport: string;
  };
}

export interface Enrollment {
  id: string;
  status: string;
  current_step: number;
  next_send_at: string | null;
  error: string | null;
  contact: { id: string; full_name: string; email: string | null; title: string | null; is_demo: boolean; latest_score: number | null };
}

export interface EmailMessage {
  id: string;
  campaign_id: string | null;
  enrollment_id: string | null;
  step_number: number | null;
  to_email: string;
  subject: string;
  body_text: string;
  status: string;
  generated_by_ai: boolean;
  simulated: boolean;
  writing_style: string | null;
  personalization: { claim: string; signal_id: string; source_url: string; quote: string }[];
  quality_flags: string[];
  approved_at: string | null;
  sent_at: string | null;
  error: string | null;
  contact: { id: string; full_name: string; title: string | null; is_demo: boolean } | null;
}

export type ReplyCategory =
  | "interested"
  | "not_interested"
  | "meeting_requested"
  | "need_more_info"
  | "follow_up_later"
  | "out_of_office"
  | "unsubscribe"
  | "other";

export interface Reply {
  id: string;
  conversation_id: string | null;
  from_email: string;
  subject: string;
  body_text: string;
  received_at: string;
  category: ReplyCategory | null;
  confidence: number | null;
  classification_basis: string | null;
  classification_reasoning: string | null;
  suggested_response: string | null;
  response_status: string | null;
  requires_review: boolean;
  review_reason: string | null;
  follow_up_date: string | null;
  handled_at: string | null;
  simulated: boolean;
  source: string;
  needs_human_input: string[];
  contact: { id: string; full_name: string; title: string | null; company_name: string | null; status: string; is_demo: boolean } | null;
  thread?: { direction: "in" | "out"; at: string; subject: string; body: string; id?: string }[];
}

export interface Opportunity {
  id: string;
  title: string;
  stage: string;
  value_cents: number | null;
  currency: string;
  meeting_at: string | null;
  meeting_status: string | null;
  meeting_link: string | null;
  closed_at: string | null;
  lost_reason: string | null;
  created_at: string;
  updated_at: string;
  campaign_id: string | null;
  source_reply_id: string | null;
  contact: { id: string; full_name: string; title: string | null; email: string | null; is_demo: boolean } | null;
  company: { id: string; name: string } | null;
}

export interface TaskItem {
  id: string;
  title: string;
  kind: string;
  due_at: string | null;
  completed_at: string | null;
  contact_id: string | null;
  contact_name: string | null;
  created_at: string;
}

export interface Metric {
  value: number | null;
  kind: "measured" | "estimate";
  note?: string;
}

export interface AnalyticsOverview {
  period_days: number;
  metrics: Record<string, Metric>;
  simulated_activity: { emails_sent: number; replies: number; demo_leads: number; note: string };
  timeseries: { date: string; sent: number; replies: number }[];
  campaigns: {
    id: string;
    name: string;
    status: string;
    sent: number;
    bounced: number;
    replies: number;
    positive: number;
    reply_rate: number | null;
    bounce_rate: number | null;
    simulated_sent: number;
  }[];
}

export interface Plan {
  key: string;
  name: string;
  price_monthly_usd: number;
  description: string;
  limits: Record<string, number>;
  features: string[];
  purchasable?: boolean;
}

export interface AgentRunRow {
  id: string;
  agent: string;
  prompt_version: string;
  model: string;
  status: string;
  simulated: boolean;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  attempts: number;
  error: string | null;
  started_at: string;
}

export type SendingDomainStatus = "pending" | "verified" | "failed" | "suspended";

export interface DnsRecord {
  purpose: string | null;
  type: string;
  name: string;
  value: string;
  priority?: number | null;
  ttl?: string | number | null;
  /** Provider's per-record status (or for DMARC our own lookup: "found" | "missing"); null when unknown. */
  status?: string | null;
  required?: boolean;
  note?: string;
}

export interface SendingDomain {
  id: string;
  domain: string;
  status: SendingDomainStatus;
  provider: "resend" | "ses" | "dev_sink";
  provider_status: string | null;
  simulated: boolean;
  dns_records: DnsRecord[];
  status_reason: string | null;
  last_error: string | null;
  verified_at: string | null;
  last_checked_at: string | null;
  suspended_at: string | null;
  created_at: string;
  /** Server-computed: can send right now with the deployment's transport. */
  usable: boolean;
}
