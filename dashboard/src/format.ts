import type { ClaimStatus, Outcome } from "./types";

const STATUS_LABELS: Record<ClaimStatus, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_sign_off: "Waiting for sign-off",
  sent_back: "Sent back",
  decided: "Decided",
  left_for_handler: "Left for a handler",
};

const OUTCOME_LABELS: Record<Outcome, string> = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
};

const CLAIM_TYPES: Record<string, string> = {
  trip_delay: "Trip delay",
  trip_cancellation: "Trip cancellation",
  trip_interruption: "Trip interruption",
  baggage: "Baggage",
  baggage_delay: "Baggage delay",
  emergency_medical: "Emergency medical",
  passport: "Passport",
};

export function percent(share: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "percent",
    maximumFractionDigits: 0,
  }).format(share);
}

export function seconds(value: number): string {
  const shown = Number.isInteger(value) ? String(value) : value.toFixed(1);
  return `${shown} seconds`;
}

export function usd(amount: number): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
  }).format(amount);
}

export function statusLabel(status: ClaimStatus): string {
  return STATUS_LABELS[status];
}

export function outcomeLabel(outcome: Outcome): string {
  return OUTCOME_LABELS[outcome];
}

export function claimType(value: string): string {
  return CLAIM_TYPES[value] ?? value.replaceAll("_", " ");
}

export function mediumDate(iso: string): string {
  const [year, month, day] = iso.split("-");
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(Date.UTC(Number(year), Number(month) - 1, Number(day)));
}

export function dateTime(iso: string): string {
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  }).format(new Date(iso));
}
