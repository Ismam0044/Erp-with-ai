# A2i ERP

A Django-based ERP for a multi-warehouse supershop: inventory, sales/POS, purchase, party (customer/supplier) ledgers, and cash book/vouchers.

## Stack
- **Backend:** Django + HTMX (server-rendered, no separate JS frontend)
- **UI:** Tailwind CSS v4 (standalone CLI, no Node.js), Lucide icons, Inter + Plus Jakarta Sans, light/dark themes
- **Database:** PostgreSQL — local Postgres via Docker Compose for development, [Neon](https://neon.tech) (managed Postgres, free tier) in production
- **Hosting:** Render (free tier), auto-deployed from this GitHub repo via the Dockerfile
- **Security:** custom role-based access (`core.permissions`), `django-axes` (login brute-force protection), `django-simple-history` (audit trail on financial/inventory models)

## Apps
| App | Responsibility |
|---|---|
| `core` | Warehouses, custom User model with roles (Owner/Manager/Cashier/Stock Keeper) |
| `inventory` | Items, units, per-warehouse stock, stock transfers |
| `parties` | Customers/suppliers and their running ledger balance (khata/baki) |
| `sales` | Sales invoices (POS) |
| `purchase` | Purchase invoices |
| `accounts` | Cash book, payment/receipt vouchers |
| `reports` | Cross-cutting reports (no models) |

## Local development (Docker)

1. Copy the env template and adjust if needed:
   ```
   cp .env.example .env
   ```
   The default values already match `docker-compose.yml`'s local Postgres service.

2. Build and start everything:
   ```
   docker compose up --build
   ```
   The app is served at `http://localhost:8001`. The `css` service rebuilds
   `static/css/app.css` within about a second of any template or style change.

3. In another terminal, create an admin user:
   ```
   docker compose exec web python manage.py createsuperuser
   ```

4. Visit `http://localhost:8001/` and log in.

## Styling (Tailwind)

- Edit **`assets/tailwind.css`**. It holds the design tokens (colours for both
  themes, fonts, shadows) and the shared component classes (`btn-primary`,
  `card`, `input`, `badge-*`, `data-table`, `stat`, …). Templates use those
  classes plus normal Tailwind utilities.
- `static/css/app.css` is **generated**: it is gitignored, built by the `css`
  compose service in development and by the `Dockerfile` for production.
- Surface and text colours (`bg-surface`, `text-ink`, `text-ink-3`, `border-line`, …)
  are CSS variables that switch with the theme, so most markup needs no `dark:` variants.
- Icons: `{% icon "name" "extra classes" %}`, rendered server-side from the
  Lucide SVGs in `core/icons.py`. To add one, copy its inner SVG from
  https://lucide.dev/icons into that dict.

## Production deployment (Render + Neon)

1. Create a Neon project, copy its connection string.
2. Create a Render **Web Service** from this GitHub repo, "Docker" runtime (uses the `Dockerfile` as-is).
3. Set these environment variables in Render's dashboard (never commit them):
   - `SECRET_KEY` — a long random string
   - `DEBUG` = `False`
   - `ALLOWED_HOSTS` — your Render domain, e.g. `erp-system.onrender.com`
   - `DATABASE_URL` — the Neon connection string (`postgresql://...?sslmode=require`)
   - `CSRF_TRUSTED_ORIGINS` — `https://erp-system.onrender.com`
   - `GEMINI_API_KEY` — needed for the AI features
4. Push to `main` — Render builds the Docker image and deploys automatically. The container runs migrations on startup.

## Features

- **Sales / POS** with barcode scanning (any USB scanner: scan into the search
  box), walk-in and credit (khata) sales, 80mm and A4 receipts.
- **Sales returns** (managers): partial or full, refund in cash or against the
  customer's due; stock goes back automatically.
- **Purchases, stock transfers, stock adjustments** (count corrections,
  damage, expiry, loss) and **item management** with opening stock.
- **Parties & ledger, cash book.**
- **Reports:** profit & loss (cost at time of sale, by item), daily sales,
  low stock, dues, cash book, sales invoices. Every report downloads as Excel
  and prints cleanly (browser "Save as PDF").
- **AI assistant:** business Q&A, smart reorder, receipt scanning (Gemini).
- **Roles:** Owner, Manager, Cashier, Stock keeper (see `core/permissions.py`).

Tests: `docker compose exec web python manage.py test core`.

## Going live in your store

1. **Deploy** (see "Production deployment" above). In Render, choose the
   **Singapore** region and create the Neon database in Singapore too: pages
   load faster from Bangladesh.
2. **Create the owner login**: Render → your service → **Shell**, then run
   `python manage.py createsuperuser`.
3. **Log in** and follow the **Getting started** card on the dashboard:
   - **Store Settings**: shop name, address, phone, BIN, receipt message.
   - **Branches**: Store Settings → *Manage branches* (one per shop/godown).
   - **Items**: Items → **Import** → download the template, fill in your
     products (with opening stock), upload.
   - **Customers & suppliers**: Parties & Ledger (opening dues can be entered).
   - **Staff**: Store Settings → *Manage staff*. Give each person a role
     (Manager, Cashier, Stock keeper) and the branches they work in.
4. **Hardware**: any USB barcode scanner (it types like a keyboard) and any
   80mm thermal receipt printer installed in Windows. Print with **Print
   receipt** and set the printer's paper to 80mm, margins none.
5. **Daily routine**: sell from **Sales / POS** (F2 search/scan, F9 complete),
   take returns from the invoice, record expenses in the **Cash Book**, check
   **Reports → Profit & loss** and **Daily sales** at closing.

## Hosting notes

- Render's free plan sleeps after 15 minutes idle (the next visit takes
  30-60 s). The Starter plan keeps it awake.
- Uploaded receipt photos are stored on the container's disk, which Render
  wipes on every deploy. Attach a Render Disk mounted at `/app/media`, or move
  media to cloud storage, to keep them.
- Keep the Neon database in the same region as the Render service.
- Backups: Neon keeps point-in-time history (restore from the Neon console).
  For your own copy, download the Excel exports (items, sales, dues) regularly.
