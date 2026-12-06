DEVENDRA BOT — RAILWAY + POSTGRESQL + ADMINSHOPS API ONLY

Files
- Main_DEVENDRA_India_Postgres.py : updated bot source
- requirements.txt               : Python dependencies, including psycopg2-binary
- Procfile                       : Railway worker start command

Railway setup
1. Add a PostgreSQL service to the Railway project.
2. In the bot service Variables, set DATABASE_URL from the Railway PostgreSQL service reference.
3. Set BOT_TOKEN to the Telegram bot token.
4. Set ADMIN_ID to the numeric Telegram admin user ID.
5. Set ADMINSHOPS_API_TOKEN to the AdminShops API bearer token.
6. Set DEVENDRA_API_TOKEN to the FamGateway API token already used by the bot's payment gateway.
7. Deploy the bot service. The Procfile starts: python Main_DEVENDRA_India_Postgres.py

Included updates
- Product checkout now offers Wallet and UPI payment choices.
- UPI creates one product payment order and displays the QR image when the gateway returns a QR URL.
- Product UPI payment requests expire locally after 5 minutes.
- An active pending order is reused; the user is shown the existing order rather than generating duplicate payment requests.
- Users can view pending orders and check payment status without creating a new payment request.
- Payment is verified server-to-server and the paid amount is checked before fulfillment.
- If a paid UPI product cannot be fulfilled, the amount is atomically credited back to the user's bot wallet as an internal wallet refund. This is not a reversal to the original UPI account; direct UPI reversal requires a supported gateway refund endpoint and separate configuration.
- User transaction history and admin all-transactions view use PostgreSQL LIMIT/OFFSET pagination (10 rows per page).
- Admin has transaction and pending-order views, category creation/management entry, existing user management, product listing, product editing, and PID/duration configuration.
- Reseller accounts use locally stored reseller prices set by the admin per product. No reseller API URL, API key, master key, or reseller-side API credentials are required. AdminShops API remains required for product fulfillment.
- User-facing product errors are generic; provider/API details remain in server logs and admin-side reconciliation messages.

Database behavior
- Tables are created automatically on first start, including product payment orders and categories.
- Existing table columns are migrated with PostgreSQL ALTER TABLE ... ADD COLUMN IF NOT EXISTS.
- No destructive database wipe is performed.
- A SQLite Cuibcc.db file is NOT automatically imported. If you have valuable SQLite data, migrate it separately before switching.

Fulfillment
- New purchases use AdminShops API only.
- Local key vault is not used for new purchases.
- Each product must have a valid numeric AdminShops PID.
- AdminShops API must be enabled and its token configured.

Checks performed in this environment
- Python syntax compilation.
- ZIP integrity.
- Static review of new payment/history/category handlers.

Not tested here
- Live Railway PostgreSQL connection/migrations.
- Telegram polling, real FamGateway QR creation/payment verification, or live AdminShops API calls.
- Actual refund behavior at FamGateway. Current paid-but-unfulfillable product refunds are credited to the user's bot wallet.
