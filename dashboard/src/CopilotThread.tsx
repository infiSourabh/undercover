import { seconds, usd } from "./format";
import {
  firstName,
  SUGGESTIONS,
  type ConfirmationCard,
  type Conversation,
  type CopilotMessage,
  type CopilotTurn,
} from "./copilotApi";
import { CopilotMarkdown } from "./CopilotMarkdown";
import { CopilotStepCard } from "./CopilotStepCard";

function EmptyState({
  name,
  onSuggest,
}: Readonly<{
  name: string;
  onSuggest: (text: string) => void;
}>) {
  return (
    <div className="copilot-empty">
      <p className="copilot-hello">Hello, {firstName(name)}</p>
      <p className="muted">
        Ask about the queue, a claim, or how we are doing.
      </p>
      <ul className="copilot-suggestions">
        {SUGGESTIONS.map((text) => (
          <li key={text}>
            <button
              type="button"
              className="copilot-suggestion"
              onClick={() => {
                onSuggest(text);
              }}
            >
              {text}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ConfirmCard({
  card,
  onAnswer,
}: Readonly<{
  card: ConfirmationCard;
  onAnswer: (accepted: boolean) => void;
}>) {
  return (
    <section className="copilot-confirm">
      <p className="claim-id">{card.claim_id}</p>
      <p>{card.customer_name}</p>
      <p className="money">{usd(card.amount ?? 0)}</p>
      <p>{card.reason}</p>
      <div className="copilot-confirm-actions">
        <button
          type="button"
          onClick={() => {
            onAnswer(true);
          }}
        >
          Sign off and pay
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            onAnswer(false);
          }}
        >
          Cancel
        </button>
      </div>
    </section>
  );
}

function Answer({
  message,
  turn,
}: Readonly<{
  message: CopilotMessage;
  turn: CopilotTurn | null;
}>) {
  const footer = turn?.turn_id === message.turn_id && turn.status !== "working";
  return (
    <div className="copilot-bubble is-copilot">
      <CopilotMarkdown text={message.body} />
      {footer && turn.model_calls != null ? (
        <p className="copilot-metrics">
          {String(turn.model_calls)} model calls · {usd(turn.cost ?? 0)} ·{" "}
          {seconds(turn.seconds ?? 0)}
        </p>
      ) : null}
    </div>
  );
}

function TurnBlock({
  message,
  conversation,
  onAnswer,
}: Readonly<{
  message: CopilotMessage;
  conversation: Conversation;
  onAnswer: (accepted: boolean) => void;
}>) {
  const turn = conversation.turn;
  const current = turn?.turn_id === message.turn_id;
  const steps = current
    ? conversation.steps.filter((step) => step.turn_id === message.turn_id)
    : [];
  return (
    <>
      <div className="copilot-bubble is-handler">{message.body}</div>
      {steps.map((step) => (
        <CopilotStepCard key={step.step_id} step={step} />
      ))}
      {current && turn.status === "working" ? (
        <p className="copilot-working">
          <span className="copilot-spinner" />
          Working
        </p>
      ) : null}
      {current &&
      turn.status === "waiting_for_confirmation" &&
      turn.confirmation ? (
        <ConfirmCard card={turn.confirmation} onAnswer={onAnswer} />
      ) : null}
    </>
  );
}

export function CopilotThread({
  conversation,
  name,
  onSuggest,
  onAnswer,
}: Readonly<{
  conversation: Conversation | null;
  name: string;
  onSuggest: (text: string) => void;
  onAnswer: (accepted: boolean) => void;
}>) {
  if (!conversation || conversation.messages.length === 0) {
    return <EmptyState name={name} onSuggest={onSuggest} />;
  }
  return (
    <div className="copilot-thread">
      {conversation.messages.map((message, index) =>
        message.role === "handler" ? (
          <TurnBlock
            key={`${message.turn_id}-h-${String(index)}`}
            message={message}
            conversation={conversation}
            onAnswer={onAnswer}
          />
        ) : (
          <Answer
            key={`${message.turn_id}-c-${String(index)}`}
            message={message}
            turn={conversation.turn}
          />
        ),
      )}
    </div>
  );
}
