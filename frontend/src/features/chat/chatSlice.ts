import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import { loggedOut } from "../auth/authSlice";
import type {
  ChatMessage,
  ChatTurn,
  PendingQuestion,
  WaitingFor,
  ChatHistory,
} from "../../types/api";

interface ChatState {
  threadId: string | null;
  messages: ChatMessage[];
  draft: string; // reply text streamed so far in this turn
  step: string | null; // graph node running now
  sending: boolean;
  waitingFor: WaitingFor | null;
  question: PendingQuestion | null;
  error: string;
}

const THREAD_KEY = "chat_thread_id";

function loadThreadId(): string | null {
  try {
    return window.localStorage.getItem(THREAD_KEY);
  } catch {
    return null;
  }
}

export function saveThreadId(threadId: string | null): void {
  try {
    if (threadId) window.localStorage.setItem(THREAD_KEY, threadId);
    else window.localStorage.removeItem(THREAD_KEY);
  } catch {
    /* ignore */
  }
}

// A reset (new conversation, logout) must NOT read the saved thread back.
const emptyState: ChatState = {
  threadId: null,
  messages: [],
  draft: "",
  step: null,
  sending: false,
  waitingFor: null,
  question: null,
  error: "",
};

// Only when the app starts: pick up the thread from before the reload.
const initialState = (): ChatState => ({
  ...emptyState,
  threadId: loadThreadId(),
});

export const chatSlice = createSlice({
  name: "chat",
  initialState,
  reducers: {
    // Also used for the Yes/No answer: both are a customer message that starts a turn.
    sendStarted(state, action: PayloadAction<string>) {
      state.messages.push({ role: "user", content: action.payload });
      state.sending = true;
      state.draft = "";
      state.step = null;
      state.error = "";
      state.waitingFor = null;
      state.question = null;
    },
    threadStarted(state, action: PayloadAction<string>) {
      state.threadId = action.payload;
    },
    historyLoaded(state, action: PayloadAction<ChatHistory>) {
      const history = action.payload;
      state.threadId = history.thread_id;
      state.messages = history.messages;
      state.waitingFor = history.waiting_for;
      state.question = history.question;
    },
    stepStarted(state, action: PayloadAction<string>) {
      state.step = action.payload;
    },
    tokenReceived(state, action: PayloadAction<string>) {
      state.draft += action.payload;
    },
    turnFinished(state, action: PayloadAction<ChatTurn>) {
      const turn = action.payload;
      const reply = turn.reply ?? state.draft;
      if (reply) state.messages.push({ role: "assistant", content: reply });
      state.threadId = turn.thread_id;
      state.waitingFor = turn.waiting_for;
      state.question = turn.question;
      state.sending = false;
      state.draft = "";
      state.step = null;
    },
    sendFailed(state, action: PayloadAction<string>) {
      state.sending = false;
      state.draft = "";
      state.step = null;
      state.error = action.payload;
    },
    // The stream closed without "done" or "error" (network drop, server restart).
    streamEnded(state) {
      if (!state.sending) return;
      state.sending = false;
      state.draft = "";
      state.step = null;
      state.error = "The connection was lost. Please try again.";
    },
    conversationReset: () => emptyState,
  },
  // A different person may log in next on this browser: never show them this chat.
  extraReducers: (builder) => {
    builder.addCase(loggedOut, () => emptyState);
  },
});

export const {
  sendStarted,
  threadStarted,
  stepStarted,
  tokenReceived,
  turnFinished,
  sendFailed,
  streamEnded,
  conversationReset,
  historyLoaded,
} = chatSlice.actions;

export default chatSlice.reducer;
