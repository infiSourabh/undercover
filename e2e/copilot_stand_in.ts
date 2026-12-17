// A stand-in for the Copilot on port 8007. It plays a scripted turn through the app.
import {
  createServer,
  type IncomingMessage,
  type ServerResponse,
} from "node:http";

const API = process.env.UNDERCOVER_API ?? "http://127.0.0.1:8001";
const ANSWER = `CLM-1001 is covered.

- Trip delay meals

| Claim | Amount |
| --- | --- |
| CLM-1001 | $420.00 |
`;

interface AppCall {
  path: string;
  authorization: boolean;
  apiKey: boolean;
}

const appCalls: AppCall[] = [];

function send(response: ServerResponse, status: number, body: unknown): void {
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json");
  response.end(JSON.stringify(body));
}

function readBody(request: IncomingMessage): Promise<string> {
  return new Promise((resolve) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => {
      chunks.push(chunk);
    });
    request.on("end", () => {
      resolve(Buffer.concat(chunks).toString("utf8"));
    });
  });
}

async function app(
  path: string,
  token: string,
  method: string,
  body?: unknown,
): Promise<Response> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
  };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  appCalls.push({
    path,
    authorization: Boolean(headers.Authorization),
    apiKey: "X-API-Key" in headers,
  });
  return fetch(`${API}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function startStep(
  conversationId: string,
  token: string,
  body: { turn_id: string; name: string; category: string; input: string },
): Promise<string> {
  const response = await app(
    `/api/conversations/${conversationId}/steps`,
    token,
    "POST",
    body,
  );
  const payload = (await response.json()) as { step_id: string };
  return payload.step_id;
}

async function finishStep(
  conversationId: string,
  token: string,
  stepId: string,
  state: string,
  result: string,
): Promise<void> {
  await app(
    `/api/conversations/${conversationId}/steps/${stepId}`,
    token,
    "POST",
    { state, result },
  );
}

async function recordTurn(
  conversationId: string,
  token: string,
  turnId: string,
  answer: string,
): Promise<void> {
  await app(`/api/conversations/${conversationId}/turn`, token, "POST", {
    turn_id: turnId,
    status: "done",
    answer,
    model_calls: 3,
    cost: 0.02,
    seconds: 4,
  });
}

async function heldClaim(token: string): Promise<{
  claim_id: string;
  customer_name: string;
  amount: number;
  reason: string;
}> {
  const listed = (await (await app("/api/claims", token, "GET")).json()) as {
    claim_id: string;
    status: string;
    customer_name: string;
    amount_claimed: number;
  }[];
  const held = listed.find((row) => row.status === "waiting_for_sign_off");
  if (!held) {
    return {
      claim_id: "CLM-1002",
      customer_name: "James Okonkwo",
      amount: 1150,
      reason: "Over the approval limit",
    };
  }
  const claim = (await (
    await app(`/api/claims/${held.claim_id}`, token, "GET")
  ).json()) as {
    claim_id: string;
    customer_name: string;
    decision?: { payout: number; explanation: string };
  };
  return {
    claim_id: claim.claim_id,
    customer_name: claim.customer_name,
    amount: claim.decision?.payout ?? held.amount_claimed,
    reason: claim.decision?.explanation ?? "Over the approval limit",
  };
}

async function playTurn(
  conversationId: string,
  turnId: string,
  token: string,
): Promise<void> {
  const me = (await (await app("/api/me", token, "GET")).json()) as {
    can_approve_over_limit: boolean;
  };
  const lookup = await startStep(conversationId, token, {
    turn_id: turnId,
    name: "get_claim",
    category: "claims",
    input: "CLM-1001",
  });
  await finishStep(
    conversationId,
    token,
    lookup,
    "done",
    "Maya Patel, trip delay",
  );
  const action = await startStep(conversationId, token, {
    turn_id: turnId,
    name: "start_dispatch",
    category: "action",
    input: "10",
  });
  await finishStep(
    conversationId,
    token,
    action,
    "done",
    '{"status":"accepted"}',
  );
  const refused = await startStep(conversationId, token, {
    turn_id: turnId,
    name: "start_dispatch",
    category: "action",
    input: "10",
  });
  await finishStep(
    conversationId,
    token,
    refused,
    "refused",
    "A dispatch is already running.",
  );
  if (!me.can_approve_over_limit) {
    await recordTurn(
      conversationId,
      token,
      turnId,
      "You can't sign off a payout over the limit.",
    );
    return;
  }
  const card = await heldClaim(token);
  await app(`/api/conversations/${conversationId}/pause`, token, "POST", {
    turn_id: turnId,
    ...card,
  });
}

async function playResume(
  conversationId: string,
  token: string,
  turnId: string,
  accepted: boolean,
): Promise<void> {
  if (accepted) {
    const current = (await (
      await app(`/api/conversations/${conversationId}`, token, "GET")
    ).json()) as { turn: { confirmation?: { claim_id: string } } };
    const claimId = current.turn.confirmation?.claim_id;
    if (claimId) {
      await app(`/api/claims/${claimId}/sign-off`, token, "POST", {});
    }
    await recordTurn(conversationId, token, turnId, ANSWER);
    return;
  }
  await recordTurn(conversationId, token, turnId, "I have not signed off.");
}

function payloadOf(raw: string): Record<string, unknown> {
  if (!raw) return {};
  return JSON.parse(raw) as Record<string, unknown>;
}

function asText(value: unknown): string {
  return typeof value === "string" ? value : "";
}

async function handle(
  request: IncomingMessage,
  response: ServerResponse,
): Promise<void> {
  const url = request.url ?? "";
  if (url === "/health") {
    send(response, 200, { healthy: true });
    return;
  }
  if (url === "/calls") {
    send(response, 200, appCalls);
    return;
  }
  if (request.method !== "POST") {
    send(response, 200, { status: "ok" });
    return;
  }
  const payload = payloadOf(await readBody(request));
  const operation = payload.operation;
  if (operation === "health") {
    send(response, 200, { healthy: true });
    return;
  }
  const token = asText(payload.token);
  const conversationId = asText(payload.conversation_id);
  const turnId = asText(payload.turn_id);
  send(response, 200, { accepted: true });
  if (operation === "turn") {
    void playTurn(conversationId, turnId, token);
    return;
  }
  if (operation === "resume") {
    void playResume(conversationId, token, turnId, Boolean(payload.accepted));
  }
}

createServer((request, response) => {
  void handle(request, response);
}).listen(8007, "127.0.0.1");
