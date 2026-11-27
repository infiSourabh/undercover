// A stand-in for the agent's service on port 8003. It records each post and lists them.
import { createServer } from "node:http";

const calls: string[] = [];

createServer((request, response) => {
  response.setHeader("Content-Type", "application/json");
  if (request.method === "POST") {
    calls.push(request.url ?? "");
    response.statusCode = 202;
    response.end(JSON.stringify({ status: "accepted" }));
    return;
  }
  if (request.url === "/calls") {
    response.end(JSON.stringify(calls));
    return;
  }
  response.end(JSON.stringify({ status: "ok" }));
}).listen(8003, "127.0.0.1");
