// Mirrors backend/app/schemas.py - keep in sync when the Pydantic models change.

export interface OrderItem {
  name: string;
  qty: number;
  price: number;
}

export interface Order {
  id: string;
  customer_name: string;
  customer_email: string;
  items: OrderItem[];
  total_amount: number;
  currency: string;
  status: string;
  warehouse: string;
  order_date: string; // ISO 8601 datetime string (JSON has no Date type)
  delivered_date: string | null;
}

export interface ReturnEligibility {
  eligible: boolean;
  days_since_delivery: number | null;
  reason: string;
}

// Mirrors error_response()  in backend/app/errors.py
// For 422 validation errors FastAPI returns `detail` as a list of objects
export interface ApiErrorBody {
  detail: string | ValidationErrorItem[];
  request_id: string;
}

export interface ValidationErrorItem {
  loc: (string | number)[];
  msg: string;
  type: string;
}

// --- Chat history shown in the widget ---
export type ChatRole = "user" | "assistant";

export interface ChatMessage {
  role: ChatRole;
  content: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
}

export interface CurrentUser {
  id: number;
  email: string;
  role: "customer" | "admin";
}

// --- Chat (backend/app/routers/chat.py) ---
export type WaitingFor = "customer_confirmation" | "admin_approval";

export interface PendingQuestion {
  type: WaitingFor;
  action?: string;
  order_id?: string;
  status?: string;
}

/** Same shape as the backend's ChatOut, and the data of the "done" event. */
export interface ChatTurn {
  thread_id: string;
  reply: string | null;
  waiting_for: WaitingFor | null;
  question: PendingQuestion | null;
}

/** Same shape as the backend's HistoryOut (GET /chat/{thread_id}/messages). */
export interface ChatHistory {
  thread_id: string;
  messages: ChatMessage[];
  waiting_for: WaitingFor | null;
  question: PendingQuestion | null;
}

export type ChatStreamEvent =
  | { event: "thread"; data: { thread_id: string } }
  | { event: "status"; data: { node: string } }
  | { event: "token"; data: { text: string } }
  | { event: "done"; data: ChatTurn }
  | { event: "error"; data: { detail: string } };

// --- Admin (backend/app/routers/admin.py) ---
export interface ReturnRequest {
  id: number;
  order_id: string;
  amount_eur: string; // Decimal is sent as a string, e.g. "219.00"
  status: string;
  created_at: string;
}

export interface ReturnDecision {
  request_id: number;
  status: "approved" | "rejected";
  customer_reply: string | null;
}
