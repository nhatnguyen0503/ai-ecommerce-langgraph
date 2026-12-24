# Order and return lifecycle

This document is the design for cancelling orders and completing returns. Each status
change below is a **state machine transition**: anything not listed is not allowed, and the
service layer rejects it.

Background: under EU consumer law the customer may withdraw from an online purchase within
14 days. The shop must refund within 14 days, but **may withhold the refund until it has
received the goods back** (or proof that they were sent). That rule is why refunds below
happen when the parcel reaches the warehouse, not when the customer asks.

## Order

```mermaid
stateDiagram-v2
    [*] --> processing
    processing --> in_transit: shipped
    in_transit --> ready_for_pickup: arrived at pickup point
    in_transit --> delivered: home delivery
    ready_for_pickup --> delivered: customer picks up

    processing --> cancelled: customer cancels
    in_transit --> cancellation_requested: customer cancels
    ready_for_pickup --> cancellation_requested: customer cancels
    cancellation_requested --> cancelled: parcel back at warehouse
    cancellation_requested --> delivered: intercept failed

    delivered --> returned: return refunded
    cancelled --> [*]
    returned --> [*]
```

New statuses:

- `cancellation_requested`: Posti has been asked to stop the parcel (or send it back from
  the pickup point). No refund yet: we wait until the parcel is back.
- `cancelled`: final. Refunded.
- `returned`: the order was delivered, then returned and refunded. Final.

## Return request

```mermaid
stateDiagram-v2
    [*] --> auto_approved: up to 100 EUR
    [*] --> pending: over 100 EUR
    pending --> approved: admin approves
    pending --> rejected: admin rejects
    auto_approved --> awaiting_return: Posti return label created
    approved --> awaiting_return: Posti return label created
    awaiting_return --> refunded: warehouse receives the parcel
    rejected --> [*]
    refunded --> [*]
```

The four existing statuses (`pending`, `approved`, `rejected`, `auto_approved`) are kept, so
the refund graph from #16 keeps working. `awaiting_return` and `refunded` are new.

## Transitions with side effects

| # | Entity | From -> To | Who | Side effects |
|---|---|---|---|---|
| 1 | Order | processing -> `cancelled` | customer (confirmed in chat) | refund issued; event `cancelled` |
| 2 | Order | in_transit / ready_for_pickup -> `cancellation_requested` | customer (confirmed in chat) | Posti intercept requested (mock); event `cancellation_requested` |
| 3 | Order | cancellation_requested -> `cancelled` | warehouse staff | refund issued; event `cancelled` |
| 4 | Order | cancellation_requested -> `delivered` | system (Posti reports delivery) | event `intercept_failed`; the customer can still open a return within 14 days |
| 5 | Return | auto_approved / approved -> `awaiting_return` | system | Posti return label created (idempotent); event `return_label_created` |
| 6 | Return + Order | awaiting_return -> `refunded`, delivered -> `returned` | warehouse staff | refund issued; event `return_received` |

- Money moves in **three places only** (rows 1, 3 and 6), and all three go through one
  function, `issue_refund()`.
- The delivery address can still change only in `processing` and `in_transit`; an order in
  `cancellation_requested` cannot be redirected.
- The LLM never triggers a transition on its own: the customer confirms cancellations, an
  admin decides large returns, and warehouse staff confirm that a parcel arrived.

## Decisions

1. **Intercepts can fail.** Stopping a parcel that is already moving is a request, not a
   guarantee, so there is an intermediate `cancellation_requested` status. If the parcel is
   delivered anyway, the order becomes `delivered` and the normal return flow applies.
2. **No admin approval for cancellations.** The goods have not reached the customer and the
   refund waits for the parcel to come back, so the risk is low. The customer confirms.
3. **A separate `refunds` table.** One row per refunded order, used by both cancellations and
   returns. A unique `order_id` makes refunding twice impossible at the database level.
4. **Whole orders only.** No partial returns: the amount is always the order total.
5. **Free return label.** EU law lets the shop charge the customer for return shipping; this
   shop chooses not to, to keep the flow and the refund amount simple.
6. **Warehouse staff confirm arrivals.** For now with a script, later with a button in the
   admin dashboard. Never the customer or the LLM.

## New table: `refunds`

| Column | Notes |
|---|---|
| `id` | primary key |
| `order_id` | FK to `orders`, **unique**: an order is refunded at most once |
| `amount_eur` | `Numeric(10, 2)`, copied from the order total |
| `reason` | `cancellation` or `return` |
| `created_at` | when the refund was issued |

Payments are mocked: creating the row means the refund was paid. With a real payment
provider, `issue_refund()` would send the refund id as an **idempotency key**, so a retried
request can never pay twice.

## New `order_events` types

`cancelled`, `cancellation_requested`, `intercept_failed`, `return_label_created`,
`return_received`, `refund_issued`

## Out of scope

- Partial returns (some items of an order).
- Inspecting the condition of returned goods before refunding.
- Expiring a return when the customer never sends the parcel.
- Real Posti and payment provider APIs (both are mocked).

## Implementation

| # | Transition | Code | Triggered by |
|---|---|---|---|
| 1 | processing -> `cancelled` | `OrderService.cancel_order()` | the chat, after the customer confirms |
| 2 | in_transit / ready_for_pickup -> `cancellation_requested` | `OrderService.cancel_order()` | the chat, after the customer confirms |
| 3 | cancellation_requested -> `cancelled` | `OrderService.confirm_parcel_returned()` | `scripts/warehouse.py parcel-back` |
| 4 | cancellation_requested -> `delivered` | not implemented yet (needs Posti tracking) | - |
| 5 | approved -> `awaiting_return` | `OrderService.create_return_label()` | the graph's `finalize` node |
| 6 | awaiting_return -> `refunded`, delivered -> `returned` | `OrderService.receive_returned_parcel()` | `scripts/warehouse.py return-received` |

Every refund goes through `OrderService._issue_refund()`, which returns the existing refund if
there is one; the UNIQUE `refunds.order_id` is the last line of defence. The Posti client is a
fake behind the `PostiClient` protocol (`app/integrations/posti.py`) and is called with the
idempotency key `return-request-<id>`. Warehouse actions require an admin account.
