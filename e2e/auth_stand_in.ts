// A stand-in for Supabase Auth. It signs tokens and serves the public key.
import {
  createServer,
  type IncomingMessage,
  type ServerResponse,
} from "node:http";
import { createSign, generateKeyPairSync } from "node:crypto";

const { privateKey, publicKey } = generateKeyPairSync("rsa", {
  modulusLength: 2048,
});
const jwk = {
  ...publicKey.export({ format: "jwk" }),
  kid: "e2e",
  alg: "RS256",
  use: "sig",
};

const HANDLERS = new Set([
  "dana.whitfield@undercover.example",
  "marcus.oyelaran@undercover.example",
  "priya.raman@undercover.example",
]);

function b64url(value: Buffer | string): string {
  return Buffer.from(value).toString("base64url");
}

function tokenFor(email: string): string {
  const header = b64url(
    JSON.stringify({ alg: "RS256", kid: "e2e", typ: "JWT" }),
  );
  const body = b64url(
    JSON.stringify({
      email,
      aud: "authenticated",
      sub: email,
      role: "authenticated",
      exp: Math.floor(Date.now() / 1000) + 3600,
    }),
  );
  const data = `${header}.${body}`;
  const signature = createSign("RSA-SHA256").update(data).sign(privateKey);
  return `${data}.${b64url(signature)}`;
}

function cors(request: IncomingMessage, response: ServerResponse) {
  response.setHeader(
    "Access-Control-Allow-Origin",
    request.headers.origin ?? "*",
  );
  response.setHeader(
    "Access-Control-Allow-Headers",
    request.headers["access-control-request-headers"] ?? "*",
  );
  response.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
}

function send(response: ServerResponse, status: number, body: unknown) {
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json");
  response.end(JSON.stringify(body));
}

createServer((request, response) => {
  cors(request, response);
  const url = request.url ?? "";
  if (request.method === "OPTIONS") {
    response.statusCode = 204;
    response.end();
    return;
  }
  if (url.startsWith("/auth/v1/.well-known/jwks.json")) {
    send(response, 200, { keys: [jwk] });
    return;
  }
  if (request.method === "POST" && url.startsWith("/auth/v1/token")) {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => {
      chunks.push(chunk);
    });
    request.on("end", () => {
      const raw = Buffer.concat(chunks).toString("utf8");
      const body = raw ? (JSON.parse(raw) as { email?: string }) : {};
      const email = body.email ?? "";
      if (!HANDLERS.has(email)) {
        send(response, 400, { error: "invalid_grant" });
        return;
      }
      send(response, 200, {
        access_token: tokenFor(email),
        token_type: "bearer",
        expires_in: 3600,
        expires_at: Math.floor(Date.now() / 1000) + 3600,
        refresh_token: "refresh",
        user: { id: email, email, aud: "authenticated", role: "authenticated" },
      });
    });
    return;
  }
  if (url.startsWith("/health") || url === "/") {
    send(response, 200, { status: "ok" });
    return;
  }
  send(response, 404, { error: "not found" });
}).listen(8004, "127.0.0.1");
