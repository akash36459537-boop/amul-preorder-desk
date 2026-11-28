# Amul Parlour Pre-Order Desk

A FastAPI + SQLAlchemy + SQLite backend with three roles, an order and stock engine,
per-parlour analytics, offline complaint triage and a small web console.
All data is synthetic.

Contents: [Run guide](#run-guide) · [High-Level Design](#high-level-design) ·
[Low-Level Design](#low-level-design) · [SQL results](#sql-results) ·
[Triage evaluation](#triage-evaluation) · [Verification log](#verification-log)

## Run guide

Python 3.11 or newer. Run every command from the repository root.

```bash
python3 -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                # then set JWT_SECRET (32+ characters)
python -c "import secrets; print(secrets.token_hex(32))"   # one way to make a secret
python make_seed.py seed_data
python -m app.seed seed_data        # drops, recreates and loads all tables
uvicorn app.main:app --reload
pytest                              # uses its own temporary database
```

* Console: <http://127.0.0.1:8000/console/>
* API documentation: <http://127.0.0.1:8000/docs>. For protected routes, press
  **Authorize** and enter `Bearer <access_token>`.
* Live-server option: keep uvicorn running, serve the `static/` folder on port 5500
  (an editor's live-server, or `python -m http.server 5500 -d static`), and open
  `http://localhost:5500` or `http://127.0.0.1:5500`. Only these two cross-origin
  addresses are allowed. The console always calls `http://127.0.0.1:8000`, so when
  using port 8000 open it through `127.0.0.1`, not `localhost`.

Demo accounts, all with password `Amul@2606` (seed data only):
`admin@desk.test`, `manager1@desk.test` to `manager6@desk.test`,
`customer1@mail.test` to `customer40@mail.test`.

## High-Level Design

```
+-----------------+  HTTP + JSON   +---------------------------------------------+
| Browser console | -------------> | FastAPI application                         |
| static/         | <------------- | CORS, timing/logging, auth and role checks, |
+-----------------+  Bearer token  | routes                                      |
                                   +------+-------------------------------+------+
                                          |                               |
                                          v                               v
                                   +--------------+               +----------------+
                                   | SQLAlchemy   |               | app/triage.py  |
                                   +------+-------+               +-------+--------+
                                          v                               v
                                   +--------------+               +----------------+
                                   | SQLite file  |               | mock_desk_ai.py|
                                   +--------------+               +----------------+
```

| Component | Responsibility |
|---|---|
| Browser console | Login, order table, status buttons, complaint form |
| FastAPI application | Validation, authentication, business rules, background notification |
| SQLAlchemy layer | Models, queries and transactions |
| SQLite file | Stores the six tables |
| Mock AI stand-in | Offline chat reply and embedding for complaints |

### Path of "customer places an order"

1. The client sends `POST /orders` with a bearer token and a JSON body. (The console
   lists orders and files complaints; orders are placed through the API, for example from `/docs`.)
2. The timing middleware starts a timer. CORS handling applies to cross-origin calls.
3. `get_current_user` decodes the JWT and loads the user; `require_roles("customer")` checks the role.
4. Pydantic validates the slot, the number of lines, quantities and duplicate products (422 on failure).
5. The route checks the parlour, then each line in order: product exists (404), belongs
   to the parlour (400), has enough stock (409).
6. The total is calculated from database prices.
7. Each stock level is reduced with `UPDATE ... WHERE stock >= quantity`, so two
   simultaneous requests cannot oversell.
8. The order, its lines and the stock changes are committed in one transaction. Any
   failure before the commit leaves all of them unchanged.
9. The route returns 201 with the order; the middleware adds `x-process-time` and writes one log line.

## Low-Level Design

### Tables

PK = primary key, FK = foreign key. Columns are NOT NULL unless marked nullable.

**parlours**

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| name | VARCHAR(100) | |
| city | VARCHAR(60) | |

**users**

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| full_name | VARCHAR(80) | |
| email | VARCHAR(254) | UNIQUE |
| role | VARCHAR(20) | CHECK `ck_user_role`: customer, parlour_manager, admin |
| parlour_id | INTEGER | nullable, FK parlours.id |
| hashed_password | VARCHAR(100) | |

**products**

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| parlour_id | INTEGER | FK parlours.id |
| name | VARCHAR(100) | |
| category | VARCHAR(30) | |
| price_inr | INTEGER | CHECK `ck_price_pos`: > 0 |
| stock | INTEGER | CHECK `ck_stock_nonneg`: >= 0 |

**orders**

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| customer_id | INTEGER | FK users.id |
| parlour_id | INTEGER | FK parlours.id |
| pickup_slot | VARCHAR(5) | |
| status | VARCHAR(12) | |
| placed_on | DATE | |
| total_inr | INTEGER | |

**order_items** (many-to-many junction between orders and products)

| Column | Type | Constraints |
|---|---|---|
| order_id | INTEGER | composite PK, FK orders.id |
| product_id | INTEGER | composite PK, FK products.id |
| quantity | INTEGER | |
| unit_price_inr | INTEGER | price at order time |

**complaints**

| Column | Type | Constraints |
|---|---|---|
| id | INTEGER | PK |
| customer_id | INTEGER | FK users.id |
| parlour_id | INTEGER | FK parlours.id |
| text | TEXT | |
| true_category | VARCHAR(10) | nullable (NULL for API complaints) |
| true_priority | VARCHAR(2) | nullable (NULL for API complaints) |
| created_on | DATE | |
| category | VARCHAR(10) | |
| priority | VARCHAR(2) | |
| sentiment | VARCHAR(10) | |
| summary | VARCHAR(200) | |
| needs_review | BOOLEAN | |
| embedding | TEXT | JSON list of floats |

Relationships using `back_populates`: Parlour ⇄ products, Parlour ⇄ orders,
User ⇄ orders, Order ⇄ items, Product ⇄ order_items. Foreign keys are enforced with
`PRAGMA foreign_keys=ON`.

### Order status state machine

| From | Allowed to |
|---|---|
| placed | accepted, cancelled |
| accepted | preparing, cancelled |
| preparing | ready |
| ready | collected |
| collected | none (final) |
| cancelled | none (final) |

A customer may only cancel their own order while it is `placed`. A manager acts on
their own parlour and an admin on any. Cancelling returns the stock. A move to
`ready` queues one notification line.

### Endpoints

| Method | Path | Roles | Success |
|---|---|---|---|
| POST | /auth/register | public | 201 |
| POST | /auth/login | public | 200 |
| GET | /users/me | any logged-in user | 200 |
| POST | /orders | customer | 201 |
| GET | /orders | any logged-in user (filtered by role) | 200 |
| GET | /orders/{order_id} | any logged-in user (filtered by role) | 200 |
| PATCH | /orders/{order_id}/status | customer (cancel own), parlour_manager (own parlour), admin | 200 |
| GET | /admin/analytics/parlours | admin | 200 |
| POST | /parlours/{parlour_id}/documents | parlour_manager (own parlour), admin | 201 |
| GET | /parlours/{parlour_id}/documents/{name} | parlour_manager (own parlour), admin | 200 |
| POST | /complaints | customer | 201 |
| GET | /complaints | parlour_manager (own parlour), admin | 200 |
| GET | /complaints/similar | parlour_manager (own parlour), admin | 200 |

The console is mounted as static files at `/console/`.

### Design decisions

* **All-or-nothing orders:** every line is validated before any write, and one commit
  covers the order and the stock. The conditional stock update protects against races.
* **Status races:** the status update also checks the old status, so two simultaneous
  cancellations cannot return the stock twice.
* **Hidden orders:** an order the caller cannot see returns 404 on read.
* **Analytics:** the `collected` condition is in the outer-join condition. In a WHERE
  clause it would remove parlour 6.
* **Passwords:** bcrypt through passlib. Validation errors omit the rejected input.
  Logs contain only method, path, status and time.
* **Uploads:** only the final component of the supplied file name is used. A file
  uploaded again under the same name is overwritten.
* **Known limits:** no upload size limit, login rate limit or database migrations.
  The token is kept in localStorage, as the brief requires, so script injection would
  expose it; the console inserts API and user text with `textContent` only.

## SQL results

Queries are in `sql/analytics.sql`; money is INR. They were run on Windows with Python
3.14.7 against `desk.db` straight after `python -m app.seed seed_data`. To run them again:

```bash
python -c "
import sqlite3
db = sqlite3.connect('desk.db')
for q in open('sql/analytics.sql').read().split(';'):
    if 'SELECT' in q:
        print(q.strip().splitlines()[0])
        cur = db.execute(q)
        print([d[0] for d in cur.description]); print(*cur.fetchall(), sep='\n')
"
```

**Q1**

| id | name | collected_orders | revenue_inr |
|---|---|---|---|
| 3 | Kothrud Parlour | 52 | 31405 |
| 2 | Vidyanagar Parlour | 44 | 30370 |
| 1 | Navrangpura Parlour | 54 | 27349 |
| 5 | Karol Bagh Parlour | 26 | 19095 |
| 4 | Indiranagar Parlour | 31 | 9454 |

**Q2**

| id | name | revenue_inr |
|---|---|---|
| 3 | Kothrud Parlour | 31405 |
| 2 | Vidyanagar Parlour | 30370 |
| 1 | Navrangpura Parlour | 27349 |

**Q3a**

| id | name | count_order_id | count_star |
|---|---|---|---|
| 6 | Salt Lake Parlour | 0 | 1 |

**Q3b**

| id | parlour_id | name |
|---|---|---|
| 25 | 5 | Butter 100 g |
| 26 | 6 | Chaas 200 ml |
| 27 | 6 | Fresh Paneer 200 g |
| 28 | 6 | Shrikhand 250 g |
| 29 | 6 | Kool Cafe 200 ml |
| 30 | 6 | Ghee 500 ml |

**Q4**

| id | full_name | orders | total_spent_inr | avg_order_inr |
|---|---|---|---|---|
| 44 | Dev Das | 13 | 9101 | 700.1 |
| 34 | Arjun Kulkarni | 10 | 6798 | 679.8 |
| 36 | Yash Singh | 9 | 6535 | 726.1 |
| 25 | Manav Reddy | 9 | 6310 | 701.1 |
| 19 | Rohan Singh | 7 | 6230 | 890.0 |

**Q5**

| id | name | units |
|---|---|---|
| 2 | Kool Cafe 200 ml | 74 |
| 5 | Butter 100 g | 63 |
| 4 | Ghee 500 ml | 59 |

## Triage evaluation

`mock_desk_ai.py` is unchanged.

### Baseline (rule off): `python eval_triage.py`

```
mode: baseline (rule off)
category accuracy: 57/60 (0.95)
priority accuracy: 52/60 (0.8667)
both right: 49/60
wrong category ids: [14, 29, 44]
```

### Wrong categories

The staff keywords are `rude, rudely, staff, dismissive, ignored`. Matching is by
substring, and the first matching category wins.

| id | Text | Why the rules missed it |
|---|---|---|
| 14 | Nobody at the counter helped me find my order. It was a poor experience. | No staff keyword, and no keyword of any other category, so the result is `other`. "poor" only affects sentiment. |
| 29 | Nobody at the counter helped me find my order. Please speak to the team. | Same opening sentence. "team" is not a keyword, so the result is `other`. |
| 44 | Nobody at the counter helped me find my order. It was a poor experience. | Same text as id 14: "counter" and "helped" are not keywords. |

### Wrong priorities

P1 words: `hair, insect, flies, health, sick, expired`. P2 words:
`charged, bill, billed, refund, sour, stale, smell, replacement`. Everything else is P3.

| id | True → predicted | Cause | Explanation |
|---|---|---|---|
| 1 | P3 → P2 | Over-triggering keyword | "replacement" in "I expect a replacement." raises the priority. |
| 6 | P2 → P3 | Missing keyword | "soft and greasy" describes spoiled butter, but neither word is a P2 word. |
| 11 | P3 → P2 | Over-triggering keyword | Same as id 1: "replacement". |
| 12 | P2 → P3 | P2/P3 boundary | "stayed on preparing for a very long time. Please fix the slot timing." is close in severity to delay complaints labelled P3. |
| 15 | P1 → P3 | Missing keyword | "unclean" and "sticky" fridge shelf: neither is a P1 word ("unclean" only selects the hygiene category). |
| 17 | P2 → P3 | P2/P3 boundary | Same text as id 12. |
| 47 | P2 → P3 | P2/P3 boundary | Same complaint with the ending "This has happened before." Repetition hints at P2, but one phrase does not separate the two levels reliably. |
| 57 | P2 → P3 | P2/P3 boundary | Same text as id 47. |

### Extra rule (off by default)

If the model reply is `other` and one sentence contains "nobody" or "no one" followed
by "help" or "helped", set the category to `staff`. It is implemented as
`apply_extra_rule` in `app/triage.py` and runs only when `TRIAGE_EXTRA_RULE=1`, read
at call time. It is not applied to fallback records. It changes the category only.

### With rule: `python eval_triage.py --with-rule`

```
mode: with rule
category accuracy: 60/60 (1.0)
priority accuracy: 52/60 (0.8667)
both right: 52/60
wrong category ids: []
```

| Measure | Before | After |
|---|---|---|
| Category accuracy | 57/60 (0.95) | 60/60 (1.0) |
| Priority accuracy | 52/60 (0.8667) | 52/60 (0.8667) |
| Both right | 49/60 | 52/60 |

Changed results: ids **14, 29, 44** (`other` → `staff`). The seeded category counts
with the rule on would be 12 each for quality, delay, billing, staff and hygiene.

**Over-fitting risk:** the rule was written from one repeated sentence in this synthetic
data and then measured on the same data, so 60/60 says nothing about unseen text; for
example, "Nobody could help because the card machine was down" would be filed as staff.

## Verification log

Run on Windows on 27 and 28 November 2026.

* Python version (`python --version`): `Python 3.14.7`
* `pytest tests/test_auth.py` summary line: `15 passed, 1 warning in 3.28s`
* `pytest` (whole `tests/` folder) summary line: `41 passed, 1 warning in 17.49s`

The warning shown was `StarletteDeprecationWarning` (httpx with the Starlette test client).

* Seed loader: parlours 6, users 47, products 30, orders 300, order_items 779, complaints 60.
* Start-up without `.env`: `python -c "import app.main"` failed with `RuntimeError: JWT_SECRET is not set`.
* `/docs` listed the 13 routes in the endpoint table.

### Console checklist

Chrome, using a seeded database. Checks 1 to 8 used `http://127.0.0.1:8000/console/`;
check 9 used port 5500. Rows are numbered by topic, not by the order they were run.

| # | Action | Observed |
|---|---|---|
| 1 | Submit the login form empty (Incognito window, Network tab open) | "Enter both email and password." in red; the Network list stayed empty |
| 2 | Log in with a wrong password | Login card stayed; red "Invalid email or password"; `/auth/login` returned 401 |
| 3 | Log in as customer1@mail.test | 9 order rows, no Mark buttons, complaint card shown |
| 4 | Log in as manager4@desk.test | 20 rows, 5 "Mark accepted" buttons (orders 278, 270, 239, 218, 201), no complaint card |
| 5 | Log in as manager6@desk.test | "No orders yet."; no rows, no complaint card |
| 6 | As customer1, parlour 1, file `<img src=x onerror=alert(1)> The paneer was sour and smelled odd` | `Filed as quality / P2 - <img src=x onerror=alert(1)> The paneer was sour and smelled odd` shown as plain text; complaint field cleared; `document.querySelectorAll("img").length` returned 0 |
| 7 | As manager4, click "Mark accepted" on order 278 | Order 278 showed accepted and its button changed to "Mark preparing" |
| 8 | Click Log out | Login card returned and the orders section was gone; `localStorage.length` returned 0 |
| 9 | Serve `static/` with `python -m http.server 5500 --bind 127.0.0.1 -d static`, open `http://127.0.0.1:5500`, log in as customer1 | Login worked; 9 order rows and the complaint card appeared |
