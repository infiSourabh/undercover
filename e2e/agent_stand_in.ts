// A stand-in for the agent's service on port 8003. It records each post and lists them.
import { createServer } from "node:http";

interface Call {
  path: string;
  body: unknown;
}

const calls: Call[] = [];

createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  if (request.method === "POST") {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => {
      chunks.push(chunk);
    });
    request.on("end", () => {
      const raw = Buffer.concat(chunks).toString("utf8");
      let body: unknown = null;
      if (raw) body = JSON.parse(raw) as unknown;
      calls.push({ path: request.url ?? "", body });
      response.statusCode = 202;
      response.end(JSON.stringify({ status: "accepted" }));
    });
    return;
  }
  if (request.url === "/calls") {
    response.end(JSON.stringify(calls));
    return;
  }
  response.end(JSON.stringify({ status: "ok" }));
}).listen(8003, "127.0.0.1");
