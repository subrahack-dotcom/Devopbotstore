import os, secrets
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone, timedelta
from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text, select, func, text, or_, delete, update, literal
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.engine import make_url
from config import PUBLIC_BASE_URL

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is required. Set it to your PostgreSQL connection string (AWS RDS is supported).")
url = make_url(DATABASE_URL)
if url.drivername in ("postgres", "postgresql"):
    url = url.set(drivername="postgresql+asyncpg")
query = dict(url.query)
query.pop("sslmode", None)
query.pop("channel_binding", None)
query.pop("ssl", None)
url = url.set(query=query)
# Keep the async PostgreSQL pool warm for Railway/AWS Singapore deployments.
# Values are environment-tunable so small RDS instances can keep a low connection cap.
def _positive_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(value, maximum))

_pool_size = _positive_int_env("DB_POOL_SIZE", 5, 1, 30)
_max_overflow = _positive_int_env("DB_MAX_OVERFLOW", 5, 0, 30)
_pool_timeout = _positive_int_env("DB_POOL_TIMEOUT", 8, 2, 60)
_pool_recycle = _positive_int_env("DB_POOL_RECYCLE", 1800, 300, 7200)
engine = create_async_engine(
    url,
    pool_pre_ping=True,
    pool_size=_pool_size,
    max_overflow=_max_overflow,
    pool_timeout=_pool_timeout,
    pool_recycle=_pool_recycle,
    pool_use_lifo=True,
    connect_args={"ssl": ("require" if os.getenv("DB_SSL", "require").lower() not in ("0", "false", "disable", "off") else False), "server_settings": {"application_name": "devendra-panel-store-bot"}},
)
Session = async_sessionmaker(engine, expire_on_commit=False)

class Base(DeclarativeBase): pass

class User(Base):
    __tablename__ = "users"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64))
    full_name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    wallet_balance: Mapped[float] = mapped_column(Numeric(12,2), default=0)
    is_reseller: Mapped[bool] = mapped_column(Boolean, default=False)
    phone: Mapped[str | None] = mapped_column(String(10))
    referred_by: Mapped[int | None] = mapped_column(BigInteger, index=True)
    referral_rewarded: Mapped[bool] = mapped_column(Boolean, default=False)


class Game(Base):
    __tablename__ = "games"
    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class ProductCategory(Base):
    __tablename__ = "product_categories"
    game: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)

class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    price_inr: Mapped[float] = mapped_column(Numeric(10,2), default=0)  # legacy compatibility
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    category: Mapped[str] = mapped_column(String(100), default="Other Products")
    game: Mapped[str] = mapped_column(String(80), default="Free Fire", nullable=False)
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False)

class ProductPlan(Base):
    __tablename__ = "product_plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    duration: Mapped[str] = mapped_column(String(80))
    price_inr: Mapped[float] = mapped_column(Numeric(10,2))
    price_usd: Mapped[float] = mapped_column(Numeric(10,2), default=0)
    reseller_price_inr: Mapped[float] = mapped_column(Numeric(10,2), default=0)
    reseller_price_usd: Mapped[float] = mapped_column(Numeric(10,2), default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    adminshops_pid: Mapped[str | None] = mapped_column(String(80), nullable=True)

class KeyStock(Base):
    __tablename__ = "key_stock"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    key_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="AVAILABLE", index=True)
    order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("product_plans.id"), index=True)

class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    amount: Mapped[float] = mapped_column(Numeric(12,2))
    kind: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(String(255), default="")
    admin_id: Mapped[int | None] = mapped_column(BigInteger)
    reference_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class AdminLog(Base):
    __tablename__ = "admin_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class Coupon(Base):
    __tablename__ = "coupons"
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    discount_percent: Mapped[int] = mapped_column(Integer)
    usage_limit: Mapped[int] = mapped_column(Integer, default=0)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class RefundRecord(Base):
    __tablename__ = "refund_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="REQUESTED")
    note: Mapped[str] = mapped_column(Text, default="")
    admin_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class BotSetting(Base):
    __tablename__ = "bot_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")

class ReferralKeyStock(Base):
    __tablename__ = "referral_key_stock"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reward_type: Mapped[str] = mapped_column(String(20), index=True)
    key_text: Mapped[str] = mapped_column(Text, unique=True)
    status: Mapped[str] = mapped_column(String(16), default="AVAILABLE", index=True)
    claimed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referrer_id: Mapped[int] = mapped_column(BigInteger, index=True)
    referred_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    reward_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    key_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class Order(Base):
    __tablename__ = "orders"
    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    amount_inr: Mapped[float] = mapped_column(Numeric(10,2))
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    key_text: Mapped[str | None] = mapped_column(Text)
    famgateway_order_id: Mapped[str | None] = mapped_column(String(80))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_token: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("product_plans.id"), index=True)
    duration: Mapped[str] = mapped_column(String(80), default="1 Day")
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    payment_method: Mapped[str] = mapped_column(String(20), default="FAM")
    adminshops_request_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    adminshops_note: Mapped[str | None] = mapped_column(Text, nullable=True)

async def init_db():
    async with engine.begin() as conn:
        # A previous version of this bot may have created an `orders` table
        # whose primary key was `id` instead of the current string `order_id`.
        # `create_all()` does not alter existing tables, and RefundRecord has a
        # foreign key to orders.order_id. Repair that prerequisite BEFORE
        # create_all() attempts to create refund_records. Preserve all rows.
        await conn.execute(text("""
            DO $$
            DECLARE
                has_orders BOOLEAN;
                has_order_id BOOLEAN;
                has_id BOOLEAN;
            BEGIN
                SELECT to_regclass('orders') IS NOT NULL INTO has_orders;
                IF has_orders THEN
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = ANY (current_schemas(false))
                          AND table_name = 'orders' AND column_name = 'order_id'
                    ) INTO has_order_id;

                    IF NOT has_order_id THEN
                        ALTER TABLE orders ADD COLUMN order_id VARCHAR(64);
                    END IF;

                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = ANY (current_schemas(false))
                          AND table_name = 'orders' AND column_name = 'id'
                    ) INTO has_id;

                    IF has_id THEN
                        EXECUTE 'UPDATE orders SET order_id = ''LEGACY-'' || id::text WHERE order_id IS NULL';
                    ELSE
                        -- ctid is unique for each current row and is used only
                        -- once to assign a stable migration identifier.
                        EXECUTE 'UPDATE orders SET order_id = ''LEGACY-'' || md5(ctid::text) WHERE order_id IS NULL';
                    END IF;

                    ALTER TABLE orders ALTER COLUMN order_id SET NOT NULL;
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_order_id_migration
                        ON orders (order_id);
                END IF;
            END $$;
        """))
        await conn.run_sync(Base.metadata.create_all)
        # Migrate only the old built-in contact; preserve any custom admin setting.
        await conn.execute(text(
            "UPDATE bot_settings SET value='@RootMasters' "
            "WHERE key='support_username' AND value='@subro98'"
        ))
        # Flatten the old game-based catalogue into one global category hierarchy.
        # Keep the legacy game column for backward-compatible schema safety, but it
        # is no longer exposed or used as a catalogue dimension.
        await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS category VARCHAR(100) NOT NULL DEFAULT 'Other Products'"))
        await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS game VARCHAR(80) NOT NULL DEFAULT 'Free Fire'"))
        await conn.execute(text("UPDATE products SET game='__all__'"))
        await conn.execute(text("ALTER TABLE product_categories ADD COLUMN IF NOT EXISTS game VARCHAR(80) NOT NULL DEFAULT '__all__'"))
        await conn.execute(text("""
            CREATE TEMP TABLE category_names_to_keep ON COMMIT DROP AS
            SELECT DISTINCT btrim(name) AS name FROM product_categories
            WHERE name IS NOT NULL AND btrim(name) <> ''
            UNION
            SELECT DISTINCT btrim(category) AS name FROM products
            WHERE category IS NOT NULL AND btrim(category) <> ''
        """))
        await conn.execute(text("DELETE FROM product_categories"))
        await conn.execute(text("""
            INSERT INTO product_categories (game,name)
            SELECT '__all__',name FROM category_names_to_keep
            ON CONFLICT DO NOTHING
        """))
        await conn.execute(text("""
            DO $$ DECLARE pk_name TEXT; pk_def TEXT; BEGIN
                SELECT conname, pg_get_constraintdef(oid) INTO pk_name, pk_def
                FROM pg_constraint
                WHERE conrelid='product_categories'::regclass AND contype='p' LIMIT 1;
                IF pk_name IS NOT NULL AND pk_def <> 'PRIMARY KEY (game, name)' THEN
                    EXECUTE format('ALTER TABLE product_categories DROP CONSTRAINT %I', pk_name);
                    pk_name := NULL;
                END IF;
                IF pk_name IS NULL THEN
                    ALTER TABLE product_categories ADD CONSTRAINT product_categories_pkey PRIMARY KEY (game, name);
                END IF;
            END $$;
        """))
        # Keep the legacy games table and its records for backward compatibility.
        # Additive migrations for databases created by the original starter. Existing data is preserved.
        migrations = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS wallet_balance NUMERIC(12,2) NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_reseller BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(10)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by BIGINT",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_rewarded BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE wallet_transactions ADD COLUMN IF NOT EXISTS reference_id VARCHAR(100)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_wallet_transactions_reference ON wallet_transactions (reference_id) WHERE reference_id IS NOT NULL",
            "CREATE TABLE IF NOT EXISTS purchase_broadcasts (order_id VARCHAR(64) PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "ALTER TABLE purchase_broadcasts ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'SENT'",
            "CREATE TABLE IF NOT EXISTS purchase_topic_notifications (order_id VARCHAR(64) PRIMARY KEY, status VARCHAR(16) NOT NULL DEFAULT 'SENDING', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS category VARCHAR(100) NOT NULL DEFAULT 'Other Products'",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS game VARCHAR(80) NOT NULL DEFAULT 'Free Fire'",
            # Older Railway databases may predate these model columns. Add them
            # before creating indexes that reference them; CREATE TABLE IF NOT EXISTS
            # does not modify an already-existing table.
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE products ADD COLUMN IF NOT EXISTS maintenance BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE product_plans ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE product_plans ADD COLUMN IF NOT EXISTS adminshops_pid VARCHAR(80)",
            "UPDATE products SET game = '__all__'",
            "CREATE INDEX IF NOT EXISTS ix_products_active_category_id ON products (active, category, id)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS adminshops_request_key VARCHAR(100)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS adminshops_note TEXT",
            # Some older databases have an orders table without product_id.
            # Add it as nullable so historical orders remain intact and can be
            # associated with a product later if the mapping is known.
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS product_id INTEGER REFERENCES products(id)",
            # Legacy Railway databases may have an orders table without status.
            # Add it with a safe default before altering its type or building indexes.
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'PENDING'",
            "ALTER TABLE orders ALTER COLUMN status TYPE VARCHAR(32)",
            "UPDATE orders SET status = 'ADMINSHOPS_PENDING', adminshops_note = COALESCE(adminshops_note, 'Recovered after bot restart; reconcile supplier request before retrying.') WHERE status = 'ADMINSHOPS_PROCESSING'",
            "ALTER TABLE key_stock ADD COLUMN IF NOT EXISTS plan_id INTEGER REFERENCES product_plans(id)",
            # One order may contain multiple keys; order_id must therefore be non-unique on key_stock.
            "ALTER TABLE key_stock DROP CONSTRAINT IF EXISTS key_stock_order_id_key",
            "CREATE INDEX IF NOT EXISTS ix_key_stock_order_id ON key_stock (order_id) WHERE order_id IS NOT NULL",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS plan_id INTEGER REFERENCES product_plans(id)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS duration VARCHAR(80) NOT NULL DEFAULT '1 Day'",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_method VARCHAR(20) NOT NULL DEFAULT 'FAM'",
            "ALTER TABLE orders ALTER COLUMN payment_method SET DEFAULT 'FAM'",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS famgateway_order_id VARCHAR(80)",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ",
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS request_token VARCHAR(80)",
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_request_token ON orders (request_token) WHERE request_token IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_famgateway_order_id ON orders (famgateway_order_id) WHERE famgateway_order_id IS NOT NULL",
            "ALTER TABLE orders ALTER COLUMN product_id DROP NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_key_stock_plan_status_id ON key_stock (plan_id, status, id)",
            "CREATE INDEX IF NOT EXISTS ix_orders_user_created ON orders (user_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_orders_status_created ON orders (status, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_products_active_category_id ON products (active, category, id)",
            "CREATE INDEX IF NOT EXISTS ix_product_plans_product_active_id ON product_plans (product_id, active, id)",
            "CREATE INDEX IF NOT EXISTS ix_wallet_transactions_user_created ON wallet_transactions (user_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_admin_logs_created ON admin_logs (created_at DESC)",
            "CREATE INDEX IF NOT EXISTS ix_referral_rewards_referrer_status ON referral_rewards (referrer_id, status)",
            # Quarantine accidental command tokens and historical duplicate rows. The
            # partial unique index intentionally excludes quarantined rows, otherwise
            # duplicate legacy rows would still prevent index creation.
            "UPDATE key_stock SET status='DUPLICATE' WHERE lower(btrim(key_text)) IN ('/cancel','cancel') OR btrim(key_text) = ''",
            "WITH ranked AS (SELECT id, ROW_NUMBER() OVER (PARTITION BY lower(btrim(key_text)) ORDER BY id) AS rn FROM key_stock WHERE status <> 'DUPLICATE') UPDATE key_stock SET status='DUPLICATE' WHERE id IN (SELECT id FROM ranked WHERE rn > 1)",
            "DROP INDEX IF EXISTS ux_key_stock_global_key",
            "CREATE UNIQUE INDEX ux_key_stock_global_key ON key_stock (lower(btrim(key_text))) WHERE status <> 'DUPLICATE'",
        ]
        for statement in migrations:
            await conn.execute(text(statement))

async def get_or_create_user(user_id, username, full_name):
    async with Session() as s:
        user = await s.get(User, user_id)
        created = user is None
        if not user:
            s.add(User(user_id=user_id, username=username, full_name=full_name))
        else:
            user.username, user.full_name = username, full_name
        await s.commit()
        return created

async def get_user(user_id):
    async with Session() as s:
        u = await s.get(User, user_id)
        return {"user_id":u.user_id,"username":u.username,"full_name":u.full_name,"created_at":u.created_at,"wallet_balance":float(u.wallet_balance or 0),"is_reseller":u.is_reseller,"is_banned":u.is_banned,"phone":u.phone} if u else None

async def is_user_banned(user_id):
    async with Session() as s:
        value = await s.scalar(select(User.is_banned).where(User.user_id == user_id))
        return bool(value) if value is not None else False

async def close_db():
    await engine.dispose()

async def set_user_phone(user_id, phone):
    async with Session() as s:
        u=await s.get(User,user_id)
        if u:
            u.phone=phone
            await s.commit()

async def list_games(active_only=True):
    async with Session() as s:
        stmt=select(Game.name).order_by(Game.name)
        if active_only: stmt=stmt.where(Game.active == True)
        return list((await s.scalars(stmt)).all())

async def create_game(name):
    name=(name or "").strip()
    if not name or len(name)>80: return False
    async with Session() as s:
        existing=await s.get(Game,name)
        if existing:
            if existing.active: return False
            existing.active=True; await s.commit(); return True
        s.add(Game(name=name,active=True)); await s.commit(); return True

async def rename_game(old,new):
    new=(new or "").strip()
    if not new or len(new)>80: return False
    async with Session() as s:
        async with s.begin():
            g=await s.get(Game,old)
            if not g or (new != old and await s.get(Game,new)): return False
            if new != old:
                # Update product ownership in-place; product IDs, plans, stock and order history remain intact.
                await s.execute(update(Product).where(Product.game==old).values(game=new))
                await s.execute(update(ProductCategory).where(ProductCategory.game==old).values(game=new))
                g.name=new
        return True

async def archive_game(name):
    async with Session() as s:
        g=await s.get(Game,name)
        if not g: return False
        g.active=False; await s.commit(); return True

async def list_categories(game=None):
    """Return one global category list; legacy game argument is ignored."""
    async with Session() as s:
        rows=(await s.execute(
            select(ProductCategory.name).order_by(ProductCategory.name)
        )).all()
        counts=dict((name,int(count)) for name,count in (await s.execute(
            select(Product.category,func.count(Product.id))
            .where(Product.active==True).group_by(Product.category)
        )).all())
        names=set(name for (name,) in rows) | set(counts)
        return [{"name":name,"count":counts.get(name,0),"game":"__all__"} for name in sorted(names)]


async def create_category_admin(name, game=None):
    name=(name or "").strip()
    if not name or len(name)>100:return False
    async with Session() as s:
        async with s.begin():
            exists=await s.scalar(select(func.count(ProductCategory.name)).where(
                func.lower(func.trim(ProductCategory.name))==name.casefold()
            ))
            product_exists=await s.scalar(select(func.count(Product.id)).where(
                func.lower(func.trim(Product.category))==name.casefold()
            ))
            if exists or product_exists:return False
            s.add(ProductCategory(game="__all__",name=name))
        return True


async def list_products(category=None, include_empty=False, game=None):
    """Load the catalogue in a bounded number of queries (avoid per-plan N+1 counts)."""
    async with Session() as s:
        product_stmt = select(Product).where(Product.active == True).order_by(Product.id)
        if category:
            # Match category names robustly if older rows contain accidental
            # whitespace/case differences from previous admin versions.
            product_stmt = product_stmt.where(func.lower(func.trim(Product.category)) == str(category).strip().lower())
        products = (await s.scalars(product_stmt)).all()
        if not products:
            return []
        product_ids = [p.id for p in products]
        plans = (await s.scalars(
            select(ProductPlan).where(
                ProductPlan.product_id.in_(product_ids), ProductPlan.active == True
            ).order_by(ProductPlan.id)
        )).all()
        plan_ids = [pl.id for pl in plans]
        stock_counts = {}
        # Customer catalogue never displays stock, so skip the stock-count query there.
        # Admin inventory views request include_empty=True and still receive exact counts.
        if plan_ids and include_empty:
            rows = (await s.execute(
                select(KeyStock.plan_id, func.count(KeyStock.id))
                .where(KeyStock.plan_id.in_(plan_ids), KeyStock.status == "AVAILABLE")
                .group_by(KeyStock.plan_id)
            )).all()
            stock_counts = {int(pid): int(count) for pid, count in rows}
        plans_by_product = {}
        for pl in plans:
            plans_by_product.setdefault(pl.product_id, []).append({
                "id": pl.id, "duration": pl.duration,
                "price_inr": float(pl.price_inr), "price_usd": float(pl.price_usd),
                "reseller_price_inr": float(pl.reseller_price_inr),
                "reseller_price_usd": float(pl.reseller_price_usd),
                "stock": stock_counts.get(pl.id, 0),
            })
        output = []
        for p in products:
            product_plans = plans_by_product.get(p.id, [])
            stock_count = sum(pl["stock"] for pl in product_plans)
            if include_empty or stock_count > 0 or product_plans:
                output.append({
                    "id": p.id, "name": p.name, "description": p.description,
                    "category": p.category, "game": p.game, "maintenance": bool(p.maintenance), "stock": stock_count, "plans": product_plans,
                })
        return output

async def get_product(product_id, include_stock=False):
    """Fetch a product and plans. Stock counts are opt-in for admin inventory screens."""
    async with Session() as s:
        if include_stock:
            stock_count = select(func.count(KeyStock.id)).where(
                KeyStock.plan_id == ProductPlan.id, KeyStock.status == "AVAILABLE"
            ).correlate(ProductPlan).scalar_subquery()
            stmt = select(Product, ProductPlan, stock_count.label("stock"))
        else:
            stmt = select(Product, ProductPlan, literal(None))
        rows = (await s.execute(
            stmt.outerjoin(ProductPlan, (ProductPlan.product_id == Product.id) & (ProductPlan.active == True))
            .where(Product.id == product_id, Product.active == True)
            .order_by(ProductPlan.id)
        )).all()
        if not rows:
            return None
        product = rows[0][0]
        plans = [{
            "id": pl.id, "duration": pl.duration,
            "price_inr": float(pl.price_inr), "price_usd": float(pl.price_usd),
            "reseller_price_inr": float(pl.reseller_price_inr),
            "reseller_price_usd": float(pl.reseller_price_usd),
            **({"stock": int(stock or 0)} if include_stock else {}),
        } for _, pl, stock in rows if pl is not None]
        return {
            "id": product.id, "name": product.name, "description": product.description,
            "category": product.category, "game": product.game, "maintenance": bool(product.maintenance), "plans": plans,
        }


async def get_plan(plan_id, include_stock=False):
    """Fetch an active plan; include_stock is accepted for admin detail callers.

    Stock is included in the result for backward compatibility with checkout and
    admin screens, regardless of the flag.
    """
    async with Session() as s:
        stock_count = select(func.count(KeyStock.id)).where(
            KeyStock.plan_id == ProductPlan.id, KeyStock.status == "AVAILABLE"
        ).correlate(ProductPlan).scalar_subquery()
        row = (await s.execute(
            select(ProductPlan, Product, stock_count.label("stock"))
            .join(Product, Product.id == ProductPlan.product_id)
            .where(ProductPlan.id == plan_id, ProductPlan.active == True, Product.active == True)
        )).first()
        if not row:
            return None
        pl, p, stock = row
        return {
            "id": pl.id, "product_id": pl.product_id, "product_name": p.name,
            "category": p.category, "description": p.description, "maintenance": bool(p.maintenance),
            "duration": pl.duration, "price_inr": float(pl.price_inr),
            "price_usd": float(pl.price_usd),
            "reseller_price_inr": float(pl.reseller_price_inr),
            "reseller_price_usd": float(pl.reseller_price_usd), "stock": int(stock or 0),
            "adminshops_pid": pl.adminshops_pid,
        }

async def create_order(user_id, plan_id, amount, quantity=1, payment_method="FAM"):
    pl=await get_plan(plan_id)
    user=await get_user(user_id)
    if not pl or not user or quantity < 1 or quantity > 100: raise ValueError("Invalid plan, customer or quantity (maximum 100)")
    if pl.get("maintenance"): raise ValueError(f"{pl['product_name']} is under maintenance")
    expected_unit=pl['reseller_price_inr'] if user.get('is_reseller') else pl['price_inr']
    if float(expected_unit or 0) <= 0:
        raise ValueError("Price is not set for your account type")
    expected=round(float(expected_unit)*int(quantity),2)
    amount = round(float(amount), 2)
    if amount <= 0 or amount > 500000 or abs(amount-expected)>0.009:
        raise ValueError("Order price validation failed. Please reopen the plan and try again.")
    order_id="PA-"+secrets.token_hex(8).upper()
    async with Session() as s:
        s.add(Order(order_id=order_id,user_id=user_id,product_id=pl["product_id"],plan_id=plan_id,duration=pl["duration"],quantity=quantity,amount_inr=amount,status="PENDING",payment_method=payment_method))
        await s.commit()
    return {"order_id":order_id}

async def get_order(order_id):
    async with Session() as s:
        o=await s.get(Order,order_id)
        return {"order_id":o.order_id,"user_id":o.user_id,"product_id":o.product_id,"plan_id":o.plan_id,"duration":o.duration,"quantity":o.quantity,"amount_inr":float(o.amount_inr),"status":o.status,"payment_method":o.payment_method,"key_text":o.key_text,"paid_at":o.paid_at,"famgateway_order_id":o.famgateway_order_id,"created_at":o.created_at,"expires_at":o.expires_at,"adminshops_request_key":o.adminshops_request_key,"adminshops_note":o.adminshops_note} if o else None

async def set_famgateway_order_id(order_id, famgateway_order_id):
    async with Session() as s:
        async with s.begin():
            o=await s.scalar(select(Order).where(Order.order_id==order_id).with_for_update())
            if not o: raise ValueError("Devendra Panel Store order not found")
            o.famgateway_order_id=str(famgateway_order_id)
            o.expires_at=datetime.now(timezone.utc)+timedelta(minutes=5)

async def get_order_by_famgateway_id(famgateway_order_id):
    async with Session() as s:
        o=await s.scalar(select(Order).where(Order.famgateway_order_id==str(famgateway_order_id)))
        if not o:return None
        return {"order_id":o.order_id,"user_id":o.user_id,"product_id":o.product_id,"plan_id":o.plan_id,
                "duration":o.duration,"quantity":o.quantity,"amount_inr":float(o.amount_inr),"status":o.status,
                "payment_method":o.payment_method,"famgateway_order_id":o.famgateway_order_id,"created_at":o.created_at,"expires_at":o.expires_at}

async def expire_order(order_id):
    async with Session() as s:
        async with s.begin():
            o=await s.scalar(select(Order).where(Order.order_id==order_id).with_for_update())
            if o and o.status=="PENDING":o.status="EXPIRED"


async def pay_wallet(user_id, plan_id, quantity=1, idempotency_token=None):
    if quantity < 1 or quantity > 100:
        raise ValueError("Invalid quantity (maximum 100)")
    order_id="PA-"+secrets.token_hex(8).upper()
    async with Session() as s:
        async with s.begin():
            u=await s.scalar(select(User).where(User.user_id==user_id).with_for_update())
            if not u:
                raise ValueError("Customer not found")
            if idempotency_token:
                previous = await s.scalar(select(Order).where(Order.request_token == str(idempotency_token)))
                if previous:
                    return {"duplicate": True, "order_id": previous.order_id, "status": previous.status}
            row=(await s.execute(
                select(ProductPlan, Product)
                .join(Product, Product.id == ProductPlan.product_id)
                .where(ProductPlan.id==plan_id, ProductPlan.active==True, Product.active==True)
                .with_for_update(of=ProductPlan)
            )).first()
            if not row:
                raise ValueError("Invalid plan")
            pl, product = row
            if product.maintenance:
                raise ValueError(f"{product.name} is under maintenance")
            unit_price=float(pl.reseller_price_inr if u.is_reseller else pl.price_inr)
            amount=round(unit_price*quantity,2)
            if amount <= 0:
                raise ValueError("Price is not set for your account type")
            if float(u.wallet_balance or 0)<amount:
                raise ValueError("Insufficient wallet balance")
            o=Order(order_id=order_id,user_id=user_id,product_id=pl.product_id,plan_id=plan_id,
                    duration=pl.duration,quantity=quantity,amount_inr=amount,status="PENDING",payment_method="WALLET",
                    request_token=str(idempotency_token)[:80] if idempotency_token else None)
            s.add(o)
            u.wallet_balance=float(u.wallet_balance or 0)-amount
            s.add(WalletTransaction(user_id=user_id,amount=amount,kind="DEBIT",note=f"Purchase {order_id}",admin_id=None,reference_id=f"ORDER_DEBIT:{order_id}"))
            await s.flush()
            result=await _fulfill_locked(s,o)
            if not result or not result.get("key_text"):
                o.status="PAID_NO_STOCK"
                o.paid_at=datetime.now(timezone.utc)
                no_stock=True
            else:
                no_stock=False
    return {"order_id":order_id,"amount_inr":amount,"key_text":result.get("key_text") if result else None,
            "product_name":product.name,"duration":pl.duration,"quantity":quantity,"no_stock":no_stock}


async def _fulfill_locked(s,o):
    keys=(await s.scalars(select(KeyStock).where(KeyStock.plan_id==o.plan_id,KeyStock.status=="AVAILABLE").order_by(KeyStock.id).with_for_update(skip_locked=True).limit(o.quantity))).all()
    if len(keys)<o.quantity:return None
    for k in keys:k.status="SOLD";k.order_id=o.order_id
    o.status="PAID";o.key_text="\n".join(k.key_text for k in keys);o.paid_at=datetime.now(timezone.utc)
    return {"key_text":o.key_text,"user_id":o.user_id}

async def fulfill_paid_order(order_id):
    async with Session() as s:
        async with s.begin():
            order=await s.scalar(select(Order).where(Order.order_id==order_id).with_for_update())
            if not order:return None
            # Idempotency: never return a previously delivered key on a repeated
            # FamGateway webhook / status check. Concurrent duplicate callbacks can
            # both read PENDING before this row lock; the second must not resend.
            if order.status=="PAID":return {"key_text":None,"user_id":order.user_id,"already_paid":True}
            if order.status not in ("PENDING","EXPIRED"):return None
            result=await _fulfill_locked(s,order)
            if not result:
                order.status="PAID_NO_STOCK";order.paid_at=datetime.now(timezone.utc)
                return {"key_text":None,"user_id":order.user_id}
            return result


async def credit_wallet_for_no_stock(order_id):
    """Credit a successful external payment to the buyer's wallet exactly once."""
    async with Session() as s:
        async with s.begin():
            order=await s.scalar(select(Order).where(Order.order_id==order_id).with_for_update())
            if not order:
                return None
            if order.status=="REFUNDED":
                return {"credited":False,"user_id":order.user_id,"amount":float(order.amount_inr)}
            if order.status!="PAID_NO_STOCK":
                return {"credited":False,"user_id":order.user_id,"amount":float(order.amount_inr)}
            user=await s.scalar(select(User).where(User.user_id==order.user_id).with_for_update())
            if not user:
                raise ValueError(f"Cannot refund order {order_id}: user does not exist")
            amount=round(float(order.amount_inr),2)
            existing_tx=await s.scalar(select(WalletTransaction.id).where(WalletTransaction.reference_id==f"ORDER_REFUND:{order_id}"))
            if existing_tx:
                order.status="REFUNDED"
                return {"credited":False,"user_id":order.user_id,"amount":amount}
            user.wallet_balance=round(float(user.wallet_balance or 0)+amount,2)
            s.add(WalletTransaction(user_id=order.user_id,amount=amount,kind="CREDIT",
                                    note=f"Automatic no-stock refund {order_id}",admin_id=None,reference_id=f"ORDER_REFUND:{order_id}"))
            order.status="REFUNDED"
            return {"credited":True,"user_id":order.user_id,"amount":amount}

async def _canonical_pid_duration(value):
    """Normalize common duration spelling variants without changing stored plan labels."""
    value = " ".join(str(value or "").strip().casefold().split())
    value = value.replace("-", " ").replace("_", " ")
    match = __import__("re").fullmatch(r"(\d+)\s*([a-z]+)", value)
    if not match:
        return value
    amount, unit = match.groups()
    aliases = {
        "d": "day", "day": "day", "days": "day",
        "h": "hour", "hr": "hour", "hrs": "hour", "hour": "hour", "hours": "hour",
        "w": "week", "wk": "week", "wks": "week", "week": "week", "weeks": "week",
        "m": "month", "mo": "month", "mos": "month", "month": "month", "months": "month",
        "y": "year", "yr": "year", "yrs": "year", "year": "year", "years": "year",
        "min": "minute", "mins": "minute", "minute": "minute", "minutes": "minute",
    }
    return f"{amount} {aliases.get(unit, unit)}"


async def bulk_set_adminshops_pids(product_id, entries):
    """Atomically update PIDs using exact or normalized existing plan durations only."""
    normalized=[]
    seen=set()
    for duration, pid in entries:
        duration=str(duration).strip()
        pid_text=str(pid).strip()
        if not duration or len(duration)>80:
            raise ValueError("Invalid duration")
        if pid_text not in ("0", "") and (not pid_text.isdigit() or int(pid_text)<=0 or len(pid_text)>80):
            raise ValueError(f"Invalid PID for {duration}; use a positive numeric PID or 0 to clear")
        key=_canonical_pid_duration(duration)
        if key in seen:
            raise ValueError(f"Duplicate duration: {duration}")
        seen.add(key)
        normalized.append((duration, key, None if pid_text in ("0", "") else pid_text))
    if not normalized:
        raise ValueError("No PID rows supplied")
    async with Session() as s:
        async with s.begin():
            product=await s.get(Product, int(product_id))
            if not product or not product.active:
                raise ValueError("Product not found or inactive")
            plans=(await s.scalars(select(ProductPlan).where(
                ProductPlan.product_id==int(product_id), ProductPlan.active==True
            ).with_for_update())).all()
            # Prefer exact labels, then accept safe singular/plural/unit aliases.
            exact={p.duration.strip().casefold():p for p in plans}
            canonical={}
            ambiguous=set()
            for p in plans:
                key=_canonical_pid_duration(p.duration)
                if key in canonical and canonical[key].id != p.id:
                    ambiguous.add(key)
                else:
                    canonical[key]=p
            missing=[]
            updated=[]
            for duration,key,pid_value in normalized:
                plan=exact.get(duration.casefold())
                if plan is None:
                    if key in ambiguous:
                        raise ValueError(f"Duration '{duration}' matches multiple existing plans; use the exact plan label")
                    plan=canonical.get(key)
                if not plan:
                    missing.append(duration)
                    continue
                plan.adminshops_pid=pid_value
                updated.append({"id":plan.id,"duration":plan.duration,"adminshops_pid":pid_value})
            if missing:
                available=", ".join(p.duration for p in plans) or "(no active plans found)"
                raise ValueError("Duration not found: " + ", ".join(missing) + ". Available active durations for this product: " + available)
            return updated


async def set_plan_adminshops_pid(plan_id, pid):
    pid = (str(pid).strip() if pid is not None else "")
    if pid and (not pid.isdigit() or int(pid) <= 0 or len(pid) > 80):
        raise ValueError("PID must be a positive numeric AdminShops product ID, or 0 to clear it.")
    async with Session() as s:
        pl = await s.get(ProductPlan, int(plan_id))
        if not pl:
            return False
        pl.adminshops_pid = pid or None
        await s.commit()
        return True

async def claim_adminshops_generation(order_id, request_key):
    async with Session() as s:
        async with s.begin():
            o = await s.scalar(select(Order).where(Order.order_id == order_id).with_for_update())
            if not o or o.status != "PAID_NO_STOCK":
                return False
            o.status = "ADMINSHOPS_PROCESSING"
            o.adminshops_request_key = str(request_key)[:100]
            o.adminshops_note = "Supplier generation request submitted"
            return True

async def mark_adminshops_pending(order_id, request_key, note):
    async with Session() as s:
        async with s.begin():
            o = await s.scalar(select(Order).where(Order.order_id == order_id).with_for_update())
            if not o or o.status not in ("PAID_NO_STOCK", "ADMINSHOPS_PROCESSING", "ADMINSHOPS_PENDING"):
                return False
            o.status = "ADMINSHOPS_PENDING"
            o.adminshops_request_key = str(request_key)[:100]
            o.adminshops_note = str(note or "Awaiting supplier reconciliation")[:2000]
            return True

async def complete_adminshops_order(order_id, key_text, admin_id=None):
    key_text = str(key_text or "").strip()
    if not key_text:
        raise ValueError("Key cannot be empty")
    async with Session() as s:
        async with s.begin():
            o = await s.scalar(select(Order).where(Order.order_id == order_id).with_for_update())
            if not o or o.status not in ("ADMINSHOPS_PENDING", "ADMINSHOPS_PROCESSING"):
                return None
            o.key_text = key_text
            o.status = "PAID"
            o.adminshops_note = f"Manually completed by admin {admin_id}" if admin_id else "Completed"
            o.paid_at = datetime.now(timezone.utc)
            return {"user_id": o.user_id, "key_text": key_text, "plan_id": o.plan_id, "duration": o.duration, "quantity": o.quantity}

async def refund_adminshops_pending(order_id, admin_id):
    async with Session() as s:
        async with s.begin():
            o = await s.scalar(select(Order).where(Order.order_id == order_id).with_for_update())
            if not o or o.status != "ADMINSHOPS_PENDING":
                return None
            user = await s.scalar(select(User).where(User.user_id == o.user_id).with_for_update())
            if not user:
                raise ValueError("Customer account not found")
            existing = await s.scalar(select(WalletTransaction.id).where(WalletTransaction.reference_id == f"ORDER_REFUND:{order_id}"))
            if existing:
                o.status = "REFUNDED"
                return {"credited": False, "user_id": o.user_id, "amount": float(o.amount_inr)}
            amount = round(float(o.amount_inr), 2)
            user.wallet_balance = round(float(user.wallet_balance or 0) + amount, 2)
            s.add(WalletTransaction(user_id=o.user_id, amount=amount, kind="CREDIT", note=f"Automatic/Manual supplier out-of-stock refund {order_id}", admin_id=admin_id, reference_id=f"ORDER_REFUND:{order_id}"))
            o.status = "REFUNDED"
            o.adminshops_note = f"Refunded by admin {admin_id}"
            return {"credited": True, "user_id": o.user_id, "amount": amount}

async def list_adminshops_pending_orders(limit=50):
    async with Session() as s:
        rows = (await s.execute(select(Order, User, Product, ProductPlan).join(User, User.user_id == Order.user_id).outerjoin(Product, Product.id == Order.product_id).outerjoin(ProductPlan, ProductPlan.id == Order.plan_id).where(Order.status == "ADMINSHOPS_PENDING").order_by(Order.created_at.asc()).limit(max(1, min(int(limit), 100))))).all()
        return [{"order_id":o.order_id,"user_id":o.user_id,"username":u.username,"full_name":u.full_name,"amount_inr":float(o.amount_inr),"payment_method":o.payment_method,"duration":o.duration,"quantity":o.quantity,"product_name":p.name if p else "Product","adminshops_pid":pl.adminshops_pid if pl else None,"request_key":o.adminshops_request_key,"note":o.adminshops_note,"created_at":o.created_at} for o,u,p,pl in rows]

async def add_referral_stock(reward_type, keys):
    reward_type=(reward_type or "").strip().upper()
    if reward_type not in ("ROOT", "NON_ROOT"): return 0
    async with Session() as s:
        existing=set((await s.scalars(select(ReferralKeyStock.key_text))).all())
        new_keys=[k for k in dict.fromkeys(keys) if k not in existing]
        s.add_all([ReferralKeyStock(reward_type=reward_type,key_text=k,status="AVAILABLE") for k in new_keys])
        await s.commit();return len(new_keys)

async def attach_referrer(user_id, referrer_id):
    if not referrer_id or int(referrer_id)==int(user_id): return False
    async with Session() as s:
        async with s.begin():
            u=await s.scalar(select(User).where(User.user_id==user_id).with_for_update())
            r=await s.get(User,int(referrer_id))
            if not u or not r or u.referred_by or u.referral_rewarded: return False
            # Only attach on first registration, before any paid order.
            prior=int(await s.scalar(select(func.count(Order.order_id)).where(Order.user_id==user_id,Order.status=="PAID")) or 0)
            if prior: return False
            u.referred_by=int(referrer_id)
            return True

async def award_referral_after_purchase(referred_user_id):
    """Create one pending reward for a referrer after their invitee's first paid purchase."""
    async with Session() as s:
        async with s.begin():
            u=await s.scalar(select(User).where(User.user_id==referred_user_id).with_for_update())
            if not u or not u.referred_by or u.referral_rewarded: return None
            # The caller invokes this only after a key was successfully delivered.
            u.referral_rewarded=True
            reward=ReferralReward(referrer_id=u.referred_by,referred_user_id=referred_user_id,status="PENDING")
            s.add(reward);await s.flush()
            return {"referrer_id":u.referred_by,"reward_id":reward.id}

async def referral_stats(user_id):
    async with Session() as s:
        total=int(await s.scalar(select(func.count(User.user_id)).where(User.referred_by==user_id)) or 0)
        active=int(await s.scalar(select(func.count(User.user_id)).where(User.referred_by==user_id,User.referral_rewarded==True)) or 0)
        trials=int(await s.scalar(select(func.count(ReferralReward.id)).where(ReferralReward.referrer_id==user_id,ReferralReward.status=="CLAIMED")) or 0)
        pending=int(await s.scalar(select(func.count(ReferralReward.id)).where(ReferralReward.referrer_id==user_id,ReferralReward.status=="PENDING")) or 0)
        return {"total":total,"active":active,"trials":trials,"pending":pending}

async def claim_referral_reward(user_id, reward_type):
    reward_type=(reward_type or "").strip().upper()
    if reward_type not in ("ROOT","NON_ROOT"): return None
    async with Session() as s:
        async with s.begin():
            reward=await s.scalar(select(ReferralReward).where(ReferralReward.referrer_id==user_id,ReferralReward.status=="PENDING").order_by(ReferralReward.id).with_for_update(skip_locked=True).limit(1))
            if not reward: return {"error":"NO_REWARD"}
            key=await s.scalar(select(ReferralKeyStock).where(ReferralKeyStock.reward_type==reward_type,ReferralKeyStock.status=="AVAILABLE").order_by(func.random()).with_for_update(skip_locked=True).limit(1))
            if not key: return {"error":"NO_STOCK"}
            key.status="CLAIMED";key.claimed_by=user_id
            reward.reward_type=reward_type;reward.key_text=key.key_text;reward.status="CLAIMED";reward.claimed_at=datetime.now(timezone.utc)
            return {"key_text":key.key_text,"reward_type":reward_type,"reward_id":reward.id}

async def add_product(name, price, description, category="Other Products", game=None):
    name=(name or "").strip()
    category=(category or "Other Products").strip()
    if not name or len(name)>160 or not category or len(category)>100:
        raise ValueError("Invalid product name or category")
    async with Session() as s:
        async with s.begin():
            duplicate=await s.scalar(select(func.count(Product.id)).where(
                func.lower(func.trim(Product.name))==name.casefold(),
                func.lower(func.trim(Product.category))==category.casefold(),
                Product.active==True
            ))
            if duplicate:raise ValueError("A product with this name already exists in this category")
            existing=await s.scalar(select(ProductCategory.name).where(
                func.lower(func.trim(ProductCategory.name))==category.casefold()
            ).limit(1))
            if existing:category=existing
            else:s.add(ProductCategory(game="__all__",name=category))
            p=Product(name=name,price_inr=price,description=description or "",category=category,game="__all__",active=True,maintenance=False)
            s.add(p);await s.flush()
            return {"id":p.id,"name":p.name,"category":p.category,"game":"__all__","active":bool(p.active)}


async def add_plan(product_id,duration,price_inr,price_usd,reseller_price_inr,reseller_price_usd):
    result = await add_plans_bulk(product_id, [(duration, price_inr, price_usd, reseller_price_inr, reseller_price_usd)])
    return result[0] if result else None



async def add_or_update_customer_plan(product_id, duration, customer_price):
    duration=str(duration or "").strip(); customer_price=float(customer_price)
    if not duration or len(duration)>80 or not 0<customer_price<=500000:
        raise ValueError("Invalid plan duration or customer price")
    async with Session() as s:
        async with s.begin():
            await s.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": int(product_id)})
            product=await s.get(Product,product_id)
            if not product: raise ValueError("Product not found")
            plan=await s.scalar(select(ProductPlan).where(
                ProductPlan.product_id==product_id,
                func.lower(func.trim(ProductPlan.duration))==duration.casefold()
            ).with_for_update())
            if plan:
                plan.price_inr=customer_price
                plan.price_usd=0
                return {"id":plan.id,"duration":plan.duration,"created":False}
            had_plans=bool(await s.scalar(select(func.count(ProductPlan.id)).where(ProductPlan.product_id==product_id)))
            plan=ProductPlan(product_id=product_id,duration=duration,price_inr=customer_price,
                price_usd=0,reseller_price_inr=0,reseller_price_usd=0)
            s.add(plan); await s.flush()
            if not had_plans:
                await s.execute(text("UPDATE key_stock SET plan_id=:plan WHERE product_id=:product AND plan_id IS NULL"), {"plan":plan.id,"product":product_id})
            return {"id":plan.id,"duration":plan.duration,"created":True}


async def update_reseller_price_by_duration(product_id, duration, reseller_price):
    duration=str(duration or "").strip(); reseller_price=float(reseller_price)
    if not duration or not 0<reseller_price<=500000:
        raise ValueError("Invalid plan duration or reseller price")
    async with Session() as s:
        async with s.begin():
            plan=await s.scalar(select(ProductPlan).where(
                ProductPlan.product_id==product_id,
                func.lower(func.trim(ProductPlan.duration))==duration.casefold(),
                ProductPlan.active==True
            ).with_for_update())
            if not plan: raise ValueError("Customer plan not found. Add the customer plan first using the same duration.")
            plan.reseller_price_inr=reseller_price
            plan.reseller_price_usd=0
            return {"id":plan.id,"duration":plan.duration}


async def bulk_customer_plan_prices(product_id, entries):
    """Atomically create/update customer prices for multiple durations."""
    cleaned=[]; seen=set()
    for duration, price in entries:
        duration=str(duration or "").strip(); price=float(price)
        if not duration or len(duration)>80 or not 0<price<=500000:
            raise ValueError("Invalid duration or customer price")
        key=duration.casefold()
        if key in seen: raise ValueError(f"Duplicate duration in input: {duration}")
        seen.add(key); cleaned.append((duration,price))
    if not cleaned: raise ValueError("No plan lines supplied")
    results=[]
    async with Session() as s:
        async with s.begin():
            await s.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": int(product_id)})
            product=await s.get(Product,product_id)
            if not product: raise ValueError("Product not found")
            existing=(await s.scalars(select(ProductPlan).where(ProductPlan.product_id==product_id).with_for_update())).all()
            by_duration={p.duration.strip().casefold():p for p in existing}
            had_plans=bool(existing)
            for duration,price in cleaned:
                plan=by_duration.get(duration.casefold())
                if plan:
                    plan.price_inr=price; plan.price_usd=0
                    results.append({"id":plan.id,"duration":plan.duration,"created":False})
                else:
                    plan=ProductPlan(product_id=product_id,duration=duration,price_inr=price,price_usd=0,
                                     reseller_price_inr=0,reseller_price_usd=0)
                    s.add(plan); await s.flush()
                    results.append({"id":plan.id,"duration":plan.duration,"created":True})
                    if not had_plans:
                        await s.execute(text("UPDATE key_stock SET plan_id=:plan WHERE product_id=:product AND plan_id IS NULL"),
                                         {"plan":plan.id,"product":product_id})
                    had_plans=True
    return results


async def bulk_reseller_plan_prices(product_id, entries):
    """Atomically update reseller prices for existing durations only."""
    cleaned=[]; seen=set()
    for duration, price in entries:
        duration=str(duration or "").strip(); price=float(price)
        if not duration or len(duration)>80 or not 0<price<=500000:
            raise ValueError("Invalid duration or reseller price")
        key=duration.casefold()
        if key in seen: raise ValueError(f"Duplicate duration in input: {duration}")
        seen.add(key); cleaned.append((duration,price))
    if not cleaned: raise ValueError("No plan lines supplied")
    async with Session() as s:
        async with s.begin():
            await s.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": int(product_id)})
            plans=(await s.scalars(select(ProductPlan).where(ProductPlan.product_id==product_id,ProductPlan.active==True).with_for_update())).all()
            by_duration={p.duration.strip().casefold():p for p in plans}
            missing=[d for d,_ in cleaned if d.casefold() not in by_duration]
            if missing: raise ValueError("Customer plan not found for: "+", ".join(missing)+". Add customer plans first.")
            for duration,price in cleaned:
                plan=by_duration[duration.casefold()]
                plan.reseller_price_inr=price; plan.reseller_price_usd=0
    return [{"duration":d,"price":p} for d,p in cleaned]


async def add_plans_bulk(product_id, plans):
    """Atomically create a batch; reject duplicate durations before any insert."""
    cleaned=[]
    seen=set()
    for duration, customer_inr, customer_usd, reseller_inr, reseller_usd in plans:
        duration=str(duration or '').strip()
        values=[float(customer_inr),float(customer_usd),float(reseller_inr),float(reseller_usd)]
        if not duration or len(duration)>80 or any(v<0 or v>500000 for v in values):
            raise ValueError('Invalid plan duration or price')
        norm=duration.casefold()
        if norm in seen: raise ValueError(f'Duplicate duration in batch: {duration}')
        seen.add(norm); cleaned.append((duration,*values))
    if not cleaned: return []
    async with Session() as s:
        async with s.begin():
            # Serialize plan creation for this product across concurrent admin sessions.
            await s.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'), {'lock_id': int(product_id)})
            product=await s.get(Product,product_id)
            if not product: raise ValueError('Product not found')
            existing=(await s.scalars(select(ProductPlan.duration).where(ProductPlan.product_id==product_id))).all()
            existing_norm={str(x).strip().casefold() for x in existing}
            conflicts=[d for d,*_ in cleaned if d.casefold() in existing_norm]
            if conflicts: raise ValueError('Plan duration already exists: '+', '.join(conflicts))
            had_plans=bool(existing)
            created=[]
            for duration,customer_inr,customer_usd,reseller_inr,reseller_usd in cleaned:
                pl=ProductPlan(product_id=product_id,duration=duration,price_inr=customer_inr,price_usd=customer_usd,reseller_price_inr=reseller_inr,reseller_price_usd=reseller_usd)
                s.add(pl); await s.flush()
                if not had_plans and len(created)==0:
                    await s.execute(text('UPDATE key_stock SET plan_id=:plan WHERE product_id=:product AND plan_id IS NULL'), {'plan':pl.id,'product':product_id})
                created.append({'id':pl.id,'duration':pl.duration})
            return created

async def find_duplicate_stock_keys(keys):
    """Return submitted keys already present anywhere in stock, regardless of status."""
    normalized=list(dict.fromkeys(str(k).strip() for k in keys if str(k).strip()))
    if not normalized:
        return []
    wanted={k.casefold():k for k in normalized}
    async with Session() as s:
        rows=(await s.scalars(select(KeyStock.key_text).where(
            func.lower(func.btrim(KeyStock.key_text)).in_(list(wanted.keys()))
        ))).all()
    existing={str(value).strip().casefold() for value in rows}
    return [key for key in normalized if key.casefold() in existing]

async def remove_stock_key(key_id):
    """Delete an inventory row only if it has not been sold; sold records are immutable."""
    async with Session() as s:
        async with s.begin():
            key=await s.scalar(select(KeyStock).where(KeyStock.id==key_id).with_for_update())
            if not key:
                return "NOT_FOUND"
            if key.status=="SOLD" or key.order_id:
                return "SOLD"
            await s.delete(key)
            return "REMOVED"

async def add_stock(plan_id, keys):
    """Globally deduplicate keys (case/outer-whitespace insensitive), including concurrent imports."""
    normalized=list(dict.fromkeys(str(k).strip() for k in keys if str(k).strip()))
    if any(k.casefold() in {"/cancel", "cancel"} for k in normalized):
        raise ValueError("Cancellation commands cannot be stored as stock keys. Upload only actual keys, one per line.")
    if not normalized: return 0
    async with Session() as s:
        async with s.begin():
            pl=await s.get(ProductPlan,plan_id)
            if not pl:return 0
            added=0
            for key in normalized:
                result=await s.execute(text("INSERT INTO key_stock (product_id, plan_id, key_text, status, created_at) VALUES (:pid,:plan,:key,'AVAILABLE',NOW()) ON CONFLICT DO NOTHING"), {'pid':pl.product_id,'plan':plan_id,'key':key})
                added += max(0, result.rowcount or 0)
            return added

async def list_orders(user_id):
    async with Session() as s:
        stmt=(select(Order, Product.name).outerjoin(Product, Product.id==Order.product_id).where(
            Order.user_id==user_id,
            Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")),
            Order.status=="PAID",
            Order.key_text.is_not(None),
            Order.key_text!="",
        ).order_by(Order.created_at.desc()).limit(30))
        rows=(await s.execute(stmt)).all()
        return [{"order_id":o.order_id,"user_id":o.user_id,"product_name":name or "Wallet Balance Top-up","amount_inr":float(o.amount_inr),"status":o.status,"duration":o.duration,"quantity":o.quantity,"key_text":o.key_text,"created_at":o.created_at,"payment_method":o.payment_method} for o,name in rows]

async def create_topup_order(user_id, amount, payment_method="FAM_TOPUP"):
    amount = round(float(amount), 2)
    if amount < 10 or amount > 50000:
        raise ValueError("Top-up amount must be between ₹10 and ₹50,000")
    order_id="PA-TOPUP-"+secrets.token_hex(7).upper()
    async with Session() as s:
        s.add(Order(order_id=order_id,user_id=user_id,product_id=None,plan_id=None,duration="Wallet Balance",quantity=1,amount_inr=round(float(amount),2),status="PENDING",payment_method=payment_method))
        await s.commit()
    return {"order_id":order_id}

async def fulfill_wallet_topup(order_id):
    async with Session() as s:
        async with s.begin():
            o=await s.scalar(select(Order).where(Order.order_id==order_id).with_for_update())
            if not o or o.payment_method not in ("TOPUP", "FAM_TOPUP"): return None
            if o.status=="PAID": return {"credited":False,"user_id":o.user_id,"amount":float(o.amount_inr)}
            if o.status not in ("PENDING","EXPIRED"): return None
            u=await s.scalar(select(User).where(User.user_id==o.user_id).with_for_update())
            if not u:return None
            existing_tx=await s.scalar(select(WalletTransaction.id).where(WalletTransaction.reference_id==f"TOPUP:{order_id}"))
            if existing_tx:
                o.status="PAID"
                return {"credited":False,"user_id":o.user_id,"amount":float(o.amount_inr)}
            u.wallet_balance=float(u.wallet_balance or 0)+float(o.amount_inr)
            o.status="PAID";o.paid_at=datetime.now(timezone.utc)
            s.add(WalletTransaction(user_id=o.user_id,amount=o.amount_inr,kind="CREDIT",note=f"FamGateway wallet top-up {order_id}",admin_id=None,reference_id=f"TOPUP:{order_id}"))
            return {"credited":True,"user_id":o.user_id,"amount":float(o.amount_inr)}

async def user_order_stats(user_id):
    async with Session() as s:
        count=int(await s.scalar(select(func.count(Order.order_id)).where(Order.user_id==user_id,Order.status=="PAID",Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")))) or 0)
        spent=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(Order.user_id==user_id,Order.status=="PAID",Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")))) or 0)
        return {"orders":count,"spent":spent}

async def set_reseller(user_id, enabled=True):
    async with Session() as s:
        u=await s.get(User,user_id)
        if u:u.is_reseller=enabled;await s.commit()


async def list_resellers(limit=50):
    """Return reseller accounts for the admin reseller-management screen."""
    async with Session() as s:
        stmt = (select(User)
                .where(User.is_reseller == True)
                .order_by(User.created_at.desc())
                .limit(max(1, min(int(limit), 500))))
        rows = (await s.scalars(stmt)).all()
        return [{
            "user_id": u.user_id,
            "username": u.username,
            "full_name": u.full_name,
            "wallet_balance": float(u.wallet_balance or 0),
            "created_at": u.created_at,
        } for u in rows]

async def credit_wallet(user_id, amount):
    async with Session() as s:
        async with s.begin():
            u=await s.scalar(select(User).where(User.user_id==user_id).with_for_update())
            if not u:return None
            u.wallet_balance=float(u.wallet_balance or 0)+float(amount)
            return float(u.wallet_balance)


async def admin_log(admin_id, action, details=""):
    async with Session() as s:
        s.add(AdminLog(admin_id=admin_id, action=action[:80], details=str(details)[:4000])); await s.commit()

async def dashboard_stats():
    async with Session() as s:
        users=int(await s.scalar(select(func.count(User.user_id))) or 0)
        orders=int(await s.scalar(select(func.count(Order.order_id))) or 0)
        paid=int(await s.scalar(select(func.count(Order.order_id)).where(Order.status=="PAID", Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")))) or 0)
        revenue=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(Order.status=="PAID", Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")))) or 0)
        stock=int(await s.scalar(select(func.count(KeyStock.id)).where(KeyStock.status=="AVAILABLE")) or 0)
        sold_stock=int(await s.scalar(select(func.count(KeyStock.id)).where(KeyStock.status=="SOLD")) or 0)
        resellers=int(await s.scalar(select(func.count(User.user_id)).where(User.is_reseller==True)) or 0)
        pending=int(await s.scalar(select(func.count(Order.order_id)).where(Order.status.in_(["PENDING","EXPIRED","PAID_NO_STOCK"]))) or 0)
        india_tz=timezone(timedelta(hours=5, minutes=30)); now=datetime.now(india_tz); today_start=now.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc)
        today_revenue=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(Order.status=="PAID", Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")), Order.paid_at >= today_start)) or 0)
        today_orders=int(await s.scalar(select(func.count(Order.order_id)).where(Order.status=="PAID",Order.payment_method.notin_(("TOPUP", "FAM_TOPUP")),Order.paid_at>=today_start)) or 0)
        return {"users":users,"resellers":resellers,"orders":orders,"paid":paid,"pending":pending,"revenue":revenue,"today_revenue":today_revenue,"today_orders":today_orders,"stock":stock,"sold_stock":sold_stock}

async def search_users(term, limit=15):
    async with Session() as s:
        stmt=select(User).order_by(User.created_at.desc()).limit(limit)
        if term:
            clean_term=term.strip().lstrip("@")
            t=f"%{clean_term}%"
            if clean_term.isdigit(): stmt=stmt.where(or_(User.user_id==int(clean_term), User.username.ilike(t), User.full_name.ilike(t)))
            else: stmt=stmt.where(or_(User.username.ilike(t), User.full_name.ilike(t)))
        rows=(await s.scalars(stmt)).all()
        return [{"user_id":u.user_id,"username":u.username,"full_name":u.full_name,"wallet_balance":float(u.wallet_balance or 0),"is_banned":u.is_banned,"is_reseller":u.is_reseller,"created_at":u.created_at} for u in rows]


async def admin_users_overview():
    """Registered-user count and lifetime paid product spend (wallet top-ups excluded)."""
    async with Session() as s:
        total=int(await s.scalar(select(func.count(User.user_id))) or 0)
        spent=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(
            Order.status=="PAID", Order.payment_method.notin_(("TOPUP", "FAM_TOPUP"))
        )) or 0)
        return {"total_users":total,"total_spent":spent}


async def admin_users_page(page=0, page_size=10):
    """Newest-first registered users page; page is zero-based."""
    page=max(0,int(page)); page_size=max(1,min(20,int(page_size)))
    async with Session() as s:
        rows=(await s.scalars(select(User).order_by(User.created_at.desc(),User.user_id.desc()).offset(page*page_size).limit(page_size))).all()
        return [{"user_id":u.user_id,"username":u.username,"full_name":u.full_name,
                 "wallet_balance":float(u.wallet_balance or 0),"is_banned":u.is_banned,
                 "is_reseller":u.is_reseller,"created_at":u.created_at} for u in rows]

async def admin_user(user_id):
    async with Session() as s:
        u=await s.get(User,user_id)
        if not u:return None
        count=int(await s.scalar(select(func.count(Order.order_id)).where(Order.user_id==user_id)) or 0)
        spent=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(Order.user_id==user_id,Order.status=="PAID")) or 0)
        return {"user_id":u.user_id,"username":u.username,"full_name":u.full_name,"wallet_balance":float(u.wallet_balance or 0),"is_banned":u.is_banned,"is_reseller":u.is_reseller,"orders":count,"spent":spent,"created_at":u.created_at}

async def set_banned(user_id, enabled):
    async with Session() as s:
        u=await s.get(User,user_id)
        if not u:return False
        u.is_banned=bool(enabled);await s.commit();return True

async def adjust_wallet(user_id, amount, admin_id, note="Admin adjustment"):
    """Apply a bounded, finite INR adjustment and write its ledger row atomically."""
    try:
        adjustment = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Enter a valid wallet amount")
    if not adjustment.is_finite() or adjustment == 0 or abs(adjustment) > Decimal("500000.00"):
        raise ValueError("Wallet adjustment must be between ₹0.01 and ₹500,000.00")

    async with Session() as s:
        async with s.begin():
            u=await s.scalar(select(User).where(User.user_id==user_id).with_for_update())
            if not u:return None
            current = Decimal(str(u.wallet_balance or 0))
            new = (current + adjustment).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if new < 0:
                raise ValueError("Wallet balance cannot become negative")
            u.wallet_balance = new
            s.add(WalletTransaction(
                user_id=user_id, amount=abs(adjustment),
                kind="CREDIT" if adjustment > 0 else "DEBIT",
                note=str(note or "Admin adjustment")[:255], admin_id=admin_id
            ))
            return new

async def wallet_history(user_id, limit=10):
    async with Session() as s:
        rows=(await s.scalars(select(WalletTransaction).where(WalletTransaction.user_id==user_id).order_by(WalletTransaction.created_at.desc()).limit(limit))).all()
        return [{"amount":float(x.amount),"kind":x.kind,"note":x.note,"created_at":x.created_at} for x in rows]

async def admin_orders(limit=20):
    """Return only successfully paid orders, newest successful payment first."""
    async with Session() as s:
        rows=(await s.scalars(
            select(Order)
            .where(Order.status == "PAID")
            .order_by(Order.paid_at.desc().nullslast(), Order.created_at.desc())
            .limit(max(1, min(int(limit), 100)))
        )).all()
        return [{"order_id":o.order_id,"user_id":o.user_id,"amount_inr":float(o.amount_inr),"status":o.status,"payment_method":o.payment_method,"created_at":o.created_at,"paid_at":o.paid_at,"product_id":o.product_id,"plan_id":o.plan_id,"duration":o.duration,"quantity":o.quantity} for o in rows]

async def admin_stock_summary():
    async with Session() as s:
        rows=(await s.execute(select(KeyStock.plan_id,KeyStock.status,func.count(KeyStock.id)).group_by(KeyStock.plan_id,KeyStock.status))).all()
        return [{"plan_id":pid,"status":status,"count":int(count)} for pid,status,count in rows]

async def set_reseller_pricing(plan_id, inr, usd=0):
    async with Session() as s:
        pl=await s.get(ProductPlan,plan_id)
        if not pl:return False
        pl.reseller_price_inr=inr;pl.reseller_price_usd=usd;await s.commit();return True

async def edit_product(product_id, name=None, category=None, description=None):
    if name is not None:
        name=str(name).strip()
        if not name or len(name)>160: raise ValueError("Invalid product name")
    if category is not None:
        category=str(category).strip()
        if not category or len(category)>100: raise ValueError("Invalid category name")
    async with Session() as s:
        async with s.begin():
            p=await s.get(Product,product_id)
            if not p:return False
            target_name=name if name is not None else p.name
            target_category=category if category is not None else p.category
            duplicate=await s.scalar(select(func.count(Product.id)).where(
                Product.id!=product_id,Product.active==True,
                func.lower(func.trim(Product.name))==target_name.casefold(),
                func.lower(func.trim(Product.category))==target_category.casefold(),
                Product.game==p.game
            ))
            if duplicate: raise ValueError("A product with this name already exists in this category")
            if name is not None:p.name=name
            if category is not None:
                existing=await s.scalar(select(ProductCategory.name).where(
                    ProductCategory.game==p.game,
                    func.lower(func.trim(ProductCategory.name))==category.casefold()
                ).limit(1))
                if existing: category=existing
                else: s.add(ProductCategory(game=p.game,name=category))
                p.category=category
            if description is not None:p.description=description
        return True

async def set_product_maintenance(product_id, enabled):
    async with Session() as s:
        p=await s.get(Product,product_id)
        if not p:return False
        p.maintenance=bool(enabled);await s.commit();return True

async def deactivate_product(product_id):
    async with Session() as s:
        p=await s.get(Product,product_id)
        if not p:return False
        p.active=False
        await s.execute(text("UPDATE product_plans SET active=FALSE WHERE product_id=:pid"),{"pid":product_id})
        await s.commit();return True

async def create_coupon(code, discount_percent, usage_limit):
    code=str(code).upper().strip()
    discount_percent=int(discount_percent); usage_limit=int(usage_limit)
    if not code or len(code)>40 or not code.replace("-","").replace("_","").isalnum() or not 1<=discount_percent<=100 or usage_limit<0:return False
    async with Session() as s:
        if await s.get(Coupon,code):return False
        s.add(Coupon(code=code,discount_percent=discount_percent,usage_limit=usage_limit));await s.commit();return True


async def list_coupons(limit=100):
    """Return coupons for the admin coupon-management screen."""
    async with Session() as s:
        stmt = select(Coupon).order_by(Coupon.created_at.desc()).limit(max(1, min(int(limit), 500)))
        rows = (await s.scalars(stmt)).all()
        return [{
            "code": c.code,
            "discount_percent": c.discount_percent,
            "usage_limit": c.usage_limit,
            "used_count": c.used_count,
            "active": bool(c.active),
            "created_at": c.created_at,
        } for c in rows]


async def update_coupon(code, discount_percent=None, usage_limit=None, active=None):
    """Update coupon fields; returns False if the coupon does not exist or values are invalid."""
    code = str(code).upper().strip()
    if discount_percent is not None:
        try: discount_percent = int(discount_percent)
        except (TypeError, ValueError): return False
        if not 1 <= discount_percent <= 100: return False
    if usage_limit is not None:
        try: usage_limit = int(usage_limit)
        except (TypeError, ValueError): return False
        if usage_limit < 0: return False
    async with Session() as s:
        coupon = await s.get(Coupon, code)
        if coupon is None: return False
        if discount_percent is not None: coupon.discount_percent = discount_percent
        if usage_limit is not None: coupon.usage_limit = usage_limit
        if active is not None: coupon.active = bool(active)
        await s.commit()
        return True


async def delete_coupon(code):
    """Delete a coupon by its normalized code."""
    code = str(code).upper().strip()
    async with Session() as s:
        coupon = await s.get(Coupon, code)
        if coupon is None: return False
        await s.delete(coupon)
        await s.commit()
        return True

async def get_bot_settings():
    async with Session() as s:
        rows=(await s.scalars(select(BotSetting))).all();return {x.key:x.value for x in rows}

async def set_bot_setting(key,value):
    async with Session() as s:
        row=await s.get(BotSetting,key)
        if row:row.value=str(value)
        else:s.add(BotSetting(key=key,value=str(value)))
        await s.commit()

async def recent_admin_logs(limit=20):
    async with Session() as s:
        rows=(await s.scalars(select(AdminLog).order_by(AdminLog.created_at.desc()).limit(limit))).all()
        return [{"admin_id":x.admin_id,"action":x.action,"details":x.details,"created_at":x.created_at} for x in rows]

async def broadcast_user_ids(resellers=False):
    async with Session() as s:
        stmt=select(User.user_id).where(User.is_banned==False)
        if resellers:stmt=stmt.where(User.is_reseller==True)
        return list((await s.scalars(stmt)).all())


async def claim_purchase_broadcast(order_id):
    """Claim a new/previously failed purchase announcement; SENT orders never repeat."""
    async with engine.begin() as conn:
        result = await conn.execute(text("""
            INSERT INTO purchase_broadcasts (order_id, status)
            VALUES (:oid, 'SENDING')
            ON CONFLICT (order_id) DO UPDATE SET status='SENDING'
            WHERE purchase_broadcasts.status='FAILED'
            RETURNING order_id
        """), {"oid": str(order_id)})
        return result.scalar_one_or_none() is not None

async def finish_purchase_broadcast(order_id, sent_count):
    """Persist success only after Telegram accepted at least one recipient message."""
    status = 'SENT' if int(sent_count or 0) > 0 else 'FAILED'
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE purchase_broadcasts SET status=:status WHERE order_id=:oid"),
                           {"status": status, "oid": str(order_id)})

async def claim_purchase_topic_notification(order_id):
    """Atomically claim an order once; never re-post the same order to a topic."""
    async with engine.begin() as conn:
        result = await conn.execute(text("""
            INSERT INTO purchase_topic_notifications (order_id, status)
            VALUES (:oid, 'SENDING')
            ON CONFLICT (order_id) DO NOTHING
            RETURNING order_id
        """), {"oid": str(order_id)})
        return result.scalar_one_or_none() is not None


async def finish_purchase_topic_notification(order_id, status):
    status = "SENT" if str(status).upper() == "SENT" else "FAILED"
    async with engine.begin() as conn:
        await conn.execute(text("""
            UPDATE purchase_topic_notifications
            SET status=:status, updated_at=NOW()
            WHERE order_id=:oid
        """), {"status": status, "oid": str(order_id)})


async def set_key_status(key_id, status):
    if status not in {"AVAILABLE","SOLD","EXPIRED"}:return False
    async with Session() as s:
        async with s.begin():
            key=await s.scalar(select(KeyStock).where(KeyStock.id==key_id).with_for_update())
            if not key:return False
            if status=="AVAILABLE":
                duplicate=await s.scalar(select(KeyStock.id).where(KeyStock.id!=key_id,KeyStock.status!="DUPLICATE",func.lower(func.trim(KeyStock.key_text))==key.key_text.strip().lower()).limit(1))
                if duplicate:return False
                key.order_id=None
            key.status=status
            return True


async def record_refund(order_id, status, note, admin_id):
    allowed={"REQUESTED","PROCESSING","REFUNDED","REJECTED"}
    status=status.upper()
    if status not in allowed:return False
    async with Session() as s:
        if not await s.get(Order,order_id):return False
        s.add(RefundRecord(order_id=order_id,status=status,note=note,admin_id=admin_id));await s.commit();return True

async def refund_history(limit=20):
    async with Session() as s:
        rows=(await s.scalars(select(RefundRecord).order_by(RefundRecord.created_at.desc()).limit(limit))).all()
        return [{"order_id":r.order_id,"status":r.status,"note":r.note,"admin_id":r.admin_id,"created_at":r.created_at} for r in rows]

async def list_keys(plan_id, status=None, limit=10, offset=0):
    async with Session() as s:
        stmt=(select(KeyStock, Order, User)
              .outerjoin(Order, Order.order_id==KeyStock.order_id)
              .outerjoin(User, User.user_id==Order.user_id)
              .where(KeyStock.plan_id==plan_id)
              .order_by(KeyStock.id.desc()))
        if status:stmt=stmt.where(KeyStock.status==status.upper())
        total=int(await s.scalar(select(func.count(KeyStock.id)).where(
            KeyStock.plan_id==plan_id,
            *([KeyStock.status==status.upper()] if status else [])
        )) or 0)
        rows=(await s.execute(stmt.offset(max(0,offset)).limit(limit))).all()
        return {"items":[
            {"id":k.id,"key_text":k.key_text,"status":k.status,"created_at":k.created_at,
             "order_id":k.order_id,"user_id":(o.user_id if o else None),
             "username":(u.username if u else None),"phone":(u.phone if u else None)}
            for k,o,u in rows
        ],"total":total}

# Button-driven catalogue administration
async def admin_all_products():
    async with Session() as s:
        rows=(await s.scalars(select(Product).where(Product.active == True).order_by(Product.category,Product.id))).all()
        return [{"id":p.id,"name":p.name,"category":p.category,"active":p.active,"maintenance":bool(p.maintenance)} for p in rows]

async def admin_all_plans(product_id):
    async with Session() as s:
        rows=(await s.scalars(select(ProductPlan).where(ProductPlan.product_id==product_id,ProductPlan.active==True).order_by(ProductPlan.id))).all()
        return [{"id":p.id,"duration":p.duration,"price_inr":float(p.price_inr),"reseller_price_inr":float(p.reseller_price_inr),"adminshops_pid":p.adminshops_pid,"active":p.active} for p in rows]

async def edit_plan_admin(plan_id, duration=None, price_inr=None, reseller_price_inr=None):
    if duration is not None:
        duration=str(duration).strip()
        if not duration or len(duration)>80: raise ValueError("Invalid plan duration")
    for value in (price_inr,reseller_price_inr):
        if value is not None and (float(value)<0 or float(value)>500000): raise ValueError("Invalid plan price")
    async with Session() as s:
        p=await s.get(ProductPlan,plan_id)
        if not p:return False
        if duration is not None:
            duplicate=await s.scalar(select(func.count(ProductPlan.id)).where(ProductPlan.product_id==p.product_id,func.lower(func.trim(ProductPlan.duration))==duration.casefold(),ProductPlan.id!=plan_id))
            if duplicate: raise ValueError("Another plan already uses this duration")
            p.duration=duration
        if price_inr is not None:p.price_inr=price_inr
        if reseller_price_inr is not None:p.reseller_price_inr=reseller_price_inr
        await s.commit();return True

async def deactivate_plan_admin(plan_id):
    async with Session() as s:
        p=await s.get(ProductPlan,plan_id)
        if not p:return False
        p.active=False;await s.commit();return True

async def rename_category_admin(old_name,new_name,game=None):
    new_name=(new_name or "").strip()
    old_name=(old_name or "").strip()
    if not new_name or len(new_name)>100:return False
    if new_name.casefold()==old_name.casefold():return True
    async with Session() as s:
        async with s.begin():
            rows=(await s.scalars(select(Product).where(
                func.lower(func.trim(Product.category))==old_name.casefold()
            ))).all()
            category=await s.scalar(select(ProductCategory).where(
                func.lower(func.trim(ProductCategory.name))==old_name.casefold()
            ))
            if not rows and not category:return False
            collision=await s.scalar(select(func.count(ProductCategory.name)).where(
                func.lower(func.trim(ProductCategory.name))==new_name.casefold()
            ))
            product_collision=await s.scalar(select(func.count(Product.id)).where(
                func.lower(func.trim(Product.category))==new_name.casefold()
            ))
            if collision or product_collision:return False
            for product in rows:product.category=new_name
            if category:await s.delete(category)
            s.add(ProductCategory(game="__all__",name=new_name))
        return True




async def category_products_admin(name,game=None):
    async with Session() as s:
        return int(await s.scalar(select(func.count(Product.id)).where(
            func.lower(func.trim(Product.category))==str(name).strip().casefold(),Product.active==True
        )) or 0)




async def delete_category_admin(name,game=None):
    """Delete a global category and its catalogue items, retaining detached order history."""
    async with Session() as s:
        async with s.begin():
            normalized=str(name or "").strip().casefold()
            category=await s.scalar(select(ProductCategory).where(
                func.lower(func.trim(ProductCategory.name))==normalized
            ))
            products=(await s.scalars(select(Product).where(
                func.lower(func.trim(Product.category))==normalized
            ).with_for_update())).all()
            product_ids=[p.id for p in products]
            if not category and not product_ids:return 0
            if product_ids:
                plan_ids=list((await s.scalars(select(ProductPlan.id).where(ProductPlan.product_id.in_(product_ids)))).all())
                await s.execute(update(Order).where(or_(Order.product_id.in_(product_ids),Order.plan_id.in_(plan_ids or [-1]))).values(product_id=None,plan_id=None))
                await s.execute(delete(KeyStock).where(KeyStock.product_id.in_(product_ids)))
                await s.execute(delete(ProductPlan).where(ProductPlan.product_id.in_(product_ids)))
                await s.execute(delete(Product).where(Product.id.in_(product_ids)))
            if category:await s.delete(category)
            return len(product_ids)+(1 if category else 0)




async def delete_product_admin(product_id):
    """Delete product, plans and stock while retaining financial/order history detached from the catalogue."""
    async with Session() as s:
        async with s.begin():
            p=await s.get(Product,product_id,with_for_update=True)
            if not p:return "NOT_FOUND"
            plan_ids=list((await s.scalars(select(ProductPlan.id).where(ProductPlan.product_id==product_id))).all())
            await s.execute(update(Order).where(or_(Order.product_id==product_id, Order.plan_id.in_(plan_ids or [-1]))).values(product_id=None,plan_id=None))
            await s.execute(delete(KeyStock).where(KeyStock.product_id==product_id))
            await s.execute(delete(ProductPlan).where(ProductPlan.product_id==product_id))
            await s.delete(p)
            return "DELETED"


async def search_catalog(term, limit=30):
    term=(term or '').strip()
    async with Session() as s:
        stmt=select(Product).where(Product.active==True).order_by(Product.category,Product.name).limit(max(1,min(int(limit),100)))
        if term:
            like=f"%{term}%"
            stmt=stmt.where(or_(Product.name.ilike(like),Product.category.ilike(like),Product.description.ilike(like)))
        rows=(await s.scalars(stmt)).all()
        return [{'id':p.id,'name':p.name,'category':p.category,'maintenance':bool(p.maintenance)} for p in rows]

async def stock_export(plan_id, status='AVAILABLE', limit=5000):
    async with Session() as s:
        stmt=select(KeyStock).where(KeyStock.plan_id==plan_id).order_by(KeyStock.id).limit(max(1,min(int(limit),10000)))
        if status and status!='ALL': stmt=stmt.where(KeyStock.status==status.upper())
        rows=(await s.scalars(stmt)).all()
        return [{'id':k.id,'key_text':k.key_text,'status':k.status,'order_id':k.order_id,'created_at':k.created_at} for k in rows]

async def stock_order_history(key_id):
    async with Session() as s:
        row=await s.get(KeyStock,key_id)
        if not row:return None
        order=await s.get(Order,row.order_id) if row.order_id else None
        return {'id':row.id,'status':row.status,'order_id':row.order_id,'key_text':row.key_text,'user_id':order.user_id if order else None,'amount_inr':float(order.amount_inr) if order else None,'created_at':order.created_at if order else None}

async def payment_reconciliation(limit=100, newest_first=False):
    async with Session() as s:
        ordering = Order.created_at.desc() if newest_first else Order.created_at
        rows=(await s.scalars(select(Order).where(Order.status.in_(['PENDING','EXPIRED','PAID_NO_STOCK'])).order_by(ordering).limit(max(1,min(int(limit),500)) ))).all()
        return [{'order_id':o.order_id,'user_id':o.user_id,'amount_inr':float(o.amount_inr),'status':o.status,'payment_method':o.payment_method,'created_at':o.created_at} for o in rows]

async def reseller_performance(user_id):
    async with Session() as s:
        count=int(await s.scalar(select(func.count(Order.order_id)).where(Order.user_id==user_id,Order.status=='PAID',Order.payment_method!='TOPUP')) or 0)
        sales=float(await s.scalar(select(func.coalesce(func.sum(Order.amount_inr),0)).where(Order.user_id==user_id,Order.status=='PAID',Order.payment_method!='TOPUP')) or 0)
        return {'orders':count,'sales_inr':sales}


async def health_check():
    async with engine.connect() as conn:
        await conn.execute(text('SELECT 1'))
    return True
