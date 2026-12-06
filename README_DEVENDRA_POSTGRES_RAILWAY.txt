DEVENDRA BOT — RAILWAY + POSTGRESQL + ADMINSHOPS + FAMGATEWAY

Files
- Main_DEVENDRA_India_Postgres.py : updated bot source
- requirements.txt               : Python dependencies, including psycopg2-binary
- Procfile                       : Railway web process (bot polling + FamGateway webhook listener)

Railway setup
1. Add a PostgreSQL service to the Railway project.
2. In the bot service Variables, set DATABASE_URL from the Railway PostgreSQL service reference.
3. Set BOT_TOKEN to the Telegram bot token.
4. Set ADMIN_ID to the numeric Telegram admin user ID.
5. Set ADMINSHOPS_API_TOKEN to the AdminShops API bearer token.
6. Set FAMGATEWAY_API_KEY to the FamGateway.in API key. DEVENDRA_API_TOKEN remains supported as a backwards-compatible fallback.
7. Generate a Railway public domain for this web service and set PUBLIC_BASE_URL to the full HTTPS origin, for example https://your-service.up.railway.app (no trailing slash).
8. Deploy. The app listens on Railway's PORT and serves POST /famgateway/webhook while Telegram continues using polling.

Payment and fulfillment safety updates
- Wallet purchase first reserves/debits the wallet balance and persists a durable purchase order before calling AdminShops.
- Every AdminShops generation request uses a stable order-specific idempotency key, not a fresh random key on retry. This is used for both wallet purchases and paid UPI product orders.
- A partial unique PostgreSQL index prevents two active wallet purchase attempts for the same user/product.
- Definite AdminShops failures restore the reserved wallet amount exactly once. Ambiguous/time-out results remain pending for reconciliation rather than issuing another key with a new request ID.
- Successful key delivery and the local order record are committed together. The payment_order_id unique index prevents duplicate order rows.
- UPI product payments are verified server-to-server; the verified order ID and exact amount must match before fulfillment.
- UPI fulfillment uses a stable idempotency key, a database claim, and a unique payment_order_id record to prevent repeated webhook/polling/callback actions from generating/delivering another key.
- Paid UPI orders interrupted by a Railway restart are retried using the same AdminShops idempotency key.
- FamGateway webhook uses HMAC-SHA256 signature verification and then independently verifies the order with FamGateway. Background status polling remains as a backup.
- Product QR expiry remains 5 minutes. Existing pending orders are reused and users can check status without creating another payment request.
- Paid-but-unfulfillable UPI product orders are refunded to the user's bot wallet exactly once. This is an internal wallet credit, not a reversal to the original UPI account.
- Provider/API details are not displayed to users.

Existing project features
- PostgreSQL remains the database; no SQLite connection is used.
- AdminShops remains the fulfillment provider; each product needs a valid numeric AdminShops PID.
- User/reseller management, admin-set reseller prices, product/category controls, PID settings, transaction history, and paginated views remain in the Devendra codebase.
- No reseller API key or reseller master key is required.

Database behavior
- Tables and new idempotency columns/indexes are created/migrated on startup using non-destructive PostgreSQL migrations.
- Existing SQLite Cuibcc.db data is NOT automatically imported. Migrate it separately if it contains valuable balances, users, or orders.
- Do not delete the existing Railway PostgreSQL database when redeploying.

Checks performed in this environment
- Python syntax compilation.
- Static review of payment and fulfillment state transitions.
- ZIP integrity after packaging.

Not tested here
- Live Railway PostgreSQL connection/migrations.
- Actual FamGateway webhook delivery/signature in production.
- Real AdminShops idempotency behavior. The bot sends a stable idempotency_key field, but the provider must honor that field for exactly-once remote generation across network failures.
- Live UPI payment, wallet debit/refund, or product fulfillment.


ADMIN PANEL / PRODUCT IMPORT UPDATE
- Admin home is reduced to User Management, Transactions, Pending Orders, Add Product, Broadcast, and Reseller Management.
- Add Product opens category selection and then bulk CSV import. There is no separate Product Management button on the admin home.
- Accepted CSV headers: PID,product_name,duration,customer_price,reseller_price OR PID,product_name,duration,customer_price.
- When reseller_price is omitted or blank, it is stored as 0 and shown as Not Set. Resellers cannot buy that plan until an admin sets a reseller price.
- Product fulfillment remains AdminShops API only; local key stock is not used.
