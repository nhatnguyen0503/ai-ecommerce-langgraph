import { configureStore } from "@reduxjs/toolkit";
import chatReducer, { saveThreadId } from "./features/chat/chatSlice";
import authReducer, { saveToken } from "./features/auth/authSlice";
import { backendApi } from "./services/backendApi";

export function makeStore() {
  const store = configureStore({
    reducer: {
      auth: authReducer,
      chat: chatReducer,
      [backendApi.reducerPath]: backendApi.reducer,
    },
    middleware: (getDefaultMiddleware) =>
      getDefaultMiddleware().concat(backendApi.middleware),
  });

  // Persist the token whenever it changes (side effect lives outside the reducer).
  let lastToken = store.getState().auth.token;
  store.subscribe(() => {
    const token = store.getState().auth.token;
    if (token !== lastToken) {
      lastToken = token;
      saveToken(token);
    }
  });
  // Persist the thread ID whenever it changes (side effect lives outside the reducer).
  let lastThreadId = store.getState().chat.threadId;
  store.subscribe(() => {
    const threadId = store.getState().chat.threadId;
    if (threadId !== lastThreadId) {
      lastThreadId = threadId;
      saveThreadId(threadId);
    }
  });

  return store;
}

export const store = makeStore();

export type AppStore = ReturnType<typeof makeStore>;
export type RootState = ReturnType<AppStore["getState"]>;
export type AppDispatch = AppStore["dispatch"];
