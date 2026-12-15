export type ClaimStatus =
  | "waiting"
  | "in_progress"
  | "waiting_for_sign_off"
  | "sent_back"
  | "decided"
  | "left_for_handler";

export type Outcome = "approve" | "decline" | "refer";

export interface DispatchClaim {
  claim_id: string;
  status: ClaimStatus;
  outcome: Outcome | null;
  payout: number | null;
}

export interface DispatchRun {
  run_id: string;
  n: number;
  status: "running" | "finished" | "stopped";
  model_cost: number;
  working_seconds: number;
  wall_clock_seconds: number;
  claims: DispatchClaim[];
  approved?: number;
  declined?: number;
  referred?: number;
  waiting_for_sign_off?: { claim_id: string; payout: number }[];
  left_for_handler?: string[];
  still_in_progress?: string[];
}

export interface EvaluationClaim {
  claim_id: string;
  source_claim_id: string;
  status: ClaimStatus;
  finished: boolean;
  outcome: Outcome | null;
  payout: number | null;
  handler_outcome: Outcome;
  handler_payout: number;
  miss: boolean;
  letter: string | null;
  same_grounds: number | null;
  same_section: number | null;
}

export interface EvaluationRun {
  run_id: string;
  n: number;
  set_name: "queue" | "held_out";
  scope: "all" | "tiny";
  model: string;
  reasoning: "low" | "none";
  status: "running" | "finished" | "stopped";
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  model_cost_per_claim: number;
  seconds_per_claim: number;
  wall_clock_seconds: number;
  grade: number | null;
  judge_cost: number;
  claims: EvaluationClaim[];
}

export interface QueueClaim {
  claim_id: string;
  customer_name: string;
  summary: string;
  claim_type: string;
  submitted_on: string;
  amount_claimed: number;
  status: ClaimStatus;
  outcome: Outcome | null;
  payout: number | null;
}

export interface CalculationStep {
  step: string;
  amount: number;
}

export interface CalculationLine {
  description: string;
  amount: number;
}

export interface DecisionCalculation {
  lines: CalculationLine[];
  payout: number;
  calculation: CalculationStep[];
}

export interface Decision {
  outcome: Outcome;
  payout: number;
  explanation: string;
  policy_section: string;
  calculation?: DecisionCalculation | null;
  decided_by?: string | null;
  decided_at?: string | null;
  manual_version?: string | null;
}

export interface SignOff {
  handler_id: string;
  handler_name: string;
  signed_off_at: string;
}

export interface Payment {
  amount: number;
  paid_at: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

export interface ClaimItem {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface PreviousClaim {
  claim_id: string;
  filed_on: string;
  incident_date: string;
  claim_type: string;
  summary: string;
  outcome: string;
  amount_paid: number;
}

export interface PolicyLimits {
  trip_cancellation_max: number;
  trip_delay_waiting_hours: number;
  trip_delay_max: number;
  baggage_delay_waiting_hours: number;
  baggage_delay_max: number;
  baggage_max: number;
  per_item_limit: number;
  passport_max: number;
  emergency_medical_max: number;
  deductible: number;
  deductible_applies_to: string[];
}

export interface Policy {
  policy_id: string;
  plan: string;
  plan_name: string;
  add_ons: { add_on: string; name: string; effect: string }[];
  purchased_on: string;
  sold_through: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
  status: string;
  limits: PolicyLimits;
}

export interface ReturnedDecision {
  outcome: Outcome;
  payout: number;
  explanation: string;
  note: string;
  handler_name: string;
  returned_at: string;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: ClaimItem[];
  amount_claimed: number;
  documents: ClaimDocument[];
  status: ClaimStatus;
  source_claim_id: string | null;
  hold_reason?: string | null;
  customer_name: string;
  previous_claims: PreviousClaim[];
  policy: Policy;
  decision: Decision | null;
  sign_off: SignOff | null;
  payment: Payment | null;
  returned?: ReturnedDecision[];
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  email: string;
  can_approve_over_limit: boolean;
}

export type ActivityKind =
  "tool" | "lookup" | "memory_search" | "memory_save" | "refusal";

export interface ActivityLine {
  message: string;
  kind?: ActivityKind | null;
  detail?: Record<string, unknown> | null;
}

export interface AllowedModel {
  model: string;
  reasoning_efforts: string[];
  input_per_million: number;
  output_per_million: number;
}

export interface Settings {
  approval_limit: number;
  accuracy_floor: number;
  grade_floor: number;
  noise_accuracy: number;
  noise_grade: number;
  noise_cost: number;
  noise_time: number;
  tolerance_accuracy: number;
  tolerance_grade: number;
  tolerance_cost: number;
  tolerance_time: number;
  spending_limit: number;
  agents_at_once: number;
  configuration_version: number;
  recipe_version: number;
  models: AllowedModel[];
}

export interface ConfigurationVersion {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  created_at: string;
  diff: string;
  accuracy: number | null;
  grade: number | null;
  cost_per_claim: number | null;
  seconds_per_claim: number | null;
}

export interface Configurations {
  current: number;
  versions: ConfigurationVersion[];
}
