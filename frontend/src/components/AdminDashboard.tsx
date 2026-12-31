import { useState } from "react";
import {
  useDecideReturnMutation,
  useListReturnsQuery,
} from "../services/backendApi";
import { queryErrorText } from "../services/queryError";
import type { ReturnDecision } from "../types/api";
import OrdersTable from "./OrdersTable";

const POLL_MS = 10000; // new requests come from customers' chats

export default function AdminDashboard() {
  const { data: requests = [], error: listError } = useListReturnsQuery(
    undefined,
    {
      pollingInterval: POLL_MS,
    },
  );
  const [
    decideReturn,
    { isLoading: deciding, originalArgs, error: decideError },
  ] = useDecideReturnMutation();
  const [last, setLast] = useState<ReturnDecision | null>(null);

  const busyId = deciding ? originalArgs?.id : null;
  const error = queryErrorText(
    listError ?? decideError,
    "Failed to load admin data.",
  );

  async function decide(id: number, approved: boolean) {
    try {
      setLast(await decideReturn({ id, approved }).unwrap());
    } catch {
      /* shown through decideError */
    }
  }

  return (
    <div>
      {error && (
        <div
          className="status-banner"
          style={{ background: "#fbe3e3", color: "#c23636" }}
        >
          {error}
        </div>
      )}
      <OrdersTable />

      <div className="card">
        <h2 className="section-title" style={{ marginTop: 0 }}>
          Returns awaiting approval ({requests.length})
        </h2>
        {requests.length === 0 && (
          <div className="empty-state">Nothing waiting on you right now.</div>
        )}
        <div className="approval-list">
          {requests.map((r) => (
            <div
              key={r.id}
              className="approval-item card"
              style={{ padding: 12 }}
            >
              <div>
                <div>
                  <span className="amount">EUR {r.amount_eur}</span>{" "}
                  <span className="badge pending">pending</span>
                </div>
                <div className="approval-meta">
                  Request #{r.id}, order {r.order_id}
                </div>
                <div className="approval-meta">
                  Requested {new Date(r.created_at).toLocaleString("fi-FI")}
                </div>
              </div>
              <div className="decision-buttons">
                <button
                  className="approve-btn"
                  disabled={busyId === r.id}
                  onClick={() => decide(r.id, true)}
                >
                  Approve
                </button>
                <button
                  className="reject-btn"
                  disabled={busyId === r.id}
                  onClick={() => decide(r.id, false)}
                >
                  Reject
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {last && (
        <div className="card" role="status">
          <div>
            Request #{last.request_id}:{" "}
            <span className={`badge ${last.status}`}>{last.status}</span>
          </div>
          {last.customer_reply && (
            <div className="approval-meta">
              Customer was told: {last.customer_reply}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
