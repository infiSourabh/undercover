// A stand-in for Jev. Finishing an evaluation grades against this, not OpenRouter.
import {
  createServer,
  type IncomingMessage,
  type ServerResponse,
} from "node:http";

let calls = 0;

const graded = JSON.stringify({
  model: "typesafe/jev-1.13",
  answers: {
    grade: {
      type: "score",
      score: 2,
      probabilities: { "0": 0.05, "1": 0.05, "2": 0.1, "3": 0.8 },
    },
    same_grounds: { type: "noul", noul: 0.9 },
    same_section: { type: "noul", noul: 0.9 },
  },
  usage: { input_tokens: 1, output_tokens: 1, cost: 0.0001 },
});

function send(response: ServerResponse, status: number, body: string): void {
  response.writeHead(status, { "Content-Type": "application/json" });
  response.end(body);
}

function handle(request: IncomingMessage, response: ServerResponse): void {
  request.resume();
  if (request.url === "/health") {
    send(response, 200, JSON.stringify({ status: "ok" }));
    return;
  }
  if (request.url === "/calls") {
    send(response, 200, JSON.stringify(calls));
    return;
  }
  calls += 1;
  send(response, 200, graded);
}

createServer(handle).listen(8005, "127.0.0.1");
