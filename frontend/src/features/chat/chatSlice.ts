import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import { loggedOut } from "../auth/authSlice";
import type {
  ChatMessage,
  ChatTurn,
  PendingQuestion,
  WaitingFor,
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

const initialState: ChatState = {
  threadId: null,
  messages: [],
  draft: "",
  step: null,
  sending: false,
  waitingFor: null,
  question: null,
  error: "",
};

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
    conversationReset: () => initialState,
  },
  // A different person may log in next on this browser: never show them this chat.
  extraReducers: (builder) => {
    builder.addCase(loggedOut, () => initialState);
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
} = chatSlice.actions;

export default chatSlice.reducer;
