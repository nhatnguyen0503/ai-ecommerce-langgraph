import { describe, expect, it } from "vitest";
import { makeStore } from "../../store";
import { loggedOut } from "../auth/authSlice";
import { conversationReset, threadStarted } from "./chatSlice";

describe("saved chat thread", () => {
  it("is saved when a thread starts and removed on logout", () => {
    const store = makeStore();
    store.dispatch(threadStarted("t1"));
    expect(localStorage.getItem("chat_thread_id")).toBe("t1");

    store.dispatch(loggedOut());
    expect(localStorage.getItem("chat_thread_id")).toBeNull();
  });

  it("is not read back by New conversation", () => {
    localStorage.setItem("chat_thread_id", "t1");
    const store = makeStore();
    expect(store.getState().chat.threadId).toBe("t1");

    store.dispatch(conversationReset());
    expect(store.getState().chat.threadId).toBeNull();
    expect(localStorage.getItem("chat_thread_id")).toBeNull();
  });
});
