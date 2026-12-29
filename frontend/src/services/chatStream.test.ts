import { describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { API, server } from "../test/server";
import { parseEvent, streamChat } from "./chatStream";
import type { ChatStreamEvent } from "../types/api";

const sse = (...blocks: string[]) => blocks.map((b) => b + "\n\n").join("");
const headers = { "Content-Type": "text/event-stream" };

describe("parseEvent", () => {
  it("reads the event name and its JSON data", () => {
    expect(parseEvent('event: token\ndata: {"text": "Hi"}')).toEqual({
      event: "token",
      data: { text: "Hi" },
    });
  });

  it("ignores a block without data", () => {
    expect(parseEvent(": keep-alive")).toBeNull();
  });
});

describe("streamChat", () => {
  it("sends the token and passes on every event in order", async () => {
    let auth: string | null = null;
    server.use(
      http.post(`${API}/chat/stream`, ({ request }) => {
        auth = request.headers.get("Authorization");
        return new HttpResponse(
          sse(
            'event: thread\ndata: {"thread_id": "t1"}',
            'event: token\ndata: {"text": "Hel"}',
            'event: token\ndata: {"text": "lo"}',
            'event: done\ndata: {"thread_id": "t1", "reply": "Hello", "waiting_for": null, "question": null}',
          ),
          { headers },
        );
      }),
    );
    const events: ChatStreamEvent[] = [];

    await streamChat(
      { message: "hi", threadId: null, token: "test-token" },
      (e) => events.push(e),
    );

    expect(auth).toBe("Bearer test-token");
    expect(events.map((e) => e.event)).toEqual([
      "thread",
      "token",
      "token",
      "done",
    ]);
  });

  it("joins an event that arrives in two network chunks", async () => {
    server.use(
      http.post(`${API}/chat/stream`, () => {
        const bytes = new TextEncoder();
        const body = new ReadableStream({
          start(controller) {
            controller.enqueue(bytes.encode('event: token\ndata: {"te'));
            controller.enqueue(bytes.encode('xt": "Hi"}\n\n'));
            controller.close();
          },
        });
        return new HttpResponse(body, { headers });
      }),
    );
    const events: ChatStreamEvent[] = [];

    await streamChat({ message: "hi", threadId: null, token: "t" }, (e) =>
      events.push(e),
    );

    expect(events).toEqual([{ event: "token", data: { text: "Hi" } }]);
  });

  it("throws with the HTTP status when the server refuses", async () => {
    server.use(
      http.post(`${API}/chat/stream`, () =>
        HttpResponse.json({ detail: "Thread not found" }, { status: 404 }),
      ),
    );

    await expect(
      streamChat({ message: "hi", threadId: "x", token: "t" }, () => {}),
    ).rejects.toMatchObject({ status: 404, message: "Thread not found" });
  });
});
