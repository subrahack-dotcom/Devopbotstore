DEVENDRA BOT - RAILWAY / POSTGRESQL

Start command:
  python Main_DEVENDRA_India_Postgres.py

Required environment variables:
  BOT_TOKEN
  ADMIN_ID
  DATABASE_URL

Optional AdminShops configuration:
  ADMINSHOPS_API_BASE_URL
  ADMINSHOPS_API_TOKEN

Product management flow (Panel Army-style):
  Admin -> Add Product -> Category -> Add New Product
  Enter a product name (example: DRIP WIRE).
  Open that product to Rename Product, Add Plan, or Delete Product.
  Add Plan accepts one CSV row per plan:
    PID,product_name,duration,customer_price,reseller_price
    PID,product_name,duration,customer_price
  Reseller price omitted/blank is stored as 0 and displayed as Not Set.
  Each plan can be opened to edit customer price, reseller price, PID, or delete it.

Fulfillment:
  New purchases are fulfilled through AdminShops API using the plan PID.
  Local key stock is not used for purchase fulfillment. The legacy product_keys
  table may remain in an existing database for compatibility, but this build does
  not deliver from local key stock.

Database safety:
  PostgreSQL is used. Existing user balances, orders and transaction history are
  retained. Product deletion is a soft delete: the product and its plans are hidden
  from the storefront, while historical order records remain intact.
  A product_groups table is created automatically to store parent products that
  do not yet have plans. Existing product groups are backfilled from products.

Deploy by replacing the previous bot source with this ZIP's files and restarting
Railway. Do not delete or reset the Railway PostgreSQL database.
