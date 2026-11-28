# SME Booking Platform — Business Rules and Policies

The platform lets a customer book up to three services across shops on one date, and these rules decide what can be searched, offered, overridden and committed. They cover the customer booking product only. The separate research evaluation keeps its own frozen policies.

## 1. Booking window and timing

A booking must start between 30 minutes from now and the end of day +30, in Malaysia time.

| Rule | Value | Where it is checked |
| --- | --- | --- |
| Booking horizon | Today to today + 30 days inclusive (Malaysia calendar dates); day +31 rejected | Request entry, search, alternatives, revalidation, confirmation |
| Minimum lead time | Start at least 30 minutes from now; exactly now + 30 min allowed | Search, alternatives, revalidation, confirmation |
| Services per request | 1 to 3 distinct categories, all on one date | Request entry |
| Plan expiry | 15 minutes after search | Booking |
| Time zone | Stored in UTC; read and shown in Asia/Kuala_Lumpur | Everywhere |
| Currency | MYR | Everywhere |

- Booking intervals include the start but not the end, so 13:00–14:00 and 14:00–15:00 do not overlap.
- Customers cannot request overnight windows.
- Dayparts are fixed: morning 06:00–12:00, afternoon 12:00–17:00, evening 17:00–20:00, night 20:00–24:00. The whole service must fit inside the window.
- Search results never hold capacity. Everything is checked again at booking.

## 2. Request handling

The system never invents facts: missing details are asked for, and guesses are labelled and confirmed before booking.

- **Required fields:** at least one service and a date. If either is missing, the system asks one question with concrete answer buttons.
- **Optional fields and defaults:** time defaults to shop opening hours (from now onward if today). Budget, order, gap, span and distance default to no limit. Shop defaults to any active shop in the customer's saved city.
- **Valid values:** the date is not in the past, the window end is after its start, and any budget is above RM0.
- **Supported conditions** form a closed set: exact start, time window, finish-by, order, maximum gap, maximum total span, budget, distance and named shop.
- **Unsupported conditions** (for example "same trainer" or "near an LRT station") get a one-line notice. The search runs on the remaining conditions, and no substitute filter is invented.
- **Ambiguity:** vague times such as "around 5" or "after lunch", and an unqualified "within X", get a question with fixed options. Event-relative times (after work, after class) need an explicit clock time.
- **Assumptions:** typo matches, inferred scope and approximate budgets such as "about RM100" are labelled *assumed*. An approximate budget is treated as a maximum with no tolerance. The customer must confirm every remaining assumption before booking.
- **Budget scope:** a budget is the total for the whole plan unless the customer says "each" or "per".
- **Duplicates:** the same category twice in one request triggers a question.
- **Gemini fallback:** it only interprets wording the grammar parser could not, and cannot change a fact the parser locked. It is limited to 2 attempts of 600 tokens each within a 15-second deadline. Calls are capped at 1,000 per day overall, 200 per account per day, 10 per account per minute and 30 per IP address per minute.
- **Follow-ups:** words such as "also", "instead", "remove" and "new booking" add, replace, remove or start over. A self-contained follow-up with no cue asks whether to add to the plan or start a new booking. Any message after a booking starts a new request.

## 3. Shop and service eligibility

Only active, approved shops with active packages, staff and resources are offered, and the whole service must fit within opening hours.

- **Catalogue facts:** prices, durations and capacity come only from the server catalogue. Prices are prototype terms, not verified operator tariffs.
- **Location:** shops are filtered by the customer's saved city. A named shop overrides the city for that service and stays a hard filter across replies and alternatives.
- **Shop names:** a shop offering one category implies the service. A shop offering several requires a category choice, and an ambiguous name requires a branch choice.
- **Opening hours:** a date exception replaces the weekly hours for that date, including any overnight carry-in from the day before.
- **Candidates:** up to 12 per service, spread across start times and shops. Excluded counts are shown to the customer. Over-budget or distant candidates are kept so they can be shown as acceptable conflicts.

| Service type | Durations offered | Timetable |
| --- | --- | --- |
| Court games (badminton, basketball, tennis, pickleball) | 1, 2, 3 or 4 hours | 1-hour blocks from opening time; choose sport, court, duration, start |
| Karaoke | 1, 2, 3 or 4 hours | 1-hour blocks from opening time; choose room, duration, start |
| Gym and swimming | 1, 2, 2.5, 3, 3.5 or 4 hours | Shop-published starts |
| Hair, nail, facial | Package duration (for example 45-minute nail service) | Shop-published starts |

- Courts and karaoke rooms have no turnover buffer: back-to-back bookings are valid.
- A facial needs both a staff member and a treatment room.

## 4. Travel between appointments

Transfer time between consecutive appointments follows the first matching row below.

| Order | Case | Transfer time |
| --- | --- | --- |
| 1 | Same shop | 0 min |
| 2 | Different shops in the same reviewed building | 5 min walk |
| 3 | Different buildings or unmapped shops within 400 m straight-line | 10 min walk |
| 4 | All other pairs | Stored driving time + 10 min buffer |

- Driving times come from a stored shop-to-shop route table computed without traffic. Search and booking make no live routing calls.
- Seconds round up to whole minutes.
- If a needed driving route is missing, expired or out of date, the plan is marked "travel unverified" and cannot be booked. Unknown travel is never treated as feasible, infeasible or an acceptable conflict.
- Two shops share a building only when that building was explicitly reviewed. Nearby coordinates alone never make a shared building.
- Not modelled: traffic, jams, accidents, travel from the customer's location, and travel to or from the customer's other bookings.

## 5. Conflicts and overrides

Overlaps can never be overridden; travel, budget and distance warnings can be booked only with explicit acceptance.

| Conflict | Recorded when | Customer can override? |
| --- | --- | --- |
| Customer overlap | Appointments overlap each other or the customer's confirmed bookings | No |
| Staff overlap | The same staff member is assigned to overlapping appointments | No |
| Resource overlap | The same court, room or unit is assigned to overlapping appointments | No |
| Travel buffer | Next start is earlier than previous end + transfer time | Yes, explicit acceptance |
| Budget | Total price is above the budget | Yes, explicit acceptance |
| Distance | A venue is outside the radius from KL city centre (3.1390, 101.6869) | Yes, explicit acceptance |

- Only confirmed bookings, including checked-in ones, block capacity.
- Overlaps are checked first. Travel is never reported for a pair that already overlaps.
- Each warning states what failed and by how much (minutes short, RM over, km over).
- Wrong service order is excluded outright, never offered as an acceptable conflict. Maximum gap and total span limits also exclude plans.
- The Python classifier decides. CP-SAT checks the same plans independently, and agreement is logged.

## 6. Ranking and alternatives

Suitable plans rank by 60% review score and 40% proximity, with fixed tie-breaks.

```
utility = 0.6 × normalised review score + 0.4 × proximity
```

- **Proximity** favours a shorter total straight-line distance, normalised over 20 km.
- **Ties** go to the lower total price, then the earlier first start, then a stable slot ID order. For back-to-back requests, same-building plans rank first.
- **Plans with conflicts** are listed after suitable plans. Bookable ones (travel, budget or distance only) come first, ranked by fewer conflicts, then smallest excess. Plans with any overlap are collapsed and cannot be booked.
- **Display:** each group shows 6 plans, with "More schedules" adding 6 more. During progressive search, only fully checked plans appear.
- **Same-day time alternatives** keep the services, date, hard windows, deadlines and chosen shop, package and unit. They rank by total time shift, and only fully feasible ones appear.
- **Booking an alternative** books exactly what was shown. No date, budget, distance or overlap rule is relaxed implicitly, and eligible warnings still need acceptance.
- **No suitable plan:** the system leads with the nearest bookable conflicting plan and the single change that would fix it (raise budget, widen window, next available date).

## 7. Committing a booking

All services in a plan are saved together or not at all, after a full recheck.

1. The plan must still be within its 15-minute expiry.
2. The customer confirms every remaining assumption, tied to the current request revision.
3. The customer explicitly accepts each remaining travel, budget or distance warning. A warning that changed since it was shown needs a fresh review.
4. The server rechecks catalogue facts, occupancy, transfers, the 30-day horizon and the 30-minute lead time.
5. All services commit in one database transaction. The database rejects double-booking of staff and resources, so of two simultaneous bookings for the same slot exactly one succeeds. Any failure rolls back the whole plan.

- An outdated request revision is rejected (HTTP 409), and correcting requirements invalidates older plans and acceptances.
- Bookings and physical units are never permanently deleted. Units are deactivated instead.

## 8. Booking lifecycle and arrival check-in

A booking moves from pending to confirmed, then ends as completed, no-show or cancelled. Check-in is recorded separately and does not change the status.

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Confirmed: confirm (shop or admin)
    Pending --> Cancelled: cancel before confirming
    Confirmed --> Completed: shop or admin; after the end if checked in
    Confirmed --> NoShow: shop or admin; not allowed after check-in
    Confirmed --> Cancelled: customer, shop or admin; after check-in shop or admin only
    NoShow: No-show
    note right of Confirmed
        Blocks capacity.
        Checked in (arrival PIN verified)
        keeps the booking confirmed.
    end note
    Completed --> [*]
    NoShow --> [*]
    Cancelled --> [*]
```

Only confirmed bookings block capacity, and checking in limits which final states are still allowed.

- **Final states:** completed, no-show and cancelled cannot change again. Any other transition is rejected (HTTP 409).
- **Who changes status:** only the booked shop or an admin can confirm, complete or mark a no-show. The customer, the shop or an admin can cancel.
- **Arrival PIN:** the customer generates the PIN and the booked shop verifies it. These are separate actions. Arrival time and verifier are kept in booking history.
- **After check-in:** the booking stays confirmed and keeps blocking capacity. It cannot be marked as a no-show, only the shop or an admin can cancel it, and it can be completed only after its scheduled end.
- **Assignments:** staff and resource assignments are kept after cancellation, no-show and completion, but only confirmed bookings occupy them.

## 9. Accounts and platform

Shops appear only after admin approval, and nobody can register as an admin.

- **Roles:** customer, vendor (shop) and admin. Accounts use JWT authentication.
- **Shop approval:** a new shop starts unapproved and is hidden from customers until an admin approves it. Admins can also revoke approval.
- **Admin accounts:** an admin role cannot be self-registered. The first admin is promoted directly in the database.
- **Visibility:** customers see their own bookings, shops see bookings for their shop, and admins see all.
- **Public codes:** every record keeps its internal ID and also gets a unique, permanent eight-character public code.
- **Recommendations** are separate from scheduling. A recommended service still goes through the normal search, and a recommendation failure never stops booking.
- **Credentials** stay on the server and outside version control.

## 10. Policies not yet defined

The repository defines no rule for the items below. Each would be a new decision.

- Cancellation deadline or late-cancellation fee
- Refunds, deposits and payment
- Penalties for no-shows
- Vendor notifications and a vendor-side booking approval workflow (the specification lists the customer as the only role in scope)
- Retention period for customer messages (the specification asks for one, but none is set)
