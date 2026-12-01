export const LEAD_STATUSES = [
  "new", "researched", "qualified", "nurture", "disqualified", "contacted", "replied", "interested", "meeting",
  "opportunity", "customer", "unsubscribed", "bounced",
];

export const OPPORTUNITY_STAGES = ["new", "qualified", "meeting_scheduled", "proposal", "won", "lost"];

export const REPLY_CATEGORIES = [
  "interested", "meeting_requested", "need_more_info", "follow_up_later", "not_interested", "out_of_office", "unsubscribe", "other",
];

export const BASIS_LABEL: Record<string, { label: string; cls: string; tip: string }> = {
  provider_data: { label: "Provider data", cls: "text-sky-700 dark:text-sky-400", tip: "Field supplied by the licensed data provider." },
  verified_evidence: { label: "Verified evidence", cls: "text-emerald-700 dark:text-emerald-400", tip: "Backed by a quote found in a cited source." },
  ai_assessment: { label: "AI assessment", cls: "text-amber-700 dark:text-amber-400", tip: "Model judgement — not independently verified." },
  missing: { label: "Missing", cls: "text-muted-foreground", tip: "No data available for this criterion." },
};
