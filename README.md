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
- Icons: `<i data-lucide="icon-name"></i>`. Names are listed at https://lucide.dev/icons.

## Production deployment (Render + Neon)

1. Create a Neon project, copy its connection string.
2. Create a Render **Web Service** from this GitHub repo, "Docker" runtime (uses the `Dockerfile` as-is).
3. Set these environment variables in Render's dashboard (never commit them):
   - `SECRET_KEY` — a long random string
   - `DEBUG` = `False`
   - `ALLOWED_HOSTS` — your Render domain, e.g. `erp-system.onrender.com`
   - `DATABASE_URL` — the Neon connection string (`postgresql://...?sslmode=require`)
   - `CSRF_TRUSTED_ORIGINS` — `https://erp-system.onrender.com`
4. Push to `main` — Render builds the Docker image and deploys automatically. The container runs migrations on startup.

## Status

Phase 0 (this scaffold): project structure, data model, admin data-entry, Docker, and security foundations are in place.

Next: Phase 1 — Sales/POS screen, Purchase entry screen, Party ledger view, stock auto-updates on sale/purchase.
