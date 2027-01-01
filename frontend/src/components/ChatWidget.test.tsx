import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";

import ChatWidget from "./ChatWidget";
import { renderWithProviders } from "../test/render";
import { API, server } from "../test/server";
import type { ChatTurn } from "../types/api";

const sse = (...events: [string, unknown][]) =>
  events
    .map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`)
    .join("");

function streamReplies(...events: [string, unknown][]) {
  server.use(
    http.post(
      `${API}/chat/stream`,
      () =>
        new HttpResponse(sse(...events), {
          headers: { "Content-Type": "text/event-stream" },
        }),
    ),
  );
}

const turn = (over: Partial<ChatTurn>): ChatTurn => ({
  thread_id: "t1",
  reply: null,
  waiting_for: null,
  question: null,
  ...over,
});

async function send(text: string) {
  const user = userEvent.setup();
  await user.type(screen.getByPlaceholderText(/ask about an order/i), text);
  await user.click(screen.getByRole("button", { name: "Send" }));
}

describe("ChatWidget", () => {
  it("shows a hint when the conversation is empty", () => {
    renderWithProviders(<ChatWidget />, { token: "test-token" });
    expect(screen.getByText(/Where is my order\?/)).toBeInTheDocument();
  });

  it("streams the reply and keeps the final text", async () => {
    let sentBody: unknown = null;
    server.use(
      http.post(`${API}/chat/stream`, async ({ request }) => {
        sentBody = await request.json();
        return new HttpResponse(
          sse(
            ["thread", { thread_id: "t1" }],
            ["status", { node: "lookup_order" }],
            ["token", { text: "In " }],
            ["token", { text: "transit." }],
            ["done", turn({ reply: "In transit." })],
          ),
          { headers: { "Content-Type": "text/event-stream" } },
        );
      }),
    );
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    await send("Where is FI-10237?");

    expect(await screen.findByText("In transit.")).toBeInTheDocument();
    expect(screen.getByText("Where is FI-10237?")).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/ask about an order/i)).toHaveValue("");
    expect(sentBody).toEqual({ message: "Where is FI-10237?" });
  });

  it("asks before cancelling and sends the answer", async () => {
    streamReplies(
      ["thread", { thread_id: "t1" }],
      [
        "done",
        turn({
          waiting_for: "customer_confirmation",
          question: {
            type: "customer_confirmation",
            action: "cancel_order",
            order_id: "FI-10239",
            status: "processing",
          },
        }),
      ],
    );
    let confirmBody: unknown = null;
    server.use(
      http.post(`${API}/chat/t1/confirm`, async ({ request }) => {
        confirmBody = await request.json();
        return HttpResponse.json(turn({ reply: "Your order is cancelled." }));
      }),
    );
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    await send("Cancel FI-10239");
    expect(
      await screen.findByText("Cancel order FI-10239? It is processing."),
    ).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/ask about an order/i)).toBeDisabled();
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Yes, cancel it" }));

    expect(
      await screen.findByText("Your order is cancelled."),
    ).toBeInTheDocument();
    expect(confirmBody).toEqual({ confirmed: true });
    expect(
      screen.queryByRole("button", { name: "Yes, cancel it" }),
    ).not.toBeInTheDocument();
  });

  it("tells the customer when a return waits for an admin", async () => {
    streamReplies([
      "done",
      turn({
        reply: "We sent your return for review.",
        waiting_for: "admin_approval",
        question: { type: "admin_approval", order_id: "FI-10236" },
      }),
    ]);
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    await send("Return FI-10236");

    expect(
      await screen.findByText(/reviewing this return/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText("We sent your return for review."),
    ).toBeInTheDocument();
  });

  it("shows the error sent inside the stream", async () => {
    streamReplies(
      ["thread", { thread_id: "t1" }],
      ["error", { detail: "The assistant failed." }],
    );
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    await send("Hello");

    expect(
      await screen.findByText("The assistant failed."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("logs out when the token is rejected", async () => {
    server.use(
      http.post(`${API}/chat/stream`, () =>
        HttpResponse.json(
          { detail: "Could not validate credentials" },
          { status: 401 },
        ),
      ),
    );
    const { store } = renderWithProviders(<ChatWidget />, {
      token: "test-token",
    });

    await send("Hello");

    await expect.poll(() => store.getState().auth.token).toBeNull();
  });
  it("restores the saved conversation after a reload", async () => {
    localStorage.setItem("chat_thread_id", "t1");
    server.use(
      http.get(`${API}/chat/t1/messages`, () =>
        HttpResponse.json({
          thread_id: "t1",
          messages: [
            { role: "user", content: "Cancel FI-10239" },
            { role: "assistant", content: "Do you want to cancel it?" },
          ],
          waiting_for: "customer_confirmation",
          question: {
            type: "customer_confirmation",
            action: "cancel_order",
            order_id: "FI-10239",
          },
        }),
      ),
    );
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    expect(
      await screen.findByText("Do you want to cancel it?"),
    ).toBeInTheDocument();
    expect(screen.getByText("Cancel FI-10239")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Yes, cancel it" }),
    ).toBeInTheDocument();
  });

  it("starts a new conversation when the saved thread is gone", async () => {
    localStorage.setItem("chat_thread_id", "t1");
    server.use(
      http.get(`${API}/chat/t1/messages`, () =>
        HttpResponse.json({ detail: "Not found" }, { status: 404 }),
      ),
    );
    const { store } = renderWithProviders(<ChatWidget />, {
      token: "test-token",
    });

    expect(await screen.findByText(/Where is my order\?/)).toBeInTheDocument();
    expect(store.getState().chat.threadId).toBeNull();
    expect(localStorage.getItem("chat_thread_id")).toBeNull();
  });

  it("locks the input while our team reviews a return", async () => {
    localStorage.setItem("chat_thread_id", "t1");
    server.use(
      http.get(`${API}/chat/t1/messages`, () =>
        HttpResponse.json({
          thread_id: "t1",
          messages: [
            { role: "user", content: "Return FI-10236" },
            { role: "assistant", content: "Sent for review." },
          ],
          waiting_for: "admin_approval",
          question: { type: "admin_approval", order_id: "FI-10236" },
        }),
      ),
    );
    renderWithProviders(<ChatWidget />, { token: "test-token" });

    expect(
      await screen.findByText(/reviewing this return/),
    ).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/waiting for our team/i)).toBeDisabled();
  });
});
