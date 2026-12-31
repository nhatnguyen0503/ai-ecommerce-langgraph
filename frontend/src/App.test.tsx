import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";

import App from "./App";
import { backendApi } from "./services/backendApi";
import { renderWithProviders } from "./test/render";
import { API, server } from "./test/server";

describe("header links", () => {
  it("shows the admin dashboard link to an admin", async () => {
    renderWithProviders(<App />, { route: "/chat", token: "test-token" });

    expect(
      await screen.findByRole("link", { name: "Admin dashboard" }),
    ).toBeInTheDocument();
  });

  it("hides the admin dashboard link from a customer", async () => {
    server.use(
      http.get(`${API}/auth/me`, () =>
        HttpResponse.json({
          id: 2,
          email: "aino@example.fi",
          role: "customer",
        }),
      ),
    );
    const { store } = renderWithProviders(<App />, {
      route: "/chat",
      token: "test-token",
    });

    // Wait until /auth/me has answered; before that the link is hidden for everyone.
    await waitFor(() =>
      expect(backendApi.endpoints.me.select()(store.getState()).isSuccess).toBe(
        true,
      ),
    );
    expect(
      screen.queryByRole("link", { name: "Admin dashboard" }),
    ).not.toBeInTheDocument();
  });

  it("hides the admin dashboard link when logged out", () => {
    renderWithProviders(<App />, { route: "/login" });

    expect(
      screen.queryByRole("link", { name: "Admin dashboard" }),
    ).not.toBeInTheDocument();
  });

  it("hides the admin dashboard link after logout", async () => {
    renderWithProviders(<App />, { route: "/chat", token: "test-token" });
    await screen.findByRole("link", { name: "Admin dashboard" });

    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Logout" }));

    expect(
      screen.queryByRole("link", { name: "Admin dashboard" }),
    ).not.toBeInTheDocument();
  });
});
