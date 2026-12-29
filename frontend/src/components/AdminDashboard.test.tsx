import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";

import AdminDashboard from "./AdminDashboard";
import { renderWithProviders } from "../test/render";
import { API, server } from "../test/server";
import type { ReturnRequest } from "../types/api";

function makeRequest(overrides: Partial<ReturnRequest> = {}): ReturnRequest {
  return {
    id: 1,
    order_id: "FI-10236",
    amount_eur: "219.00",
    status: "pending",
    created_at: "2026-12-20T10:00:00",
    ...overrides,
  };
}

describe("AdminDashboard", () => {
  it("shows an empty state when nothing is pending", async () => {
    renderWithProviders(<AdminDashboard />, { token: "test-token" });
    expect(
      await screen.findByText(/nothing waiting on you/i),
    ).toBeInTheDocument();
  });

  it("lists pending returns and the orders table", async () => {
    server.use(
      http.get(`${API}/admin/returns`, () =>
        HttpResponse.json([makeRequest()]),
      ),
    );
    renderWithProviders(<AdminDashboard />, { token: "test-token" });

    expect(
      await screen.findByText(/returns awaiting approval \(1\)/i),
    ).toBeInTheDocument();
    expect(screen.getByText("EUR 219.00")).toBeInTheDocument();
    expect(screen.getByText("Request #1, order FI-10236")).toBeInTheDocument();
    expect(
      await screen.findByRole("cell", { name: "FI-10234" }),
    ).toBeInTheDocument();
  });

  it("approves a return, refreshes the list and shows the customer reply", async () => {
    let pending = [makeRequest()];
    let sentBody: unknown = null;
    server.use(
      http.get(`${API}/admin/returns`, () => HttpResponse.json(pending)),
      http.post(
        `${API}/admin/returns/:id/decision`,
        async ({ request, params }) => {
          sentBody = await request.json();
          pending = pending.filter((r) => String(r.id) !== params.id);
          return HttpResponse.json({
            request_id: 1,
            status: "approved",
            customer_reply:
              "Your return was approved. Posti code JJFIRET00000001.",
          });
        },
      ),
    );
    renderWithProviders(<AdminDashboard />, { token: "test-token" });

    await userEvent
      .setup()
      .click(await screen.findByRole("button", { name: "Approve" }));

    expect(
      await screen.findByText(/nothing waiting on you/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Customer was told: Your return was approved/),
    ).toBeInTheDocument();
    expect(sentBody).toEqual({ approved: true });
  });

  it("shows the conflict when someone else decided first", async () => {
    server.use(
      http.get(`${API}/admin/returns`, () =>
        HttpResponse.json([makeRequest()]),
      ),
      http.post(`${API}/admin/returns/:id/decision`, () =>
        HttpResponse.json(
          {
            detail: "Return request 1 is no longer pending",
            request_id: "req-409",
          },
          { status: 409 },
        ),
      ),
    );
    renderWithProviders(<AdminDashboard />, { token: "test-token" });

    await userEvent
      .setup()
      .click(await screen.findByRole("button", { name: "Reject" }));

    expect(
      await screen.findByText(/no longer pending \(request id: req-409\)/i),
    ).toBeInTheDocument();
  });

  it("shows an error banner when the list fails", async () => {
    server.use(
      http.get(`${API}/admin/returns`, () =>
        HttpResponse.json(
          { detail: "Database is down", request_id: "req-500" },
          { status: 500 },
        ),
      ),
    );
    renderWithProviders(<AdminDashboard />, { token: "test-token" });

    expect(
      await screen.findByText(/database is down \(request id: req-500\)/i),
    ).toBeInTheDocument();
  });
});
