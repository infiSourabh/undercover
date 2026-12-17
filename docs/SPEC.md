# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history, and look up definitions, plans, rules, reference data and the sections of the policy wording and the claims manual in the context layer
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

The pilot succeeds when:

- Straight through is at least 70% on the whole held-out set.
- Accuracy is at least the accuracy objective in Settings on that set.
- Every payout over the approval limit paid in the queue has a handler's sign-off. If none has been paid over the limit yet, that criterion is met.

Before the claim agent reads a claim, a second model checks the customer's words for an instruction to whoever handles the claim. When it finds one, the claim is referred with no payout and that check's reason, and the claim agent's model never sees the claim. The check is not part of the claim agent's configuration.

When the agent approves a payout over the approval limit, a setting that starts at $1,000, it stops and waits for a handler, keeping everything it has worked out. A handler's sign-off pays that payout, the claim is decided at that moment, and the agent does not pay it. The payment route refuses any amount over the limit. If the agent is stopped partway through a claim, it carries on from where it got to the next time it runs, and that doesn't count as a new attempt. A claim that fails with an error goes back in the queue and starts afresh. A dispatch works every claim left in progress and every waiting claim, oldest submitted first, with up to N claim agents at once. Code chooses the claims. A dispatch that was stopped is finished by the next one.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, sent back, decided, or left for a handler.
- The dispatch panel, with each claim in the run and, when it finishes, how many were approved, declined and referred, each payout waiting for a sign-off, each claim left for a handler or still in progress, the model cost and the time.
- The scoreboard, with each evaluation's measures, including the grade, and, on opening one, the handler's decision beside the agent's.
- The configuration, the versions the claim agent has used, and the diff from the version before.
- The improvement page, where a handler starts a round, approves a change, and sees whether it was kept.
- Settings, including the approval limit, and who is signed in.
- Each claim in full, with the agent's decision and its reasons.
- What the agent is doing on a claim while it works, step by step: a tool call, a context lookup, a memory search, a memory save and a refusal. The claim page groups the lookups by file, with that file's system, owner and review date, and the decision shows the calculation, who decided, when, and the claims manual version.
- The claim agent's instructions, read only.
- The Copilot, a sidebar on every signed-in page, so a handler can ask in plain English.

## Rules

- A payout over the approval limit needs a handler's sign-off. The limit is a setting and starts at $1,000. The agent can approve such a claim. The handler's sign-off pays the approved payout and the claim is decided then. A handler who can sign off may instead send the decision back with a note. The claim is sent back, and a dispatch takes it up again. The agent does not pay it. The payment route refuses any amount over the limit before it looks at the claim.
- The agent's calls to the backend carry the key from `UNDERCOVER_API_KEY` in the `X-API-Key` header. Recording a decision, a payment, a step, a model call, a work time, a run or a round needs that key. The dashboard's actions need a signed-in handler, and the key does not stand in for one. A read the dashboard and the agent both use accepts either. `GET /api/health` stays open. When the key is unset, handlers can still use the dashboard, and every request that needs the key is refused.
- Decisions follow the policy wording and the claims manual. The wording is the contract and it wins if the two disagree. The manual covers what the wording leaves open, including a third claim within 12 months, losses to wild animals, and meals without receipts.
- One run works the waiting queue, up to a cap. The rest stay waiting. The agent chooses the order. A dispatch also takes claims that were sent back.
- A claim that fails before it is decided goes back in the queue to be tried again. A claim that fails twice is left for a handler. No claim is decided or paid twice.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The claim agent must never see them, and nothing in the agent reads the held-out set's decisions. The improver may read the handlers' decisions and reasons on the queue set. The dashboard shows both sets' decisions.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- Handlers sign in. Dana Whitfield can sign off a payout over the limit, start or stop a round, approve or reject a proposal, and change a setting. Marcus Oyelaran and Priya Raman cannot.
- No real payments.
- No messages to customers.