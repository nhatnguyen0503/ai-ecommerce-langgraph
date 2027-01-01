import { useEffect, useRef, useState, type FormEvent } from "react";
import type { FetchBaseQueryError } from "@reduxjs/toolkit/query";
import { useAppDispatch, useAppSelector } from "../hooks";
import { loggedOut } from "../features/auth/authSlice";
import {
  conversationReset,
  historyLoaded,
  sendFailed,
  sendStarted,
  stepStarted,
  streamEnded,
  threadStarted,
  tokenReceived,
  turnFinished,
} from "../features/chat/chatSlice";
import { ChatStreamError, streamChat } from "../services/chatStream";
import {
  useConfirmChatMutation,
  useGetChatHistoryQuery,
} from "../services/backendApi";
import { queryErrorText } from "../services/queryError";
import type { PendingQuestion } from "../types/api";

// Graph node -> what the customer sees while it runs.
const STEP_LABELS: Record<string, string> = {
  extract_intent: "Reading your message…",
  lookup_order: "Looking up your order…",
  check_eligibility: "Checking the 14-day return window…",
  approval_gate: "Checking the refund amount…",
  escalate_for_approval: "Sending your return for review…",
  confirm_cancel: "Preparing the cancellation…",
  apply_cancellation: "Cancelling your order…",
  finalize: "Finishing up…",
  acknowledge: "Writing a reply…",
  respond: "Writing a reply…",
};

function questionText(q: PendingQuestion): string {
  if (q.action === "cancel_order") {
    const status = q.status ? ` It is ${q.status.replace(/_/g, " ")}.` : "";
    return `Cancel order ${q.order_id}?${status}`;
  }
  return "Please confirm to continue.";
}

export default function ChatWidget() {
  const dispatch = useAppDispatch();
  const token = useAppSelector((s) => s.auth.token);
  const {
    threadId,
    messages,
    draft,
    step,
    sending,
    waitingFor,
    question,
    error,
  } = useAppSelector((s) => s.chat);
  const [input, setInput] = useState("");
  const [confirmChat] = useConfirmChatMutation();
  const bottomRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // After a reload we only know the thread id: read its messages once.
  const needsHistory = threadId !== null && messages.length === 0 && !sending;
  // While our team reviews a return, check the thread now and then for the decision.
  const waitingForAdmin = waitingFor === "admin_approval";
  const { currentData: polled } = useGetChatHistoryQuery(threadId ?? "", {
    skip: !threadId || !waitingForAdmin,
    pollingInterval: 15_000,
  });

  useEffect(() => {
    if (polled && polled.waiting_for !== "admin_approval") {
      dispatch(historyLoaded(polled)); // shows the decision and unlocks the input
    }
  }, [polled, dispatch]);
  const {
    currentData: history,
    error: historyError,
    isFetching: loadingHistory,
  } = useGetChatHistoryQuery(threadId ?? "", { skip: !needsHistory });

  useEffect(() => {
    if (history) dispatch(historyLoaded(history));
  }, [history, dispatch]);

  // The thread is gone (e.g. after reset_demo) or not ours: start clean, no error.
  useEffect(() => {
    if (
      historyError &&
      "status" in historyError &&
      historyError.status === 404
    ) {
      dispatch(conversationReset());
    }
  }, [historyError, dispatch]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, draft]);

  // Leaving the page stops reading the stream.
  useEffect(() => () => abortRef.current?.abort(), []);

  async function handleSend(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const text = input.trim();
    if (!text || sending || !token) return;
    setInput("");
    dispatch(sendStarted(text));

    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamChat(
        { message: text, threadId, token, signal: controller.signal },
        (event) => {
          switch (event.event) {
            case "thread":
              dispatch(threadStarted(event.data.thread_id));
              break;
            case "status":
              dispatch(stepStarted(event.data.node));
              break;
            case "token":
              dispatch(tokenReceived(event.data.text));
              break;
            case "done":
              dispatch(turnFinished(event.data));
              break;
            case "error":
              dispatch(sendFailed(event.data.detail));
              break;
          }
        },
      );
      dispatch(streamEnded());
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ChatStreamError && err.status === 401) {
        dispatch(loggedOut()); // RequireAuth sends the user to the login page
        return;
      }
      dispatch(
        sendFailed(
          err instanceof ChatStreamError
            ? err.message
            : "Cannot reach the support agent. Please try again.",
        ),
      );
    }
  }

  async function answer(confirmed: boolean) {
    if (!threadId) return;
    dispatch(sendStarted(confirmed ? "Yes, cancel it" : "No, keep it"));
    try {
      const turn = await confirmChat({ threadId, confirmed }).unwrap();
      dispatch(turnFinished(turn));
    } catch (err) {
      dispatch(
        sendFailed(
          queryErrorText(
            err as FetchBaseQueryError,
            "Could not send your answer.",
          ),
        ),
      );
    }
  }

  const mustAnswer =
    waitingFor === "customer_confirmation" && question !== null;

  return (
    <div className="card chat-card">
      {waitingFor === "admin_approval" && (
        <div className="status-banner">
          Our team is reviewing this return request. Start a new conversation to
          ask about something else.
        </div>
      )}
      <div className="chat-messages">
        {messages.length === 0 && !sending && !loadingHistory && (
          <div className="empty-state">
            Try: "Where is my order?" with one of your order numbers, or "I want
            to return my order, it doesn't fit."
          </div>
        )}
        {loadingHistory && (
          <div className="chat-step" role="status">
            Loading your conversation…
          </div>
        )}
        {messages.map((m, i) => (
          <div
            key={i}
            className={`bubble ${m.role === "user" ? "user" : "assistant"}`}
          >
            {m.content}
          </div>
        ))}
        {sending && draft && (
          <div className="bubble assistant streaming">{draft}</div>
        )}
        {sending && !draft && (
          <div className="chat-step" role="status">
            {step ? (STEP_LABELS[step] ?? "Working…") : "Sending…"}
          </div>
        )}
        {mustAnswer && (
          <div className="confirm-box">
            <p>{questionText(question)}</p>
            <div className="decision-buttons">
              <button className="primary-button" onClick={() => answer(true)}>
                Yes, cancel it
              </button>
              <button onClick={() => answer(false)}>No, keep it</button>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>
      {error && (
        <div
          className="status-banner"
          style={{ background: "#fbe3e3", color: "#c23636" }}
        >
          {error}
        </div>
      )}
      <form className="chat-input-row" onSubmit={handleSend}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            waitingForAdmin
              ? "Waiting for our team's decision…"
              : "Ask about an order or request a return..."
          }
          disabled={sending || mustAnswer || waitingForAdmin}
        />
        <button
          type="submit"
          disabled={sending || mustAnswer || waitingForAdmin || !input.trim()}
        >
          {sending ? "Sending..." : "Send"}
        </button>
      </form>
      <div className="hint">
        Sample orders: FI-10234 to FI-10240 (each account sees only its own).{" "}
        <button
          className="link-button"
          onClick={() => dispatch(conversationReset())}
          disabled={sending}
        >
          New conversation
        </button>
      </div>
    </div>
  );
}
