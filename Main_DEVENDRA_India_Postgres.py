import asyncio
import os
import re
import psycopg2
from psycopg2 import Error as PostgresError
import random
import logging
import time
import json
import aiohttp
import hmac
import hashlib
import html
import unicodedata
import math
import urllib.parse
import uuid
from datetime import datetime, timedelta
from typing import Optional, List, Tuple, Dict, Any

from aiogram import Bot, Dispatcher, F, BaseMiddleware
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove,
    InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, Message, Dice, BufferedInputFile
)

# ==============================================================================
# 1. BOT CONFIGURATION & CONSTANTS
# ==============================================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "YOUR_BOT_USERNAME")
try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
except (TypeError, ValueError):
    ADMIN_ID = 0
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "@ADMIN_USERNAME")

# --- DEVENDRA Payment Gateway (new) ---
DEVENDRA_API_TOKEN = os.getenv("FAMGATEWAY_API_KEY", os.getenv("DEVENDRA_API_TOKEN", "PAYMENT_GATEWAY_API_TOKEN")).strip()
 # Replace with your actual API token
DEVENDRA_CREATE_ORDER_URL = "https://famgateway.in/api/create-order"
DEVENDRA_CHECK_STATUS_URL = "https://famgateway.in/api/verify-order.php"
DEVENDRA_ORDER_TIMEOUT_MINUTES = 5
# After payment the gateway redirects the user here (your bot link)
DEVENDRA_REDIRECT_URL = f"https://t.me/{BOT_USERNAME}"

# --- AdminShops key-generation API ---
ADMINSHOPS_API_BASE = "https://adminshops.com/api/v1"
ADMINSHOPS_API_TOKEN = os.getenv("ADMINSHOPS_API_TOKEN", "YOUR_ADMINSHOPS_API_TOKEN").strip()
ADMINSHOPS_API_TIMEOUT = 25

USDT_TO_INR = 90.0
VIP_DISCOUNT_PERCENTAGE = 10.0
VIP_PRICE_INR = 1000.0

WELCOME_STICKER_ID = "CAACAgIAAxkBAAEU-WZmH_..."  # Replace with your sticker ID

FIXED_CATEGORIES = [
    "ANDROID NON ROOT PANEL",
    "ANDROID ROOT PANEL",
    "PC PANEL"
]

# ==============================================================================
# YOUR PREMIUM EMOJIS – all required emoji IDs (updated with new premium ones)
# ==============================================================================
DEFAULT_EMOJIS = {
    'product_store': '5312361253610475399',
    'profile': '5258011929993026890',
    'add_balance': '5985630530111020079',
    'history': '6032594876506312598',
    'support': '5967280668885913944',
    'store_title': '5994502837327892086',
    'back': '5877536313623711363',
    'upi': '5807750375033278838',
    'reseller': '5886505193180239900',
    'tutorial': '6005986106703613755',
    'telegram': '5875465628285931233',
    'whatsapp': '5954224165874569584',
    'welcome': '5994502837327892086',
    'vip': '5206607081334906820',
    'category_android_non_root': '6161172706856282588',
    'category_android_root': '6161449831031118974',
    'category_pc': '5350554349074391003',
    'grid_id': '5474625972751837256',
    'name': '5215399540814781035',
    'account_level': '6129584162992034014',
    'regular_user': '5904630315946611415',
    'wallet': '6210859306602995217',
    'current_balance': '5316711376876485361',
    'global_stats': '6161437856662298090',
    'total_orders': '6160968017304888311',
    'total_spent': '5197503331215361533',
    'joined_grid': '5433614043006903194',
    'info_icon': '6037421444789440735',
    'check_icon': '6161241250239356403',
    'checkbox_icon': '6161437856662298090',
    'shield_icon': '6086672466132865380',
    'money_icon': '5890848474563352982',
    'redeem_icon': '5377624166436445368',
    'wallet_left': '6210859306602995217',
    'wallet_right': '5305699699204837855',
    'point_down': '6161302621027049305',
}

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("bot_activity.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()

def fmt_curr(amount: float) -> str:
    return f"₹{amount:,.2f}"

def safe_float(val, default=0.0):
    """Safely convert a value to float, return default if fails."""
    if val is None or val == "":
        return default
    try:
        number = float(val)
        return number if math.isfinite(number) else default
    except (ValueError, TypeError, OverflowError):
        return default

# ==============================================================================
# PostgreSQL connection compatibility layer
# ==============================================================================
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

class PgCursor:
    def __init__(self, raw):
        self.raw = raw
        self.lastrowid = None

    @property
    def rowcount(self):
        return self.raw.rowcount

    def execute(self, query, params=None):
        sql = str(query).strip()
        if sql.upper().startswith("PRAGMA "):
            return self
        sql = re.sub(r"^BEGIN\s+IMMEDIATE$", "BEGIN", sql, flags=re.I)
        sql = re.sub(r"^INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
        ignore = bool(re.match(r"^INSERT\s+OR\s+IGNORE\s+INTO", str(query).strip(), flags=re.I))
        replace = bool(re.match(r"^INSERT\s+OR\s+REPLACE\s+INTO", str(query).strip(), flags=re.I))
        if replace:
            sql = re.sub(r"^INSERT\s+OR\s+REPLACE\s+INTO", "INSERT INTO", sql, flags=re.I)
        # SQLite-style positional parameters -> psycopg2 placeholders.
        sql = sql.replace("?", "%s")
        if ignore and "ON CONFLICT" not in sql.upper():
            sql += " ON CONFLICT DO NOTHING"
        if replace:
            m = re.search(r"INSERT\s+INTO\s+(\w+)\s*\(([^)]+)\)", sql, flags=re.I)
            if not m:
                raise ValueError("Could not translate INSERT OR REPLACE statement")
            table = m.group(1).lower()
            cols = [c.strip().strip('"`') for c in m.group(2).split(',')]
            conflict = {"settings":"key", "coupons":"code"}.get(table)
            if not conflict:
                raise ValueError(f"No PostgreSQL conflict key configured for {table}")
            updates = [c for c in cols if c.lower() != conflict]
            if updates:
                sql += f" ON CONFLICT ({conflict}) DO UPDATE SET " + ", ".join(f"{c}=EXCLUDED.{c}" for c in updates)
            else:
                sql += f" ON CONFLICT ({conflict}) DO NOTHING"
        # Preserve sqlite lastrowid for the one legacy caller that needs it.
        insert_match = re.match(r"INSERT\s+INTO\s+(\w+)", sql, flags=re.I)
        if insert_match and insert_match.group(1).lower() in {"products"} and "RETURNING" not in sql.upper():
            sql += " RETURNING id"
            self.raw.execute(sql, params or ())
            row = self.raw.fetchone()
            self.lastrowid = row[0] if row else None
            return self
        self.raw.execute(sql, params or ())
        return self

    def fetchone(self):
        return self.raw.fetchone()

    def fetchall(self):
        return self.raw.fetchall()

class PgConnection:
    def __init__(self, dsn):
        if not dsn:
            raise RuntimeError("DATABASE_URL is missing. Add Railway PostgreSQL DATABASE_URL to service variables.")
        self.raw = psycopg2.connect(dsn, connect_timeout=15)
        self.raw.autocommit = False

    def cursor(self):
        return PgCursor(self.raw.cursor())

    def execute(self, query, params=None):
        cur = self.cursor()
        cur.execute(query, params)
        return cur

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False

def pg_connect(*args, **kwargs):
    return PgConnection(DATABASE_URL)

# ==============================================================================
# 2. DATABASE FUNCTIONS
# ==============================================================================
def db_query(query: str, params: tuple = (), fetchone: bool = False, fetchall: bool = False, commit: bool = True) -> Any:
    conn = None
    try:
        conn = pg_connect()
        c = conn.cursor()
        c.execute(query, params)
        if fetchone:
            res = c.fetchone()
        elif fetchall:
            res = c.fetchall()
        else:
            res = None
        if commit: conn.commit()
        return res
    except Exception as e:
        logger.error(f"DB Error: {e} | Query: {query} | Params omitted for safety")
        if commit and conn:
            conn.rollback()
        return None
    finally:
        if conn:
            conn.close()

def get_setting(key: str, default: str = "") -> str:
    val = db_query("SELECT value FROM settings WHERE key=?", (key,), fetchone=True)
    stored = str(val[0]).strip() if val and val[0] is not None else ""
    # Existing databases may contain the original setup placeholders. Treat
    # those as unset so environment-provided credentials can take effect.
    placeholders = {
        "PAYMENT_GATEWAY_API_TOKEN", "YOUR_BOT_TOKEN",
        "YOUR_ADMINSHOPS_API_TOKEN",
    }
    if not stored or stored in placeholders:
        return default
    return stored

def get_famgateway_token() -> str:
    """Prefer the dedicated Railway env var; retain DB setting for backwards compatibility."""
    return (os.getenv("FAMGATEWAY_API_KEY", "").strip() or get_setting("devendra_token", DEVENDRA_API_TOKEN).strip())


def set_setting(key: str, value: str) -> None:
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

def log_activity(user_id: int, action: str, details: str = "") -> None:
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db_query(
            "INSERT INTO activity_logs (user_id, action, details, timestamp) VALUES (?, ?, ?, ?)",
            (user_id, action, details, timestamp)
        )
    except Exception as e:
        logger.error(f"Failed to log activity: {e}")

def get_emoji(slot: str, default_id: str = None) -> str:
    """Return ordinary Unicode emoji; no Telegram Premium/custom-emoji dependency."""
    standard = {
        "store_title": "✨", "product_store": "🛍️", "profile": "👤",
        "add_balance": "💰", "history": "🧾", "tutorial": "📚",
        "support": "🛟", "telegram": "✈️", "whatsapp": "📱",
        "upi": "💳", "binance": "🟡", "info_icon": "ℹ️",
        "check_icon": "✅", "checkbox_icon": "☑️", "shield_icon": "🛡️",
        "money_icon": "💵", "redeem_icon": "🎟️", "wallet_left": "👛",
        "wallet_right": "👛", "point_down": "👇", "reseller": "👑",
        "vip": "🌟", "regular_user": "👤", "grid_id": "🆔",
        "name": "📛", "account_level": "⭐", "global_stats": "📊",
        "total_orders": "📦", "total_spent": "💸", "joined_grid": "📅",
    }
    return standard.get(slot, "✨")


def get_emoji_icon(slot: str, default_id: str = None):
    """Custom emoji IDs are intentionally disabled for non-Premium compatibility."""
    return None

# ==============================================================================
# 3. STRING RESOURCES – using placeholders for premium emojis
# ==============================================================================
UI_TEXTS = {
    "start_menu": (
        "{store_title}<b>DEVENDRA 𝐏𝐀𝐍𝐄𝐋 𝐒𝐓𝐎𝐑𝐄</b>{store_title}\n\n"
        "{product_store} 𝐏𝐫𝐨𝐝𝐮𝐜𝐭 𝐒𝐭𝐨𝐫𝐞  : 𝗮𝗹𝗹 𝗸𝗲𝘆𝘀 𝗣𝘂𝗿𝗰𝗵𝗮𝘀𝗲  & 𝗶𝗻𝘀𝘁𝗮𝗻𝘁𝗹𝘆 𝗱𝗲𝗹𝗶𝘃𝗲𝗿𝘆\n"
        "{profile} 𝗠𝘆 𝗽𝗿𝗼𝗳𝗶𝗹𝗲 : 𝗰𝗵𝗲𝗰𝗸 𝘆𝗼𝘂𝗿 𝗮𝗰𝗰𝗼𝘂𝗻𝘁 𝗶𝗻𝗳𝗼𝗿𝗺𝗮𝘁𝗶𝗼𝗻\n"
        "{add_balance} 𝗔𝗱𝗱 𝗯𝗮𝗹𝗮𝗻𝗰𝗲 : 𝗱𝗲𝗽𝗼𝘀𝗶𝘁𝗲 𝗯𝗮𝗹𝗮𝗻𝗰𝗲 & 𝘀𝗲𝗰𝘂𝗿𝗲 𝘀𝗲𝗿𝘃𝗶𝗰𝗲\n"
        "{history} 𝗔𝗹𝗹 𝗵𝗶𝘀𝘁𝗼𝗿𝘆 : 𝗰𝗵𝗲𝗰𝗸 𝗮𝗹𝗹 𝗽𝘂𝗿𝗰𝗵𝗮𝘀𝗲 𝗵𝗶𝘀𝘁𝗼𝗿𝘆\n"
        "{tutorial} 𝗧𝘂𝘁𝗼𝗿𝗶𝗮𝗹 : 𝘃𝗶𝗲𝘄 𝘁𝘂𝘁𝗼𝗿𝗶𝗮𝗹 & 𝘄𝗼𝗿𝗸 𝘁𝗵𝗶𝘀 𝗯𝗼𝘁\n"
        "{support} 𝗦𝘂𝗽𝗽𝗼𝗿𝘁 : 𝗯𝗼𝘁 𝗽𝗿𝗼𝗯𝗹𝗲𝗺 𝘀𝗼𝗹𝘃𝗲𝗱 𝗳𝗼𝗿 𝘀𝘂𝗽𝗽𝗼𝗿𝘁 𝗮𝗱𝗺𝗶𝗻\n"
    ),
    "vip_menu": (
        "🌟 <b><u>VIP MEMBERSHIP CLUB</u></b> 🌟\n\n"
        "Unlock premium benefits and permanent discounts!\n\n"
        "💎 <b>VIP Benefits:</b>\n"
        "• Flat 15% off on ALL products (Stacks with Reseller!)\n"
        "• Priority Support\n"
        "• Exclusive VIP-only giveaways\n\n"
        "💳 <b>VIP Price:</b> ₹299.00 (Lifetime)\n"
        "👤 <b>Your Status:</b> {vip_status}"
    ),
    "add_balance_menu": (
        "{add_balance} <b>ADD BALANCE</b> {info_icon}\n\n"
        "{info_icon} Select your preferred payment method. {check_icon}\n\n"
        "┣ {upi} UPI — Fast Indian payments {checkbox_icon}\n"
        ""
        "{shield_icon} Payments are verified securely. {check_icon}"
    )
}

def get_ui_text(key: str, **kwargs) -> str:
    val = db_query("SELECT value FROM settings WHERE key=?", (f"ui_{key}",), fetchone=True)
    template = val[0] if val and val[0] else UI_TEXTS.get(key, "")
    # Mathematical bold/italic Unicode alphabets are not consistently rendered by Telegram clients.
    template = unicodedata.normalize("NFKD", template).replace("\\n", "\n")

    emoji_map = {
        '{store_title}': get_emoji('store_title'),
        '{product_store}': get_emoji('product_store'),
        '{profile}': get_emoji('profile'),
        '{add_balance}': get_emoji('add_balance'),
        '{history}': get_emoji('history'),
        '{tutorial}': get_emoji('tutorial'),
        '{support}': get_emoji('support'),
        '{telegram}': get_emoji('telegram'),
        '{whatsapp}': get_emoji('whatsapp'),
        '{upi}': get_emoji('upi'),
        '{binance}': get_emoji('binance'),
        '{info_icon}': get_emoji('info_icon'),
        '{check_icon}': get_emoji('check_icon'),
        '{checkbox_icon}': get_emoji('checkbox_icon'),
        '{shield_icon}': get_emoji('shield_icon'),
        '{money_icon}': get_emoji('money_icon'),
        '{redeem_icon}': get_emoji('redeem_icon'),
        '{wallet_left}': get_emoji('wallet_left'),
        '{wallet_right}': get_emoji('wallet_right'),
        '{point_down}': get_emoji('point_down'),
    }
    for placeholder, emoji_tag in emoji_map.items():
        template = template.replace(placeholder, emoji_tag)

    if kwargs:
        try:
            return template.format(**kwargs)
        except KeyError as e:
            logger.warning(f"Missing formatting key for template {key}: {e}")
    return template

# ==============================================================================
# 4. DATABASE INITIALISATION & MIGRATION
# ==============================================================================
def init_db() -> None:
    conn = pg_connect()
    c = conn.cursor()
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id BIGINT PRIMARY KEY, 
            phone TEXT, 
            first_name TEXT, 
            username TEXT,
            balance REAL DEFAULT 0.0, 
            account_type TEXT DEFAULT 'Regular', 
            orders_count INTEGER DEFAULT 0, 
            spent REAL DEFAULT 0.0, 
            last_spin TEXT, 
            joined_date TEXT,
            is_reseller INTEGER DEFAULT 0,
            reseller_since TEXT,
            total_saved REAL DEFAULT 0.0,
            is_banned INTEGER DEFAULT 0,
            warnings INTEGER DEFAULT 0,
            is_vip INTEGER DEFAULT 0,
            vip_since TEXT
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS products (
            id BIGSERIAL PRIMARY KEY, 
            category TEXT, 
            panel_name TEXT DEFAULT '',
            name TEXT, 
            price_inr REAL, 
            reseller_price REAL DEFAULT 0.0,
            stock INTEGER, 
            apk_link TEXT, 
            validity TEXT DEFAULT 'Lifetime', 
            device_limit TEXT DEFAULT '1 Device',
            is_active INTEGER DEFAULT 1
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS categories (
            id BIGSERIAL PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            created_at BIGINT DEFAULT 0
        )
    ''')
    c.execute("INSERT INTO categories (name, created_at) SELECT DISTINCT category, 0 FROM products WHERE category IS NOT NULL AND TRIM(category)<>'' ON CONFLICT DO NOTHING")

    # Parent product groups mirror Panel Army's Category -> Panel Name -> Packages structure.
    c.execute("""
        CREATE TABLE IF NOT EXISTS product_groups (
            id BIGSERIAL PRIMARY KEY,
            category TEXT NOT NULL,
            name TEXT NOT NULL,
            is_active INTEGER DEFAULT 1,
            created_at BIGINT DEFAULT 0,
            UNIQUE(category, name)
        )
    """)
    c.execute("""
        INSERT INTO product_groups (category, name, is_active, created_at)
        SELECT DISTINCT category, panel_name, 1, 0 FROM products
        WHERE category IS NOT NULL AND TRIM(category)<>'' AND panel_name IS NOT NULL AND TRIM(panel_name)<>''
        ON CONFLICT (category, name) DO NOTHING
    """)

    c.execute('''
        CREATE TABLE IF NOT EXISTS product_keys (
            id BIGSERIAL PRIMARY KEY, 
            product_id INTEGER, 
            key_text TEXT, 
            is_used INTEGER DEFAULT 0
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS orders (
            id BIGSERIAL PRIMARY KEY, 
            user_id BIGINT, 
            product_name TEXT, 
            price_paid REAL, 
            delivered_key TEXT, 
            purchase_date TEXT,
            source TEXT DEFAULT 'LOCAL',
            api_order_id TEXT DEFAULT ''
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS tickets (
            id BIGSERIAL PRIMARY KEY, 
            user_id BIGINT, 
            message TEXT, 
            status TEXT DEFAULT 'Open',
            created_at TEXT
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, 
            value TEXT
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS coupons (
            code TEXT PRIMARY KEY, 
            amount REAL, 
            uses_left INTEGER
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS redeemed (
            user_id BIGINT, 
            code TEXT
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            order_id TEXT PRIMARY KEY, 
            user_id BIGINT, 
            amount_inr REAL, 
            status TEXT, 
            timestamp INTEGER,
            qr_url TEXT,
            upi_id TEXT,
            expires_at INTEGER
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS product_payment_orders (
            order_id TEXT PRIMARY KEY,
            user_id BIGINT NOT NULL,
            product_id BIGINT NOT NULL,
            product_name TEXT,
            amount_inr REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            gateway_order_id TEXT,
            qr_url TEXT,
            upi_intent TEXT,
            created_at BIGINT NOT NULL,
            expires_at BIGINT NOT NULL,
            android_id TEXT DEFAULT '',
            delivered_key TEXT DEFAULT '',
            refund_amount REAL DEFAULT 0,
            updated_at BIGINT
        )
    ''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_product_payments_user_status ON product_payment_orders(user_id, status, created_at DESC)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_product_payments_status_expiry ON product_payment_orders(status, expires_at)")

    # Durable idempotency ledger: one AdminShops generation attempt per purchase order.
    c.execute('''
        CREATE TABLE IF NOT EXISTS wallet_purchase_orders (
            order_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, product_id BIGINT NOT NULL,
            amount_inr REAL NOT NULL, status TEXT NOT NULL DEFAULT 'processing',
            idempotency_key TEXT NOT NULL UNIQUE, api_order_id TEXT DEFAULT '',
            delivered_key TEXT DEFAULT '', savings REAL DEFAULT 0, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL
        )
    ''')
    c.execute("ALTER TABLE wallet_purchase_orders ADD COLUMN IF NOT EXISTS savings REAL DEFAULT 0")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_wallet_purchase_active_user_product ON wallet_purchase_orders(user_id, product_id) WHERE status='processing'")
    c.execute("ALTER TABLE product_payment_orders ADD COLUMN IF NOT EXISTS fulfillment_status TEXT DEFAULT 'pending'")
    c.execute("ALTER TABLE product_payment_orders ADD COLUMN IF NOT EXISTS fulfillment_idempotency_key TEXT DEFAULT ''")
    c.execute("ALTER TABLE product_payment_orders ADD COLUMN IF NOT EXISTS api_order_id TEXT DEFAULT ''")
    c.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_order_id TEXT")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_payment_order_id ON orders(payment_order_id) WHERE payment_order_id IS NOT NULL")

    c.execute('''
        CREATE TABLE IF NOT EXISTS crypto_txns (
            txid TEXT PRIMARY KEY, 
            user_id BIGINT, 
            amount_usdt REAL, 
            timestamp INTEGER
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS spin_rewards (
            id BIGSERIAL PRIMARY KEY, 
            amount REAL
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS activity_logs (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT,
            action TEXT,
            details TEXT,
            timestamp TEXT
        )
    ''')

    # Compatibility repair for databases created by older Devendra builds.
    # Some earlier schemas used users.id instead of users.user_id. Preserve
    # the existing primary key/data by renaming the column before migrations.
    c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='users'")
    users_columns = {row[0] for row in c.fetchall()}
    if 'user_id' not in users_columns and 'id' in users_columns:
        c.execute("ALTER TABLE users RENAME COLUMN id TO user_id")
        users_columns.remove('id')
        users_columns.add('user_id')
    elif 'user_id' not in users_columns:
        c.execute("ALTER TABLE users ADD COLUMN user_id BIGINT")
        # If a legacy identifier exists under another common name, retain it.
        if 'telegram_id' in users_columns:
            c.execute("UPDATE users SET user_id=telegram_id WHERE user_id IS NULL")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_user_id_compat ON users(user_id)")
        users_columns.add('user_id')

    # Widen identifier columns only when the column exists in this database.
    # This avoids crashing startup against older/partially migrated schemas.
    for table_name, column_name in (
        ('users', 'user_id'), ('product_keys', 'product_id'), ('orders', 'user_id'),
        ('tickets', 'user_id'), ('redeemed', 'user_id'), ('transactions', 'user_id'),
        ('crypto_txns', 'user_id'), ('activity_logs', 'user_id')
    ):
        c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=%s AND column_name=%s", (table_name, column_name))
        if c.fetchone():
            c.execute(f'ALTER TABLE "{table_name}" ALTER COLUMN "{column_name}" TYPE BIGINT')

    migrations = [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_vip INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS vip_since TEXT",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS is_active INTEGER DEFAULT 1",
        "ALTER TABLE tickets ADD COLUMN IF NOT EXISTS created_at TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_banned INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS warnings INTEGER DEFAULT 0",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS panel_name TEXT DEFAULT ''",
        "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS qr_url TEXT",
        "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS upi_id TEXT",
        "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS expires_at INTEGER",
        # --- 2-Tier Fulfillment migrations ---
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS product_pid TEXT DEFAULT ''",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS duration_string TEXT DEFAULT ''",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS key_type TEXT DEFAULT 'V2'",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS source TEXT DEFAULT 'LOCAL'",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS api_order_id TEXT DEFAULT ''"
    ]
    for mig in migrations:
        c.execute(mig)
    

    default_settings = [
        ('reseller_system_status', 'OFF'),
        ('bot_status', 'ON'),
        ('how_to_video', 'None'),
        ('devendra_token', DEVENDRA_API_TOKEN),
        ('binance_api', ''),
        ('binance_secret', ''),
        ('binance_address', ''),
        ('vip_status', 'OFF'),
        ('reseller_setup_fee', '200.0'),
        ('reseller_min_balance', '500.0'),
        ('migration_done', '0'),
        ('support_telegram', 'https://t.me/YourSupport'),
        ('support_whatsapp', 'https://wa.me/YourNumber'),
        ('ui_start_menu', UI_TEXTS['start_menu']),
        ('ui_vip_menu', UI_TEXTS['vip_menu']),
        ('ui_add_balance_menu', UI_TEXTS['add_balance_menu']),
        ('adminshops_api_token', ADMINSHOPS_API_TOKEN),
        ('adminshops_api_status', 'ON'),
    ]
    for slot, emoji_id in DEFAULT_EMOJIS.items():
        default_settings.append((f"emoji_{slot}", emoji_id))
    
    for key, val in default_settings:
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, val))

    # PostgreSQL guard: prevent the same user redeeming a coupon more than once.
    c.execute("DELETE FROM redeemed a USING redeemed b WHERE a.ctid < b.ctid AND a.user_id=b.user_id AND a.code=b.code")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_redeemed_user_code ON redeemed(user_id, code)")

    conn.commit()
    conn.close()


    # Removed feature settings are intentionally ignored by the UI.
    # Their old database values may remain, but no button or handler exposes them.

def migrate_categories() -> None:
    done = get_setting("migration_done", "0")
    
    # ALWAYS force update emojis and UI texts regardless of migration status
    logger.info("Forcing emoji and UI text updates...")
    
    # Remove legacy Ludo Spin / Download Files settings from existing databases
    db_query("DELETE FROM settings WHERE key IN ('emoji_ludo_spin', 'emoji_download', 'ui_download_files', 'ui_lucky_dice_result', 'all_files_link', 'spin_status', 'daily_spin_limit', 'emoji_referral')")

    # Update all emoji settings
    for slot, emoji_id in DEFAULT_EMOJIS.items():
        set_setting(f"emoji_{slot}", emoji_id)
    
    # Force update UI texts
    set_setting("ui_start_menu", UI_TEXTS['start_menu'])
    set_setting("ui_add_balance_menu", UI_TEXTS['add_balance_menu'])
    set_setting("ui_vip_menu", UI_TEXTS['vip_menu'])
    logger.info("UI texts and emojis updated with new placeholders and IDs.")
    
    # Fix any corrupted price columns (one-time cleanup)
    conn = pg_connect()
    c = conn.cursor()
    products = c.execute("SELECT id, price_inr, reseller_price FROM products").fetchall()
    for prod in products:
        pid = prod[0]
        for col in ['price_inr', 'reseller_price']:
            val = prod[1] if col == 'price_inr' else prod[2]
            if val is None or val == "":
                new_val = 0.0
            else:
                try:
                    new_val = float(val)
                except (ValueError, TypeError):
                    new_val = 0.0
            c.execute(f"UPDATE products SET {col}=? WHERE id=?", (new_val, pid))
    conn.commit()
    conn.close()
    logger.info("Fixed any non-numeric price columns.")
    
    if done == "1":
        return
    
    logger.info("Running category migration...")
    
    mapping = {
        "android non root panel": "ANDROID NON ROOT PANEL",
        "android root panel": "ANDROID ROOT PANEL",
        "pc panel": "PC PANEL",
    }
    for old, new in mapping.items():
        db_query("UPDATE products SET category = ? WHERE LOWER(category) = ?", (new, old))
    
    db_query("UPDATE products SET category = 'ANDROID NON ROOT PANEL' WHERE LOWER(category) NOT IN (?, ?, ?)",
             ("android non root panel", "android root panel", "pc panel"))
    
    set_setting("migration_done", "1")
    logger.info("Category migration complete.")

# ==============================================================================
# 5. MIDDLEWARES & SECURITY
# ==============================================================================
async def hacker_loading(message: Message, text: str = "Decrypting Data") -> Message:
    msg = await message.answer(f"⚡ {text}\n[□□□] 0%")
    await asyncio.sleep(0.3)
    await msg.edit_text(f"⚡ {text}\n[■□□] 33%", parse_mode='HTML')
    await asyncio.sleep(0.3)
    await msg.edit_text(f"⚡ {text}\n[■■□] 66%", parse_mode='HTML')
    await asyncio.sleep(0.3)
    await msg.edit_text(f"⚡ {text}\n[■■■] 100%", parse_mode='HTML')
    return msg

class GlobalSecurityMiddleware(BaseMiddleware):
    def __init__(self):
        super().__init__()
        self.last_action_times = {}

    async def __call__(self, handler, event, data):
        user_id = event.from_user.id
        now = time.time()
        if user_id in self.last_action_times:
            if now - self.last_action_times[user_id] < 0.3:
                return
        self.last_action_times[user_id] = now

        if user_id != ADMIN_ID:
            user_info = db_query("SELECT is_banned FROM users WHERE user_id=?", (user_id,), fetchone=True)
            if user_info and user_info[0] == 1:
                msg = "🚫 <b>ACCESS DENIED</b>\nYou have been banned from using this bot.\nContact support if you think this is a mistake."
                if isinstance(event, Message): await event.answer(msg)
                elif isinstance(event, CallbackQuery): await event.answer(msg, show_alert=True)
                return
                
            status_check = db_query("SELECT value FROM settings WHERE key='bot_status'", fetchone=True)
            status = status_check[0] if status_check else 'ON'
            if status == 'OFF':
                msg = "⚠️ <b>Store Maintenance</b>\n\nThe store is currently offline for updates. Please check back later!"
                if isinstance(event, Message): await event.answer(msg)
                elif isinstance(event, CallbackQuery): await event.answer("⚠️ Bot is currently OFF for Maintenance.", show_alert=True)
                return
                
        return await handler(event, data)

dp.message.middleware(GlobalSecurityMiddleware())
dp.callback_query.middleware(GlobalSecurityMiddleware())

# ==============================================================================
# 6. FSM STATES
# ==============================================================================
class UserStates(StatesGroup):
    wait_for_ticket = State()
    wait_for_redeem = State()
    wait_for_crypto_txid = State()
    custom_amount_input = State()
    wait_for_android_id = State()   # V1 / Device-Lock products

class AdminStates(StatesGroup):
    add_prod_category = State()
    add_category_name = State()
    add_prod_panel_name = State()
    add_prod_name = State()
    add_prod_validity = State()
    add_prod_device_limit = State()
    add_prod_price = State()
    add_prod_reseller_price = State()
    add_prod_apk = State()
    add_prod_pid = State()
    add_prod_duration = State()
    add_prod_key_type = State()
    bulk_prod_category = State()
    bulk_prod_rows = State()
    rename_product_group = State()
    create_product_group = State()
    edit_plan_value = State()
    
    edit_prod_field = State()
    wait_for_new_value = State()
    
    broadcast_msg = State()
    add_coupon_code = State()
    add_coupon_amount = State()
    add_coupon_uses = State()
    
    # Payment Gateway (DEVENDRA) state
    wait_for_devendra_token = State()
    
    # Binance states
    wait_for_binance_api = State()
    wait_for_binance_secret = State()
    wait_for_binance_address = State()
    
    ticket_reply_msg = State()
    reseller_manage_id = State()
    manage_target_user = State()
    wait_for_add_money = State()
    wait_for_minus_money = State()
    wait_for_warning = State()
    
    wait_for_howto_video = State()
    
    edit_ui_text = State()
    edit_reseller_price = State()
    wait_for_reseller_setup_fee = State()
    wait_for_reseller_min_balance = State()
    confirm_ban = State()
    
    wait_for_support_telegram = State()
    wait_for_support_whatsapp = State()
    wait_for_category_emoji = State()
    wait_for_panel_emoji_id = State()
    wait_for_emoji_slot = State()

    # Reseller API settings
    wait_for_adminshops_token = State()

# ==============================================================================
# 7. KEYBOARDS
# ==============================================================================
def get_category_emoji(category: str) -> str:
    slot_map = {
        "ANDROID NON ROOT PANEL": "category_android_non_root",
        "ANDROID ROOT PANEL": "category_android_root",
        "PC PANEL": "category_pc",
    }
    slot = slot_map.get(category)
    if slot:
        return get_emoji_icon(slot, DEFAULT_EMOJIS.get(slot, ""))
    return ""

def get_panel_emoji(panel_name: str) -> str:
    stored = get_setting(f"panel_emoji_{panel_name}", "")
    if stored and stored.isdigit():
        return stored
    return get_emoji_icon("product_store")

def contact_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Verify Contact", request_contact=True)]], 
        resize_keyboard=True, 
        one_time_keyboard=True
    )

def main_menu_kb(user_id: Optional[int] = None) -> InlineKeyboardMarkup:
    status_check = db_query("SELECT value FROM settings WHERE key='reseller_system_status'", fetchone=True)
    sys_status = status_check[0] if status_check else 'ON'
    vip_sys_check = db_query("SELECT value FROM settings WHERE key='vip_status'", fetchone=True)
    vip_system = vip_sys_check[0] if vip_sys_check else 'OFF'
    
    is_reseller = False
    if user_id:
        user_check = db_query("SELECT is_reseller FROM users WHERE user_id=?", (user_id,), fetchone=True)
        if user_check:
            is_reseller = bool(user_check[0])

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    
    kb.inline_keyboard.append([
        InlineKeyboardButton(
            text="Product Store", callback_data="menu_shop",
            icon_custom_emoji_id=get_emoji_icon("product_store"),
            style="danger"
        )
    ])
    kb.inline_keyboard.append([
        InlineKeyboardButton(
            text="My Profile", callback_data="menu_profile",
            icon_custom_emoji_id=get_emoji_icon("profile"),
            style="primary"
        ),
        InlineKeyboardButton(
            text="Add Balance", callback_data="menu_add_balance",
            icon_custom_emoji_id=get_emoji_icon("add_balance"),
            style="primary"
        )
    ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="🧾 Transaction History", callback_data="my_transactions_0", style="primary"), InlineKeyboardButton(text="⏳ Pending Orders", callback_data="my_pending_orders", style="primary")])
    kb.inline_keyboard.append([
        InlineKeyboardButton(
            text="Tutorials", callback_data="menu_how_to",
            icon_custom_emoji_id=get_emoji_icon("tutorial"),
            style="success"
        ),
        InlineKeyboardButton(
            text="Support", callback_data="menu_support",
            icon_custom_emoji_id=get_emoji_icon("support"),
            style="danger"
        )
    ])
    
    extras_row = []
    if sys_status == 'ON' or is_reseller:
        extras_row.append(InlineKeyboardButton(
            text="Reseller Panel", callback_data="menu_reseller_dash",
            icon_custom_emoji_id=get_emoji_icon("reseller"),
            style="primary"
        ))
    if vip_system == 'ON':
        extras_row.append(InlineKeyboardButton(
            text="VIP Club", callback_data="menu_vip_dash",
            style="danger"
        ))
    if extras_row:
        kb.inline_keyboard.append(extras_row)
        
    return kb

def back_kb(callback: str = "back_main") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text="BACK", callback_data=callback,
                icon_custom_emoji_id=get_emoji_icon("back"),
                style="danger"
            )
        ]]
    )

def admin_kb() -> InlineKeyboardMarkup:
    """Minimal admin home: only the management tools requested for Devendra."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 User Management", callback_data="admin_user_control_start", style="primary")],
        [InlineKeyboardButton(text="💳 Transactions", callback_data="admin_transactions_0", style="primary"),
         InlineKeyboardButton(text="🧾 Pending Orders", callback_data="admin_pending_orders_0", style="primary")],
        [InlineKeyboardButton(text="➕ Add Product", callback_data="admin_add_prod", style="success")],
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="admin_broadcast_btn", style="primary")],
        [InlineKeyboardButton(text="👑 Reseller Management", callback_data="admin_reseller_menu", style="primary")],
    ])

def admin_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="Back to Admin", callback_data="admin_panel_back",
            icon_custom_emoji_id=get_emoji_icon("back"),
            style="danger"
        )
    ]])

# ==============================================================================
# 8. NOTIFICATIONS
# ==============================================================================
async def send_advanced_notification(user_id: int, notif_type: str, amount: float, product: str = None, key: str = None, gateway: str = "DEVENDRA") -> None:
    user_info = db_query("SELECT first_name, phone, username, is_reseller, is_vip FROM users WHERE user_id=?", (user_id,), fetchone=True)
    
    name = user_info[0] if user_info else "Unknown"
    phone = user_info[1] if user_info and user_info[1] else "Not Provided"
    username = f"@{user_info[2]}" if user_info and user_info[2] else "None"
    
    tags = []
    if user_info and user_info[3]: tags.append("👑 Reseller")
    if user_info and user_info[4]: tags.append("🌟 VIP")
    tag_str = " | ".join(tags) if tags else "👤 Regular"
        
    time_now = datetime.now().strftime("%d-%m-%Y %I:%M %p")
    
    if notif_type == "ORDER":
        title = "🛒 <b>NEW ORDER PROCESSED!</b> 🛒"
        details = (f"📦 <b>Product:</b> {product}\n🔑 <b>Key:</b> <code>{key}</code>\n💰 <b>Amount Paid:</b> ₹{amount:.2f}\n📅 <b>Time:</b> {time_now}")
    else:
        title = "💰 <b>NEW WALLET DEPOSIT!</b> 💰"
        details = (f"💵 <b>Amount Added:</b> ₹{amount:.2f}\n🧾 <b>Gateway:</b> {gateway}\n🆔 <b>Reference:</b> <code>{product}</code>\n📅 <b>Time:</b> {time_now}")

    msg = f"{title}\n━━━━━━━━━━━━━━━━━━\n👤 <b>Name:</b> {name}\n🆔 <b>User ID:</b> <code>{user_id}</code>\n📱 <b>Phone:</b> {phone}\n🔗 <b>Username:</b> {username}\n🏷 <b>Status:</b> {tag_str}\n━━━━━━━━━━━━━━━━━━\n{details}"
    try: 
        await bot.send_message(ADMIN_ID, msg, parse_mode='HTML')
    except Exception as e: 
        logger.error(f"Failed to send admin notification: {e}")

# ==============================================================================
# 8B. ADMINSHOPS API-ONLY FULFILLMENT ENGINE
#     Local key vault is never used for new purchases.
# ==============================================================================
def get_adminshops_config() -> Dict[str, str]:
    """AdminShops API configuration; token can be supplied through Railway env or admin settings."""
    token = get_setting("adminshops_api_token", ADMINSHOPS_API_TOKEN).strip()
    status = get_setting("adminshops_api_status", "ON").upper()
    return {"base_url": ADMINSHOPS_API_BASE.rstrip("/"), "token": token, "status": status}


def is_reseller_api_enabled() -> bool:
    return get_adminshops_config().get("status", "ON") == "ON"


def product_api_ready(product_pid: Optional[str], duration_string: Optional[str] = None) -> bool:
    """AdminShops requires only its catalog product_id; duration is informational."""
    if not is_reseller_api_enabled():
        return False
    pid = (product_pid or "").strip()
    token = get_adminshops_config().get("token", "").strip()
    token_ready = bool(token and not token.startswith("YOUR_"))
    return bool(token_ready and pid.isdigit() and int(pid) > 0)


async def adminshops_request(method: str, endpoint: str, *, json_data: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = get_adminshops_config()
    token = cfg["token"]
    if not token or token.startswith("YOUR_"):
        return {"ok": False, "error": {"message": "AdminShops API token is not configured."}}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    timeout = aiohttp.ClientTimeout(total=ADMINSHOPS_API_TIMEOUT)
    url = f"{cfg['base_url']}/{endpoint.lstrip('/')}"
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(method.upper(), url, headers=headers, json=json_data, params=params) as resp:
                try:
                    payload = await resp.json(content_type=None)
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                if resp.status >= 400:
                    message = (payload.get("error") or {}).get("message") if isinstance(payload.get("error"), dict) else payload.get("error")
                    return {"ok": False, "ambiguous": endpoint.strip("/") == "generate" and resp.status >= 500,
                            "error": {"message": str(message or f"AdminShops HTTP {resp.status}")}}
                return payload
    except asyncio.TimeoutError:
        logger.warning("AdminShops API request timed out: %s", endpoint)
        return {"ok": False, "ambiguous": endpoint.strip("/") == "generate", "error": {"message": "AdminShops API timed out. The order may have been accepted; reconcile before retrying."}}
    except aiohttp.ClientError as exc:
        logger.warning("AdminShops API connection error on %s: %s", endpoint, type(exc).__name__)
        return {"ok": False, "ambiguous": endpoint.strip("/") == "generate", "error": {"message": "Could not connect to AdminShops API. The order may need reconciliation before retrying."}}
    except Exception:
        logger.exception("Unexpected AdminShops API error on %s", endpoint)
        return {"ok": False, "error": {"message": "Unexpected AdminShops API error."}}


async def adminshops_get_balance() -> Dict[str, Any]:
    return await adminshops_request("GET", "balance")


async def adminshops_get_catalog() -> Dict[str, Any]:
    return await adminshops_request("GET", "catalog")


async def adminshops_get_glory(guild_id: Optional[str] = None) -> Dict[str, Any]:
    params = {"guild_id": guild_id} if guild_id else None
    return await adminshops_request("GET", "glory", params=params)

def refund_balance(user_id: int, amount: float, savings: float = 0.0) -> None:
    """Reverse a charge: restore balance and undo spent/orders/saved counters."""
    if amount <= 0:
        return
    db_query(
        "UPDATE users SET balance = balance + ?, "
        "spent = GREATEST(spent - ?, 0), "
        "total_saved = GREATEST(total_saved - ?, 0), "
        "orders_count = GREATEST(orders_count - 1, 0) WHERE user_id=?",
        (amount, amount, savings, user_id)
    )
    log_activity(user_id, "BALANCE_REFUNDED", f"Refunded {amount}")


def _extract_api_keys(data: Any) -> List[str]:
    """Robustly pull a list of key strings out of an API JSON response."""
    if isinstance(data, list):
        data = {"keys": data}
    if not isinstance(data, dict):
        return []
    candidates = [data.get("keys")]
    for wrapper in ("data", "result", "response"):
        node = data.get(wrapper)
        if isinstance(node, dict):
            candidates.append(node.get("keys"))
        elif isinstance(node, list):
            candidates.append(node)
    for cand in candidates:
        if isinstance(cand, list) and cand:
            out = []
            for item in cand:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
                elif isinstance(item, dict):
                    for k in ("key", "license", "license_key", "key_text", "value"):
                        if item.get(k):
                            out.append(str(item[k]).strip())
                            break
            if out:
                return out
    return []


async def call_reseller_api(product_pid: str, duration: str, quantity: int,
                            android_id: Optional[str] = None,
                            idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    """Generate AdminShops keys. `product_pid` is the AdminShops catalog product_id."""
    cfg = get_adminshops_config()
    if cfg["status"] != "ON":
        return {"success": False, "keys": [], "error": "AdminShops API is disabled by admin."}
    try:
        api_product_id = int(str(product_pid).strip())
        qty = max(1, int(quantity))
    except (TypeError, ValueError):
        return {"success": False, "keys": [], "error": "Enter a valid AdminShops catalog product_id for this package."}
    if api_product_id <= 0:
        return {"success": False, "keys": [], "error": "Invalid AdminShops product_id."}

    idem = (idempotency_key or f"tg-{uuid.uuid4().hex}").strip()
    payload = {"product_id": api_product_id, "quantity": qty, "idempotency_key": idem}
    result = await adminshops_request("POST", "generate", json_data=payload)
    if result.get("ok") is True:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        raw_keys = data.get("keys", [])
        keys = [str(k).strip() for k in raw_keys if isinstance(k, (str, int)) and str(k).strip()] if isinstance(raw_keys, list) else []
        if len(keys) >= qty:
            launch = data.get("launch") if isinstance(data.get("launch"), dict) else {}
            return {"success": True, "keys": keys[:qty], "error": None,
                    "api_order_id": str(launch.get("id") or data.get("order_id") or idem),
                    "idempotency_key": idem}
        # Some API actions return a launch object instead of keys; that is not a license-key delivery.
        return {"success": False, "keys": [],
                "error": "AdminShops accepted the request but did not return the requested keys. Contact admin before retrying.",
                "ambiguous": True, "api_order_id": str((data.get("launch") or {}).get("id", "")) if isinstance(data.get("launch"), dict) else "",
                "idempotency_key": idem}
    err = result.get("error")
    message = err.get("message") if isinstance(err, dict) else err
    return {"success": False, "keys": [], "error": str(message or "AdminShops key generation failed."),
            "ambiguous": bool(result.get("ambiguous")), "api_order_id": idem if result.get("ambiguous") else "",
            "idempotency_key": idem}


async def fulfill_keys(prod_id: int, quantity: int = 1,
                       android_id: Optional[str] = None,
                       idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    """Generate every purchased key through AdminShops; never read local stock."""
    quantity = max(1, int(quantity))
    prod = db_query(
        "SELECT product_pid, duration_string, key_type FROM products WHERE id=?",
        (prod_id,), fetchone=True
    )
    if not prod:
        return {"success": False, "keys": [], "source": None, "error": "Product not found."}

    product_pid, duration_string, key_type = prod[0] or "", prod[1] or "", (prod[2] or "V2")
    if not product_api_ready(product_pid, duration_string):
        return {"success": False, "keys": [], "source": None,
                "error": "This product has no valid AdminShops PID or the API is disabled."}

    # AdminShops generate accepts product_id, quantity and idempotency_key.
    # Keep the existing android_id argument for call compatibility; it is not sent.
    api_res = await call_reseller_api(
        product_pid, duration_string, quantity,
        idempotency_key=idempotency_key or f"tg-{uuid.uuid4().hex}"
    )
    if api_res.get("success") and len(api_res.get("keys", [])) >= quantity:
        return {"success": True, "keys": api_res["keys"][:quantity],
                "source": "API", "error": None,
                "api_order_id": api_res.get("api_order_id", ""),
                "idempotency_key": api_res.get("idempotency_key", "")}

    return {"success": False, "keys": [], "source": None,
            "error": api_res.get("error") or "AdminShops key generation failed.",
            "ambiguous": bool(api_res.get("ambiguous")),
            "api_order_id": api_res.get("api_order_id", ""),
            "idempotency_key": api_res.get("idempotency_key", "")}


# ==============================================================================
# 9. DEVENDRA PAYMENT FUNCTIONS
# ==============================================================================

async def create_devendra_order(user_id: int, amount: float, order_id: str, mobile: str = "9999999999") -> Dict[str, Any]:
    """Create a FamGateway/FamPay UPI order using the official API."""
    token = get_famgateway_token()
    if not token or token.startswith("PAYMENT_GATEWAY_") or token.startswith("YOUR_"):
        return {"status": "error", "message": "DEVENDRA/FamGateway API key is not configured"}

    payload = {
        "api_key": token,
        "amount": round(float(amount), 2),
        "customer_name": f"Telegram User {user_id}",
        "customer_phone": mobile or "9999999999",
        "custom_id": order_id,
        "webhook_url": (os.getenv("PUBLIC_BASE_URL", "").rstrip("/") + "/famgateway/webhook") if os.getenv("PUBLIC_BASE_URL") else "",
    }

    headers = {
        "X-Api-Key": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "DEVENDRA-Telegram-Bot/1.0",
    }

    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        try:
            async with session.post(DEVENDRA_CREATE_ORDER_URL, json=payload, headers=headers) as resp:
                result = await resp.json(content_type=None)
                if not isinstance(result, dict):
                    return {"status": "error", "message": "Invalid gateway response"}
                if resp.status >= 400:
                    return {"status": "error", "message": result.get("message", f"Gateway HTTP {resp.status}")}
                return result
        except asyncio.TimeoutError:
            logger.error("DEVENDRA create-order request timed out")
            return {"status": "error", "message": "Payment gateway timed out. Please try again."}
        except aiohttp.ClientError as e:
            logger.error(f"DEVENDRA create-order connection error: {e}")
            return {"status": "error", "message": "Could not connect to payment gateway."}
        except Exception as e:
            logger.exception("Unexpected DEVENDRA create-order error")
            return {"status": "error", "message": "Unexpected payment gateway error."}


async def check_devendra_order_status(order_id: str, gateway_order_id: str = None) -> Dict[str, Any]:
    """Authoritatively verify a FamGateway order."""
    token = get_famgateway_token()
    if not token or token.startswith("PAYMENT_GATEWAY_") or token.startswith("YOUR_"):
        return {"status": "error", "message": "DEVENDRA/FamGateway API key is not configured"}

    oid = (gateway_order_id or order_id).strip()
    if not oid:
        return {"status": "error", "message": "Missing gateway order ID"}

    headers = {
        "X-Api-Key": token,
        "Accept": "application/json",
        "User-Agent": "DEVENDRA-Telegram-Bot/1.0",
    }
    params = {"api_key": token, "order_id": oid}
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        try:
            async with session.get(DEVENDRA_CHECK_STATUS_URL, params=params, headers=headers) as resp:
                result = await resp.json(content_type=None)
                if not isinstance(result, dict):
                    return {"status": "error", "message": "Invalid gateway response"}
                if resp.status >= 400:
                    return {"status": "error", "message": result.get("message", f"Gateway HTTP {resp.status}")}
                return result
        except asyncio.TimeoutError:
            return {"status": "error", "message": "Payment verification timed out. Try again shortly."}
        except aiohttp.ClientError as e:
            logger.error(f"DEVENDRA status connection error: {e}")
            return {"status": "error", "message": "Could not connect to payment gateway."}
        except Exception:
            logger.exception("Unexpected DEVENDRA status error")
            return {"status": "error", "message": "Unexpected payment verification error."}


def gateway_order_identity_matches(normalized: Dict[str, Any], expected_gateway_order_id: str, local_order_id: str = "") -> bool:
    """Fail closed unless the provider verification response identifies this exact order."""
    returned = str(normalized.get("order_id") or "").strip()
    expected = str(expected_gateway_order_id or local_order_id or "").strip()
    return bool(returned and expected and returned == expected)


def extract_payment_result(result: Dict[str, Any], fallback_amount: float) -> Dict[str, Any]:
    """Normalize FamGateway verification responses without inventing a paid amount."""
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    legacy = result.get("result") if isinstance(result.get("result"), dict) else {}
    merged = {**legacy, **data}

    status = str(merged.get("status") or result.get("status") or "").strip().lower()
    raw_paid = merged.get("is_paid")
    if isinstance(raw_paid, bool):
        explicit_paid = raw_paid
    elif isinstance(raw_paid, (int, float)):
        explicit_paid = raw_paid == 1
    elif isinstance(raw_paid, str):
        explicit_paid = raw_paid.strip().lower() in {"1", "true", "yes", "paid", "success"}
    else:
        explicit_paid = False
    is_paid = explicit_paid or status in {"success", "paid", "completed"}

    raw_amount = merged.get("amount")
    amount = safe_float(raw_amount, 0.0)
    amount_valid = amount > 0 and raw_amount is not None and str(raw_amount).strip() != ""

    return {
        "status": status,
        "is_paid": is_paid,
        "amount": amount if amount_valid else 0.0,
        "amount_valid": amount_valid,
        "utr": str(merged.get("utr") or "N/A"),
        "transaction_id": str(merged.get("transaction_id") or merged.get("transactionId") or ""),
        "payment_time": str(merged.get("payment_time_ist") or merged.get("payment_time") or merged.get("date") or ""),
        "order_id": str(merged.get("order_id") or merged.get("orderId") or ""),
        "message": str(result.get("message") or merged.get("message") or ""),
    }


def credit_paid_transaction(order_id: str, user_id: int, amount: float) -> bool:
    """Credit exactly once. The conditional UPDATE prevents manual/auto double-crediting."""
    try:
        conn = pg_connect()
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        cur.execute(
            "SELECT amount_inr, status FROM transactions WHERE order_id=? AND user_id=?",
            (order_id, user_id),
        )
        transaction = cur.fetchone()
        if (not transaction or transaction[1] != "pending" or
                abs(float(transaction[0]) - float(amount)) > 0.01 or
                not math.isfinite(float(amount)) or float(amount) <= 0):
            conn.rollback()
            conn.close()
            return False
        cur.execute(
            "UPDATE transactions SET status='paid' WHERE order_id=? AND user_id=? AND status='pending'",
            (order_id, user_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            conn.close()
            return False
        cur.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE user_id=?", (amount, user_id))
        if cur.rowcount != 1:
            conn.rollback()
            conn.close()
            return False
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        logger.exception(f"Atomic payment credit failed for {order_id}: {e}")
        try:
            conn.rollback()
            conn.close()
        except Exception:
            pass
        return False


async def run_payment_verification(user_id: int, order_id: str, reply_target: Any) -> None:
    """Verify and credit a pending payment safely."""
    txn = db_query(
        "SELECT user_id, amount_inr, status, timestamp, qr_url, upi_id, expires_at FROM transactions WHERE order_id=?",
        (order_id,), fetchone=True
    )
    if not txn:
        msg = "❌ Invalid or unknown payment order."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.answer(msg, show_alert=True)
        else:
            await reply_target.answer(msg)
        return

    owner_id, expected_amount, status, _, _, gateway_order_id, expires_at = txn
    if int(owner_id) != int(user_id):
        msg = "❌ This payment order belongs to another account."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.answer(msg, show_alert=True)
        else:
            await reply_target.answer(msg)
        return

    if status == "paid":
        msg = "✅ This payment has already been credited to your wallet."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.answer(msg, show_alert=True)
        else:
            await reply_target.answer(msg)
        return

    if status == "expired":
        msg = "❌ This payment order has expired. Please create a new one."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.answer(msg, show_alert=True)
        else:
            await reply_target.answer(msg)
        return

    if expires_at and time.time() >= float(expires_at):
        db_query("UPDATE transactions SET status='expired' WHERE order_id=? AND status='pending'", (order_id,))
        msg = "⏳ <b>Payment Order Expired</b>\nPlease create a new payment order."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.message.edit_text(msg, reply_markup=back_kb(), parse_mode="HTML")
        else:
            await reply_target.answer(msg, reply_markup=back_kb(), parse_mode="HTML")
        return

    result = await check_devendra_order_status(order_id, gateway_order_id)
    normalized = extract_payment_result(result, expected_amount)

    if normalized["is_paid"]:
        if not gateway_order_identity_matches(normalized, gateway_order_id, order_id):
            logger.error("Gateway order identity mismatch for %s", order_id)
            msg = "⚠️ Payment could not be matched securely to this order. Please contact support."
            if isinstance(reply_target, CallbackQuery): await reply_target.answer(msg, show_alert=True)
            else: await reply_target.answer(msg)
            return
        if not normalized["amount_valid"]:
            logger.error("Gateway marked %s paid but returned no valid settled amount", order_id)
            msg = "⚠️ Payment was reported as successful, but the gateway did not return a valid amount. Please contact support."
            if isinstance(reply_target, CallbackQuery):
                await reply_target.answer(msg, show_alert=True)
            else:
                await reply_target.answer(msg)
            return

        amount_received = normalized["amount"]
        # Never trust a gateway response that says a different amount was paid.
        if abs(amount_received - float(expected_amount)) > 0.01:
            logger.error(f"Amount mismatch for {order_id}: expected={expected_amount}, received={amount_received}")
            msg = "⚠️ Payment detected, but the amount does not match this order. Contact support before creating another payment."
            if isinstance(reply_target, CallbackQuery):
                await reply_target.answer(msg, show_alert=True)
            else:
                await reply_target.answer(msg)
            return

        credited = credit_paid_transaction(order_id, user_id, amount_received)
        if not credited:
            # Another verifier may have credited it milliseconds earlier.
            msg = "✅ Payment already processed successfully."
            if isinstance(reply_target, CallbackQuery):
                await reply_target.answer(msg, show_alert=True)
            else:
                await reply_target.answer(msg)
            return

        utr = normalized["utr"]
        gateway_ref = normalized["transaction_id"] or gateway_order_id or order_id
        payment_time = normalized["payment_time"]
        success_msg = (
            f"🎉 <b>PAYMENT VERIFIED!</b>\n\n"
            f"✅ <b>Credited:</b> {fmt_curr(amount_received)}\n"
            f"🧾 <b>UTR:</b> <code>{utr}</code>\n"
            f"🆔 <b>Order:</b> <code>{gateway_ref}</code>"
            + (f"\n📅 <b>Time:</b> {payment_time}" if payment_time else "")
        )
        if isinstance(reply_target, CallbackQuery):
            await reply_target.message.edit_text(success_msg, reply_markup=back_kb(), parse_mode="HTML")
        else:
            await reply_target.answer(success_msg, reply_markup=back_kb(), parse_mode="HTML")

        await send_advanced_notification(user_id, "DEPOSIT", amount_received, product=str(gateway_ref), gateway="DEVENDRA")
        log_activity(user_id, "DEPOSIT_SUCCESS", f"Amount: {amount_received}, Gateway: DEVENDRA, Order: {order_id}, UTR: {utr}")
        return

    if normalized["status"] in {"pending", "processing"}:
        msg = "⏳ <b>Payment Pending</b>\n\nPayment has not been confirmed yet. After completing the payment, tap <b>Verify Payment</b> again."
        if isinstance(reply_target, CallbackQuery):
            await reply_target.answer(msg, show_alert=True)
        else:
            await reply_target.answer(msg, parse_mode="HTML")
        return

    if normalized["status"] == "expired":
        db_query("UPDATE transactions SET status='expired' WHERE order_id=? AND status='pending'", (order_id,))
        msg = "❌ <b>Payment Session Expired</b>\nPlease create a new payment order."
    else:
        msg = f"⚠️ <b>Verification:</b> {normalized['message'] or 'Payment is not confirmed yet.'}"

    if isinstance(reply_target, CallbackQuery):
        await reply_target.answer(msg, show_alert=True)
    else:
        await reply_target.answer(msg, parse_mode="HTML")


async def auto_verify_task() -> None:
    """Automatically verify pending payments without double-crediting."""
    while True:
        try:
            await asyncio.sleep(5)
            token = get_famgateway_token()
            if not token or token.startswith("PAYMENT_GATEWAY_") or token.startswith("YOUR_"):
                continue

            pending_txns = db_query(
                "SELECT order_id, user_id FROM transactions WHERE status='pending' LIMIT 25",
                fetchall=True
            ) or []

            for order_id, user_id in pending_txns:
                txn = db_query(
                    "SELECT amount_inr, status, expires_at, upi_id FROM transactions WHERE order_id=?",
                    (order_id,), fetchone=True
                )
                if not txn or txn[1] != "pending":
                    continue

                if txn[2] and time.time() >= float(txn[2]):
                    db_query("UPDATE transactions SET status='expired' WHERE order_id=? AND status='pending'", (order_id,))
                    try:
                        await bot.send_message(user_id, f"⏳ <b>Payment Order Expired</b>\nOrder <code>{order_id}</code> expired. Please create a new payment request.", parse_mode="HTML")
                    except Exception:
                        pass
                    continue

                result = await check_devendra_order_status(order_id, txn[3])
                normalized = extract_payment_result(result, txn[0])
                if not normalized["is_paid"]:
                    if normalized["status"] == "expired":
                        db_query("UPDATE transactions SET status='expired' WHERE order_id=? AND status='pending'", (order_id,))
                    continue

                if not gateway_order_identity_matches(normalized, txn[3], order_id):
                    logger.error("Auto verifier order identity mismatch for %s", order_id)
                    continue
                if not normalized["amount_valid"]:
                    logger.error("Gateway marked %s paid but returned no valid settled amount", order_id)
                    continue

                amount_received = normalized["amount"]
                if abs(amount_received - float(txn[0])) > 0.01:
                    logger.error(f"Auto verification amount mismatch for {order_id}: expected={txn[0]}, received={amount_received}")
                    continue

                if not credit_paid_transaction(order_id, user_id, amount_received):
                    continue

                utr = normalized["utr"]
                gateway_ref = normalized["transaction_id"] or txn[3] or order_id
                try:
                    await bot.send_message(
                        user_id,
                        f"✨ <b>AUTO-VERIFIED!</b>\n\n"
                        f"✅ {fmt_curr(amount_received)} has been added to your balance.\n"
                        f"🧾 <b>UTR:</b> <code>{utr}</code>\n"
                        f"🆔 <b>Order:</b> <code>{gateway_ref}</code>",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

                await send_advanced_notification(user_id, "DEPOSIT", amount_received, product=str(gateway_ref), gateway="DEVENDRA Auto")
                log_activity(user_id, "DEPOSIT_AUTO_SUCCESS", f"Amount: {amount_received}, Gateway: DEVENDRA Auto, Order: {order_id}, UTR: {utr}")

            # Product UPI orders: server-side verify first, then idempotent AdminShops fulfillment.
            product_pending = db_query("SELECT order_id,user_id,amount_inr,gateway_order_id,expires_at,status FROM product_payment_orders WHERE status='pending' ORDER BY created_at ASC LIMIT 25", fetchall=True) or []
            for p_order_id,p_user_id,p_amount,p_gateway_id,p_expires,p_status in product_pending:
                try:
                    check = await check_devendra_order_status(p_order_id, p_gateway_id)
                    verified = extract_payment_result(check, p_amount)
                    if verified["is_paid"] and gateway_order_identity_matches(verified, p_gateway_id, p_order_id) and verified["amount_valid"] and abs(verified["amount"]-float(p_amount)) <= 0.01:
                        claim = db_query("UPDATE product_payment_orders SET status='paid',fulfillment_status='pending',fulfillment_idempotency_key=?,updated_at=? WHERE order_id=? AND status='pending' RETURNING order_id", (f"devendra-upi-{p_order_id}",int(time.time()),p_order_id), fetchone=True)
                        if claim:
                            await fulfill_verified_product_payment(p_order_id)
                    elif (str(verified.get("status") or "").lower() == "expired") or (p_expires and time.time() >= float(p_expires)):
                        db_query("UPDATE product_payment_orders SET status='expired',updated_at=? WHERE order_id=? AND status='pending'", (int(time.time()),p_order_id))
                except Exception:
                    logger.exception("Product payment verification failed for order %s", p_order_id)

            # Recover wallet orders interrupted by a Railway restart. Stable idempotency keys prevent duplicate keys.
            wallet_recover = db_query("SELECT order_id FROM wallet_purchase_orders WHERE status='processing' AND COALESCE(updated_at,0)<? ORDER BY created_at ASC LIMIT 20", (int(time.time())-90,), fetchall=True) or []
            for (wallet_order_id,) in wallet_recover:
                try:
                    await recover_wallet_purchase_order(wallet_order_id)
                except Exception:
                    logger.exception("Wallet purchase recovery failed for %s", wallet_order_id)

            # Recover paid orders whose worker restarted during fulfillment. Same idempotency key is reused.
            recover = db_query("SELECT order_id FROM product_payment_orders WHERE status='paid' AND fulfillment_status IN ('pending','processing') AND COALESCE(updated_at,0)<? ORDER BY created_at ASC LIMIT 20", (int(time.time())-90,), fetchall=True) or []
            for (recover_order_id,) in recover:
                try:
                    await fulfill_verified_product_payment(recover_order_id)
                except Exception:
                    logger.exception("Paid product order recovery failed for %s", recover_order_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception(f"Auto payment verifier loop error: {e}")

# ==============================================================================
# 10. ONBOARDING & START
# ==============================================================================
@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    try: await message.answer_sticker(WELCOME_STICKER_ID)
    except: pass 
    
    args = message.text.split()
    if len(args) > 1 and args[1].startswith("v_"):
        order_id = args[1].split("v_")[1]
        msg = await message.answer("🔄 <b>Verifying your payment securely...</b>\n<i>Connecting to gateway...</i>", parse_mode='HTML')
        await run_payment_verification(message.from_user.id, order_id, msg)
        return


    user = db_query("SELECT phone FROM users WHERE user_id=?", (message.from_user.id,), fetchone=True)
    current_username = message.from_user.username or ""
    db_query("UPDATE users SET username=? WHERE user_id=?", (current_username, message.from_user.id))

    if not user or not user[0]:
        db_query("INSERT OR IGNORE INTO users (user_id, first_name, username, joined_date) VALUES (?, ?, ?, ?)",
                 (message.from_user.id, message.from_user.first_name, current_username, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        log_activity(message.from_user.id, "ACCOUNT_CREATED")

    log_activity(message.from_user.id, "CMD_START")
    await send_main_menu(message)

async def send_main_menu(ctx: Any):
    text = get_ui_text("start_menu")
    kb = main_menu_kb(ctx.from_user.id)
    if isinstance(ctx, Message): 
        await ctx.answer(text, reply_markup=kb, parse_mode='HTML')
    else: 
        await ctx.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "back_main")
async def back_main(call: CallbackQuery, state: FSMContext):
    await state.clear()
    log_activity(call.from_user.id, "RETURN_MAIN_MENU")
    await send_main_menu(call)

# ==============================================================================
# 11. ADD BALANCE
# ==============================================================================
@dp.callback_query(F.data == "menu_add_balance")
async def select_gateway_menu(call: CallbackQuery):
    log_activity(call.from_user.id, "VIEW_ADD_BALANCE")
    text = get_ui_text("add_balance_menu")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="UPI PAY", callback_data="gateway_inr", icon_custom_emoji_id=get_emoji_icon("upi"), style="primary")
        ],
        [
            InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")
        ]
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

# ==============================================================================
# 12. DEVENDRA UPI PAYMENT FLOW
# ==============================================================================
@dp.callback_query(F.data == "gateway_inr")
async def add_balance_inr(call: CallbackQuery):
    text = f"💵 <b>— UPI DEPOSIT —</b> 💵\n\nSelect amount to deposit:"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="₹50", callback_data="pay_50", style="primary"), InlineKeyboardButton(text="₹100", callback_data="pay_100", style="primary")],
        [InlineKeyboardButton(text="₹200", callback_data="pay_200", style="primary"), InlineKeyboardButton(text="₹500", callback_data="pay_500", style="primary")],
        [InlineKeyboardButton(text="₹1000", callback_data="pay_1000", style="primary"), InlineKeyboardButton(text="₹2000", callback_data="pay_2000", style="primary")],
        [InlineKeyboardButton(text="✏️ Custom Amount", callback_data="custom_deposit_keypad", style="primary")],
        [InlineKeyboardButton(text="Back", callback_data="menu_add_balance", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "custom_deposit_keypad")
async def show_custom_keypad(call: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.custom_amount_input)
    await state.update_data(amount_str="0")
    await show_keypad(call.message)

async def show_keypad(message: Message, amount_str: str = "0"):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="      1      ", callback_data="kp_1", style="primary"), InlineKeyboardButton(text="      2      ", callback_data="kp_2", style="primary"), InlineKeyboardButton(text="      3      ", callback_data="kp_3", style="primary")],
        [InlineKeyboardButton(text="      4      ", callback_data="kp_4", style="primary"), InlineKeyboardButton(text="      5      ", callback_data="kp_5", style="primary"), InlineKeyboardButton(text="      6      ", callback_data="kp_6", style="primary")],
        [InlineKeyboardButton(text="      7      ", callback_data="kp_7", style="primary"), InlineKeyboardButton(text="      8      ", callback_data="kp_8", style="primary"), InlineKeyboardButton(text="      9      ", callback_data="kp_9", style="primary")],
        [InlineKeyboardButton(text="    ⌫    ", callback_data="kp_backspace", style="danger"), InlineKeyboardButton(text="      0      ", callback_data="kp_0", style="primary"), InlineKeyboardButton(text="    C    ", callback_data="kp_clear", style="danger")],
        [InlineKeyboardButton(text=f"✅ Confirm (₹{amount_str})", callback_data="kp_confirm", style="success")],
        [InlineKeyboardButton(text="Cancel", callback_data="gateway_inr", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    text = f"💵 <b>Enter Amount (₹):</b>\n\nCurrent: ₹{amount_str}"
    await message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("kp_"), UserStates.custom_amount_input)
async def keypad_handler(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    amount_str = data.get("amount_str", "0")
    action = call.data.split("_")[1]
    if action == "confirm":
        if amount_str == "0":
            await call.answer("Amount cannot be zero.", show_alert=True)
            return
        try:
            amount = float(amount_str)
            if amount < 1:
                await call.answer("Minimum deposit is ₹1.", show_alert=True)
                return
            await state.clear()
            await call.message.edit_text("⏳ <b>Creating Payment Order...</b>", parse_mode='HTML')
            await generate_devendra_order(call.from_user.id, amount, call.message)
        except ValueError:
            await call.answer("Invalid amount.", show_alert=True)
        return
    if action == "backspace":
        if len(amount_str) > 1: amount_str = amount_str[:-1]
        else: amount_str = "0"
    elif action == "clear":
        amount_str = "0"
    else:
        if amount_str == "0": amount_str = action
        else: amount_str += action
        if len(amount_str) > 6: amount_str = amount_str[:6]
    await state.update_data(amount_str=amount_str)
    await show_keypad(call.message, amount_str)
    await call.answer()

@dp.callback_query(F.data.startswith("pay_"))
async def process_devendra_payment_callback(call: CallbackQuery):
    try:
        inr_amount = float(call.data.split("_", 1)[1])
    except (ValueError, IndexError):
        return await call.answer("Invalid payment amount.", show_alert=True)
    if not math.isfinite(inr_amount) or not 1 <= inr_amount <= 999999:
        return await call.answer("Payment amount is outside the allowed range.", show_alert=True)
    await call.message.edit_text("⏳ <b>Creating Payment Order...</b>", parse_mode='HTML')
    await generate_devendra_order(call.from_user.id, inr_amount, call.message)

async def generate_devendra_order(user_id: int, inr_amount: float, message_obj: Message) -> None:
    """Create an DEVENDRA payment order and show the payment link."""
    token = get_famgateway_token()
    if not token:
        return await message_obj.edit_text("⚠️ Payment Gateway is currently offline. Admin needs to set the API Token.", reply_markup=back_kb("gateway_inr"), parse_mode='HTML')

    current_time = int(time.time())
    order_id = f"DEVENDRA{user_id}{current_time}"

    # Fetch user's mobile number for the gateway (falls back to a dummy if missing)
    user_row = db_query("SELECT phone FROM users WHERE user_id=?", (user_id,), fetchone=True)
    mobile = user_row[0] if user_row and user_row[0] else "9999999999"

    # Create order on DEVENDRA
    result = await create_devendra_order(user_id, inr_amount, order_id, mobile)

    if str(result.get("status", "")).lower() != "success":
        error_msg = result.get("message", "Payment gateway rejected the request.")
        return await message_obj.edit_text(f"❌ <b>Gateway Error:</b> {error_msg}", reply_markup=back_kb("gateway_inr"), parse_mode="HTML")

    data = result.get("data", {}) if isinstance(result.get("data"), dict) else {}
    qr_url = str(data.get("qr_url") or "").strip()
    payment_url = qr_url or str(data.get("checkout_url") or "").strip()
    upi_intent = data.get("upi_intent")
    gateway_order_id = str(data.get("order_id") or order_id)
    payable_amount = safe_float(data.get("payable_amount"), inr_amount)

    if not payment_url:
        return await message_obj.edit_text("❌ <b>Gateway Error:</b> Payment link was not generated. Please try again.", reply_markup=back_kb("gateway_inr"), parse_mode="HTML")

    expires_timestamp = int(time.time() + DEVENDRA_ORDER_TIMEOUT_MINUTES * 60)
    expires_at_str = (datetime.now() + timedelta(minutes=DEVENDRA_ORDER_TIMEOUT_MINUTES)).strftime("%d-%m-%Y %H:%M:%S")
    created_at = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    # Persist the pending order before displaying the payment link. If persistence
    # fails, do not invite the user to pay an order the bot cannot verify.
    try:
        with pg_connect() as conn:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute(
                "INSERT INTO transactions (order_id, user_id, amount_inr, status, timestamp, qr_url, upi_id, expires_at) "
                "VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)",
                (order_id, user_id, inr_amount, current_time, payment_url, gateway_order_id, expires_timestamp))
    except PostgresError:
        logger.exception("Could not persist payment transaction %s", order_id)
        return await message_obj.edit_text("❌ Could not save your payment order. Please try again later; you have not been charged by the bot.", reply_markup=back_kb("gateway_inr"), parse_mode="HTML")

    # Payment link + verify buttons
    payment_buttons = []
    if upi_intent:
        payment_buttons.append(InlineKeyboardButton(text="📲 Pay via UPI App", url=upi_intent, style="success"))
    payment_buttons.append(InlineKeyboardButton(text="🌐 Open Payment Page", url=payment_url, style="success"))
    kb_rows = [payment_buttons, [InlineKeyboardButton(text="🔄 Verify Payment", callback_data=f"verify_{order_id}", style="primary")], [InlineKeyboardButton(text="Cancel Transaction", callback_data=f"cancel_payment_{order_id}", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]]
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

    text = (
        f"🧾 <b>PAYMENT ORDER CREATED</b>\n\n"
        f"💵 <b>Amount:</b> {fmt_curr(payable_amount)}\n"
        f"🆔 <b>Order ID:</b> <code>{order_id}</code>\n"
        f"⏳ <b>Expires:</b> {expires_at_str}\n"
        f"📅 <b>Created:</b> {created_at}\n\n"
        f"📱 <b>How to Pay:</b>\n"
        f"1️⃣ Tap <b>Pay Now</b> to open the payment page\n"
        f"2️⃣ Complete the payment of {fmt_curr(payable_amount)}\n"
        f"3️⃣ Click <b>Verify Payment</b> after paying\n"
        f"4️⃣ Auto-verify will also detect your payment!"
    )

    log_activity(user_id, "GENERATE_INVOICE_DEVENDRA", f"Amount: {inr_amount}, Order ID: {order_id}")
    if qr_url.startswith(("https://", "http://")):
        try:
            await message_obj.delete()
        except Exception:
            pass
        try:
            await message_obj.answer_photo(photo=qr_url, caption=text, reply_markup=kb, parse_mode='HTML')
        except Exception:
            logger.exception("FamGateway QR image could not be sent for order %s", order_id)
            await message_obj.answer(
                text + "\n\n⚠️ QR image could not be displayed. Use the payment page button instead.",
                reply_markup=kb, parse_mode='HTML'
            )
    else:
        # Gateway may return a checkout link instead of a QR image; never send a broken photo.
        text += "\n\n⚠️ QR image was not provided by the payment gateway. Use the payment page button instead."
        await message_obj.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("verify_"))
async def manual_verify_callback(call: CallbackQuery):
    order_id = call.data.split("_", 1)[1]
    await run_payment_verification(call.from_user.id, order_id, call)


@dp.callback_query(F.data.startswith("cancel_payment_"))
async def cancel_payment_callback(call: CallbackQuery):
    order_id = call.data.split("cancel_payment_", 1)[1]
    txn = db_query(
        "SELECT user_id, status FROM transactions WHERE order_id=?",
        (order_id,), fetchone=True
    )
    if not txn:
        return await call.answer("❌ Payment order not found.", show_alert=True)
    if int(txn[0]) != int(call.from_user.id):
        return await call.answer("❌ This payment order does not belong to you.", show_alert=True)
    if txn[1] == "paid":
        return await call.answer("✅ This payment is already completed.", show_alert=True)
    if txn[1] != "pending":
        return await call.answer("ℹ️ This payment order is no longer active.", show_alert=True)

    db_query(
        "UPDATE transactions SET status='cancelled' WHERE order_id=? AND user_id=? AND status='pending'",
        (order_id, call.from_user.id)
    )
    await call.answer("Payment transaction cancelled.", show_alert=True)
    await call.message.edit_text(
        "❌ <b>Payment Transaction Cancelled</b>\n\nNo balance was added. You can create a new payment whenever you want.",
        reply_markup=back_kb("gateway_inr"), parse_mode="HTML"
    )

# ==============================================================================
# 13. BINANCE CRYPTO PAYMENT
# ==============================================================================
@dp.callback_query(F.data == "gateway_crypto")
async def add_balance_crypto(call: CallbackQuery, state: FSMContext):
    address_check = db_query("SELECT value FROM settings WHERE key='binance_address'", fetchone=True)
    if not address_check or not address_check[0]:
        return await call.message.edit_text("⚠️ Binance Gateway is currently offline. Admin has not set a deposit address.", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')
    deposit_address = address_check[0]
    msg = (f"🪙 <b>— BINANCE USDT DEPOSIT —</b> 🪙\n\n💵 <b>Exchange Rate:</b> 1 USDT = ₹{USDT_TO_INR}\n⚠️ <b>Network:</b> Please send via <b>TRC20</b> or <b>BEP20</b>.\n\n👇 <b>Send your USDT to this exact address:</b>\n<code>{deposit_address}</code>\n\n━━━━━━━━━━━━━━━━━━\n✅ <b>After sending the USDT, reply to this message with your exact TxID (Transaction Hash) to instantly claim your balance.</b>")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Cancel", callback_data="menu_add_balance", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]])
    await call.message.edit_text(msg, reply_markup=kb, parse_mode='HTML')
    await state.set_state(UserStates.wait_for_crypto_txid)

@dp.message(UserStates.wait_for_crypto_txid)
async def process_crypto_txid(m: Message, state: FSMContext):
    txid = m.text.strip()
    user_id = m.from_user.id
    if len(txid) < 10: return await m.answer("❌ That doesn't look like a valid TxID. Please try again.")
    if db_query("SELECT txid FROM crypto_txns WHERE txid=?", (txid,), fetchone=True):
        return await m.answer("⚠️ This Transaction ID has already been claimed in the system!", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')
    api_key_check = db_query("SELECT value FROM settings WHERE key='binance_api'", fetchone=True)
    secret_key_check = db_query("SELECT value FROM settings WHERE key='binance_secret'", fetchone=True)
    if not api_key_check or not secret_key_check:
        return await m.answer("⚠️ Binance API is missing on the server. Contact Support.", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')
    await m.answer("🔄 <b>Verifying your TxID with Binance Blockchain...</b>\n<i>This may take up to 30 seconds...</i>", parse_mode='HTML')
    api_key = api_key_check[0]; secret_key = secret_key_check[0]
    timestamp = int(time.time() * 1000)
    query_string = f"timestamp={timestamp}"
    signature = hmac.new(secret_key.encode('utf-8'), query_string.encode('utf-8'), hashlib.sha256).hexdigest()
    headers = {'X-MBX-APIKEY': api_key}
    url = f"https://api.binance.com/sapi/v1/capital/deposit/hisrec?{query_string}&signature={signature}"
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    try: history = await resp.json(content_type=None)
                    except: history = []
                    found = False
                    for deposit in history:
                        if deposit.get("txId") == txid and deposit.get("status") == 1:
                            found = True
                            usdt_amount = float(deposit.get("amount"))
                            inr_amount = usdt_amount * USDT_TO_INR
                            db_query("INSERT INTO crypto_txns (txid, user_id, amount_usdt, timestamp) VALUES (?, ?, ?, ?)", (txid, user_id, usdt_amount, int(time.time())))
                            db_query("UPDATE users SET balance = balance + ? WHERE user_id=?", (inr_amount, user_id))
                            await m.answer(f"🎉 <b>CRYPTO DEPOSIT SUCCESSFUL!</b>\n\n✅ We safely received <b>{usdt_amount} USDT</b>.\n💰 <b>{fmt_curr(inr_amount)}</b> has been added to your balance!", reply_markup=main_menu_kb(m.from_user.id), parse_mode='HTML')
                            await send_advanced_notification(user_id, "DEPOSIT", inr_amount, product=txid, gateway="Binance Crypto")
                            log_activity(user_id, "CRYPTO_DEPOSIT", f"TxID: {txid}, Amount: {inr_amount}")
                            await state.clear()
                            break
                    if not found: await m.answer("❌ <b>TxID Not Found or Still Pending!</b>\nMake sure the transaction is fully confirmed. Try again in 5 mins.", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')
                else: await m.answer(f"⚠️ <b>Binance Server Error:</b> HTTP {resp.status}.", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')
        except Exception as e: await m.answer(f"⚠️ <b>Connection Error:</b> {str(e)}", reply_markup=back_kb("menu_add_balance"), parse_mode='HTML')

# ==============================================================================
# 14. SHOP – with uppercase categories and new point_down emoji
# ==============================================================================
@dp.callback_query(F.data == "menu_shop")
async def view_shop_panels(call: CallbackQuery):
    log_activity(call.from_user.id, "VIEW_SHOP")
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    text = f"{get_emoji('product_store')} <b><u>SELECT PRODUCT PANEL</u></b>\n━━━━━━━━━━━━━━━━━━\n\n{get_emoji('point_down')} <b>Choose a panel to view its packages:</b>"
    for cat in FIXED_CATEGORIES:
        count = db_query("SELECT COUNT(*) FROM products WHERE category LIKE ? AND is_active=1", (cat + '%',), fetchone=True)[0]
        emoji_id = get_category_emoji(cat)
        kb.inline_keyboard.append([InlineKeyboardButton(text=cat, callback_data=f"cat_{cat[:30]}", icon_custom_emoji_id=emoji_id, style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("cat_"))
async def view_panel_names(call: CallbackQuery):
    category = call.data.split("cat_", 1)[1]
    panel_names = db_query("SELECT DISTINCT panel_name FROM products WHERE category LIKE ? AND is_active=1 AND panel_name != ''", (category + '%',), fetchall=True)
    if not panel_names:
        prods = db_query("SELECT id, name, price_inr, stock, reseller_price, validity, device_limit, product_pid, duration_string FROM products WHERE category LIKE ? AND is_active=1", (category + '%',), fetchall=True)
        if not prods: return await call.answer("❌ No products available in this category yet.", show_alert=True)
        await show_products_for_panel(call, prods, category)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    text = f"{get_emoji('product_store')} <b><u>{category.upper()} PANELS</u></b>\n━━━━━━━━━━━━━━━━━━\n\n{get_emoji('point_down')} <b>Choose a panel name:</b>"
    for pn in panel_names:
        panel = pn[0]
        emoji_id = get_panel_emoji(panel) or get_emoji_icon("product_store")
        kb.inline_keyboard.append([InlineKeyboardButton(text=panel, callback_data=f"pnl_{category[:30]}_{panel[:30]}", icon_custom_emoji_id=emoji_id, style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK TO PANELS", callback_data="menu_shop", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("pnl_"))
async def view_products_for_panel(call: CallbackQuery):
    parts = call.data.split("pnl_", 1)[1].split("_", 1)
    if len(parts) != 2: return await call.answer("Invalid selection.", show_alert=True)
    category, panel_name = parts[0], parts[1]
    prods = db_query("SELECT id, name, price_inr, stock, reseller_price, validity, device_limit, product_pid, duration_string FROM products WHERE category LIKE ? AND panel_name LIKE ? AND is_active=1", (category + '%', panel_name + '%'), fetchall=True)
    if not prods: return await call.answer("No products found for this panel.", show_alert=True)
    await show_products_for_panel(call, prods, f"{category} - {panel_name}")

async def show_products_for_panel(call: CallbackQuery, prods: List[Tuple], header: str):
    user = db_query("SELECT is_reseller, is_vip FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
    is_reseller = bool(user[0]) if user else False
    is_vip = bool(user[1]) if user else False
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    text = f"{get_emoji('product_store')} <b><u>{header.upper()} PACKAGES</u></b>\n━━━━━━━━━━━━━━━━━━\n\n"
    for p in prods:
        prod_id, package_name, normal_price, stock, reseller_price, validity, device = p[:7]
        product_pid = p[7] if len(p) > 7 else ""
        duration_string = p[8] if len(p) > 8 else ""
        stock = stock or 0
        normal_price = safe_float(normal_price)
        reseller_price = safe_float(reseller_price)
        reseller_price_missing = is_reseller and reseller_price <= 0
        base_price = reseller_price if is_reseller else normal_price
        if is_vip: display_price = base_price - (base_price * (VIP_DISCOUNT_PERCENTAGE / 100))
        else: display_price = base_price
        # API-only: local stock is intentionally ignored.
        api_ready = product_api_ready(product_pid, duration_string) and not reseller_price_missing
        stock_status = ("⚠️ Reseller price not set" if reseller_price_missing else ("✅ Available" if api_ready else "❌ Currently Unavailable"))
        text += f"{get_emoji('product_store')} ⏱ <b>Validity: {package_name}</b>\n"
        if is_reseller or is_vip:
            text += f"💰 Regular Price: <s>{fmt_curr(normal_price)}</s>\n"
            if is_reseller and not is_vip: text += f"👑 <b>Reseller Price: {fmt_curr(display_price) if not reseller_price_missing else 'Not Set'}</b>\n"
            elif is_vip and not is_reseller: text += f"🌟 <b>VIP Price: {fmt_curr(display_price)}</b>\n"
            else: text += f"👑🌟 <b>Super Price: {fmt_curr(display_price)}</b>\n"
        else: text += f"💰 Price: {fmt_curr(normal_price)}\n"
        text += f"📱 Limit: {device} | 📦 {stock_status}\n\n"
        if api_ready:
            # Every order is fulfilled by AdminShops; local stock is never considered.
            kb.inline_keyboard.append([InlineKeyboardButton(text=f"Buy {package_name} - {fmt_curr(display_price)}", callback_data=f"buy_{prod_id}", icon_custom_emoji_id=get_emoji_icon("product_store"), style="success")])
        else:
            unavailable_label = f"{package_name} (Reseller price not set)" if reseller_price_missing else f"{package_name} (Unavailable)"
            kb.inline_keyboard.append([InlineKeyboardButton(text=f"⚠️ {unavailable_label}", callback_data="ignore_stock_click", style="danger")])
    text += f"{get_emoji('point_down')} <b>Select package below to instantly purchase:</b>"
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK TO PANELS", callback_data="menu_shop", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "ignore_stock_click")
async def ignore_stock_click(call: CallbackQuery):
    await call.answer("⚠️ This duration is completely Out of Stock! Admins have been notified to refill.", show_alert=True)

@dp.callback_query(F.data.startswith("buy_"))
async def process_buy(call: CallbackQuery, state: FSMContext):
    try:
        prod_id = int(call.data.split("_", 1)[1])
    except (ValueError, IndexError):
        return await call.answer("Product not found.", show_alert=True)
    prod = db_query("SELECT name, price_inr, stock, apk_link, validity, device_limit, category, reseller_price, panel_name, key_type, product_pid, duration_string FROM products WHERE id=? AND is_active=1", (prod_id,), fetchone=True)
    user = db_query("SELECT balance, is_reseller, total_saved, is_vip FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
    if not prod or not user:
        return await call.answer("This product is currently unavailable.", show_alert=True)
    if not product_api_ready(prod[10], prod[11]):
        return await call.answer("This product is currently unavailable. Please try again later.", show_alert=True)
    normal_price = safe_float(prod[1]); reseller_price = safe_float(prod[7])
    if bool(user[1]) and reseller_price <= 0:
        return await call.answer("Reseller price is not set for this plan. Please contact admin.", show_alert=True)
    base_price = reseller_price if bool(user[1]) else normal_price
    final_price = base_price * (1 - VIP_DISCOUNT_PERCENTAGE / 100) if bool(user[3]) else base_price
    if not math.isfinite(final_price) or final_price <= 0:
        return await call.answer("This product is currently unavailable.", show_alert=True)
    await state.update_data(pending_buy_prod=prod_id, pending_buy_android_id="")
    if str(prod[9] or "V2").upper() == "V1":
        await state.set_state(UserStates.wait_for_android_id)
        return await call.message.edit_text(
            "📱 <b>Device details required</b>\nPlease send your Android ID (or type <code>skip</code>).",
            reply_markup=back_kb("menu_shop"), parse_mode='HTML')
    await call.answer()
    await show_purchase_methods(call.message, call.from_user.id, prod_id, final_price, "")


async def show_purchase_methods(message: Message, user_id: int, prod_id: int, amount: float, android_id: str = ""):
    # Reuse a still-live pending UPI order instead of creating duplicate payment requests.
    pending = db_query("SELECT order_id, amount_inr, expires_at FROM product_payment_orders WHERE user_id=? AND product_id=? AND status='pending' AND expires_at>? ORDER BY created_at DESC LIMIT 1", (user_id, prod_id, int(time.time())), fetchone=True)
    rows = [
        [InlineKeyboardButton(text="💰 Pay with Wallet", callback_data=f"buywallet_{prod_id}", style="success")],
        [InlineKeyboardButton(text="📲 Pay with UPI", callback_data=f"buyupi_{prod_id}", style="primary")],
    ]
    if pending:
        rows.append([InlineKeyboardButton(text="🧾 View Pending Payment", callback_data=f"productpay_{pending[0]}", style="primary")])
    rows.append([InlineKeyboardButton(text="BACK", callback_data="menu_shop", style="danger")])
    await message.edit_text(
        f"🛒 <b>Checkout</b>\n\n📦 Product ID: <code>{prod_id}</code>\n💵 Amount: <b>{fmt_curr(amount)}</b>\n\nChoose your payment method:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode='HTML')


@dp.message(UserStates.wait_for_android_id)
async def process_android_id(m: Message, state: FSMContext):
    data = await state.get_data()
    prod_id = data.get("pending_buy_prod")
    if not prod_id:
        await state.clear()
        return await m.answer("Session expired. Please open the shop again.", reply_markup=main_menu_kb(m.from_user.id))
    android_id = "" if (m.text or "").strip().lower() == "skip" else (m.text or "").strip()[:128]
    await state.update_data(pending_buy_android_id=android_id)
    prod = db_query("SELECT price_inr, reseller_price FROM products WHERE id=? AND is_active=1", (prod_id,), fetchone=True)
    user = db_query("SELECT is_reseller, is_vip FROM users WHERE user_id=?", (m.from_user.id,), fetchone=True)
    if not prod or not user:
        return await m.answer("This product is currently unavailable.")
    base = (safe_float(prod[1]) if safe_float(prod[1]) > 0 else safe_float(prod[0])) if bool(user[0]) else safe_float(prod[0])
    amount = base * (1 - VIP_DISCOUNT_PERCENTAGE / 100) if bool(user[1]) else base
    # Store Android ID briefly in FSM before clearing is intentionally avoided; callback payload carries only DB IDs.
    await m.answer("Choose how you want to pay:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💰 Pay with Wallet", callback_data=f"buywallet_{prod_id}", style="success")],
        [InlineKeyboardButton(text="📲 Pay with UPI", callback_data=f"buyupi_{prod_id}", style="primary")],
        [InlineKeyboardButton(text="BACK", callback_data="menu_shop", style="danger")]
    ]))


@dp.callback_query(F.data.startswith("buywallet_"))
async def buy_with_wallet_callback(call: CallbackQuery, state: FSMContext):
    prod_id = int(call.data.split("_", 1)[1])
    data = await state.get_data()
    android_id = data.get("pending_buy_android_id") or None
    await state.clear()
    await call.answer()
    await finalize_purchase(call.message, call.from_user.id, prod_id, android_id=android_id)


@dp.callback_query(F.data.startswith("buyupi_"))
async def buy_with_upi_callback(call: CallbackQuery, state: FSMContext):
    data_state = await state.get_data()
    android_id = data_state.get("pending_buy_android_id") or ""
    await state.clear()
    try: prod_id = int(call.data.split("_", 1)[1])
    except (ValueError, IndexError): return await call.answer("Product unavailable.", show_alert=True)
    existing = db_query("SELECT order_id, expires_at FROM product_payment_orders WHERE user_id=? AND product_id=? AND status='pending' AND expires_at>? ORDER BY created_at DESC LIMIT 1", (call.from_user.id, prod_id, int(time.time())), fetchone=True)
    if existing:
        await call.answer("You already have an active payment request.", show_alert=True)
        return await show_product_payment(call.message, call.from_user.id, existing[0])
    prod = db_query("SELECT name, price_inr, reseller_price, product_pid, duration_string FROM products WHERE id=? AND is_active=1", (prod_id,), fetchone=True)
    user = db_query("SELECT is_reseller, is_vip, phone FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
    if not prod or not user or not product_api_ready(prod[3], prod[4]):
        return await call.answer("This product is currently unavailable.", show_alert=True)
    base = (safe_float(prod[2]) if safe_float(prod[2]) > 0 else safe_float(prod[1])) if bool(user[0]) else safe_float(prod[1])
    amount = round(base * (1 - VIP_DISCOUNT_PERCENTAGE / 100) if bool(user[1]) else base, 2)
    await call.answer("Creating secure UPI QR...")
    order_id = f"DVP{call.from_user.id}{int(time.time())}{uuid.uuid4().hex[:5].upper()}"
    mobile = user[2] if len(user) > 2 and user[2] else "9999999999"
    result = await create_devendra_order(call.from_user.id, amount, order_id, mobile)
    if str(result.get("status", "")).lower() != "success":
        logger.warning("Product UPI QR creation failed for user=%s product=%s", call.from_user.id, prod_id)
        return await call.message.edit_text("UPI payment is temporarily unavailable. Please try again later.", reply_markup=back_kb("menu_shop"))
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    qr_url = str(data.get("qr_url") or data.get("checkout_url") or "")
    gateway_id = str(data.get("order_id") or order_id)
    returned_amount = safe_float(data.get("payable_amount"), amount)
    if not qr_url.startswith(("https://", "http://")) or abs(returned_amount-amount) > .01:
        logger.error("Invalid FamGateway QR response for product order %s", order_id)
        return await call.message.edit_text("Could not create the payment QR. Please try again later.", reply_markup=back_kb("menu_shop"))
    now = int(time.time()); expires = now + DEVENDRA_ORDER_TIMEOUT_MINUTES * 60
    try:
        db_query("INSERT INTO product_payment_orders (order_id,user_id,product_id,product_name,amount_inr,status,gateway_order_id,qr_url,upi_intent,created_at,expires_at,android_id,updated_at) VALUES (?,?,?,?,?,'pending',?,?,?,?,?,?,?)",
                 (order_id, call.from_user.id, prod_id, str(prod[0]), amount, gateway_id, qr_url, str(data.get("upi_intent") or ""), now, expires, android_id, now))
    except Exception:
        logger.exception("Could not save product payment order %s", order_id)
        return await call.message.edit_text("Payment request could not be saved. No payment was taken.", reply_markup=back_kb("menu_shop"))
    await show_product_payment(call.message, call.from_user.id, order_id)


async def show_product_payment(message: Message, user_id: int, order_id: str):
    row = db_query("SELECT product_name, amount_inr, qr_url, upi_intent, expires_at, status FROM product_payment_orders WHERE order_id=? AND user_id=?", (order_id, user_id), fetchone=True)
    if not row: return await message.edit_text("Payment order not found.", reply_markup=back_kb("menu_shop"))
    if row[5] != "pending": return await message.edit_text(f"Order status: <b>{html.escape(str(row[5]).upper())}</b>", reply_markup=back_kb("menu_shop"), parse_mode="HTML")
    remaining = max(0, int(row[4])-int(time.time()))
    kb = [[InlineKeyboardButton(text="🔄 Check Payment Status", callback_data=f"productpay_{order_id}", style="success")]]
    if row[3]: kb.insert(0,[InlineKeyboardButton(text="📲 Open UPI App", url=row[3], style="primary")])
    kb.append([InlineKeyboardButton(text="📋 My Pending Orders", callback_data="my_pending_orders", style="primary")])
    caption = f"📲 <b>UPI Payment</b>\n\n📦 {html.escape(str(row[0] or 'Product'))}\n💵 {fmt_curr(row[1])}\n🆔 <code>{html.escape(order_id)}</code>\n⏳ Expires in: <b>{remaining//60}:{remaining%60:02d}</b>\n\nComplete payment using this QR, then check status. Do not create another request."
    markup = InlineKeyboardMarkup(inline_keyboard=kb)
    try:
        await message.answer_photo(photo=row[2], caption=caption, reply_markup=markup, parse_mode="HTML")
    except Exception:
        await message.answer(caption + f"\n\n<a href=\"{html.escape(str(row[2]), quote=True)}\">Open QR Code</a>", reply_markup=markup, parse_mode="HTML", disable_web_page_preview=False)


def refund_product_payment_to_wallet(order_id: str, user_id: int, amount: float) -> bool:
    """Atomically credit an internal wallet refund exactly once for a paid product UPI order."""
    conn = None
    try:
        conn = pg_connect()
        cur = conn.cursor()
        cur.execute("BEGIN")
        cur.execute("UPDATE product_payment_orders SET status='refunded',refund_amount=?,updated_at=? WHERE order_id=? AND user_id=? AND status='paid' RETURNING order_id", (amount, int(time.time()), order_id, user_id))
        claimed = cur.fetchone()
        if not claimed:
            conn.rollback(); return False
        cur.execute("UPDATE users SET balance=COALESCE(balance,0)+? WHERE user_id=?", (amount, user_id))
        if cur.rowcount != 1:
            conn.rollback(); return False
        conn.commit()
        log_activity(user_id, "PRODUCT_UPI_REFUND", f"Order {order_id}; wallet refund {amount}")
        return True
    except Exception:
        logger.exception("Product payment wallet refund failed for order %s", order_id)
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()


async def fulfill_verified_product_payment(order_id: str, target_message: Optional[Message] = None) -> str:
    """Fulfill a verified UPI order once, using a stable AdminShops idempotency key."""
    row = db_query("SELECT user_id,product_id,product_name,amount_inr,status,gateway_order_id,expires_at,android_id,fulfillment_status,fulfillment_idempotency_key FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
    if not row:
        return "missing"
    user_id, product_id, product_name, amount, payment_status, gateway_id, expires_at, android_id, fulfillment_status, saved_idem = row
    if payment_status not in ("paid", "refunded"):
        return "not_paid"
    if payment_status == "refunded" or fulfillment_status == "refunded":
        return "refunded"
    if fulfillment_status == "completed":
        return "completed"

    idem = str(saved_idem or f"devendra-upi-{order_id}")
    now = int(time.time())
    # Claim once. A stale processing claim can be retried with the SAME idempotency key.
    claimed = db_query("UPDATE product_payment_orders SET fulfillment_status='processing',fulfillment_idempotency_key=?,updated_at=? WHERE order_id=? AND status='paid' AND (fulfillment_status='pending' OR (fulfillment_status='processing' AND COALESCE(updated_at,0)<?)) RETURNING order_id", (idem,now,order_id,now-90), fetchone=True)
    if not claimed:
        latest = db_query("SELECT fulfillment_status FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
        return str(latest[0]) if latest else "missing"

    product = db_query("SELECT name,price_inr,apk_link,validity,device_limit,category,panel_name,reseller_price,key_type,product_pid,duration_string FROM products WHERE id=? AND is_active=1", (product_id,), fetchone=True)
    if not product or not product_api_ready(product[9], product[10]):
        refunded = refund_product_payment_to_wallet(order_id, user_id, amount)
        if refunded:
            db_query("UPDATE product_payment_orders SET fulfillment_status='refunded',updated_at=? WHERE order_id=?", (int(time.time()),order_id))
            return "refunded"
        return "refund_pending"

    generated = await fulfill_keys(product_id, 1, android_id=android_id, idempotency_key=idem)
    if not generated.get("success") or not generated.get("keys"):
        if generated.get("ambiguous"):
            db_query("UPDATE product_payment_orders SET api_order_id=?,updated_at=? WHERE order_id=?", (str(generated.get("api_order_id") or idem),int(time.time()),order_id))
            return "processing"
        refunded = refund_product_payment_to_wallet(order_id, user_id, amount)
        if refunded:
            db_query("UPDATE product_payment_orders SET fulfillment_status='refunded',updated_at=? WHERE order_id=?", (int(time.time()),order_id))
            return "refunded"
        return "refund_pending"

    key_text = "\n".join(str(k) for k in generated["keys"] if str(k).strip())
    if not key_text:
        return "processing"
    product_full_name = f"{product[5]} - {product[6]} ({product[0]})"
    conn = None
    try:
        conn = pg_connect(); cur = conn.cursor(); cur.execute("BEGIN")
        cur.execute("SELECT status,fulfillment_status FROM product_payment_orders WHERE order_id=? FOR UPDATE", (order_id,))
        state = cur.fetchone()
        if not state or state[0] != 'paid' or state[1] == 'completed':
            conn.rollback()
            return "completed" if state and state[1] == 'completed' else "processing"
        cur.execute("INSERT INTO orders(user_id,product_name,price_paid,delivered_key,purchase_date,source,api_order_id,payment_order_id) VALUES (?,?,?,?,?,'API',?,?) ON CONFLICT (payment_order_id) DO NOTHING",
                    (user_id,product_full_name,amount,key_text,datetime.now().strftime('%Y-%m-%d %H:%M:%S'),str(generated.get('api_order_id') or ''),order_id))
        if cur.rowcount == 1:
            saved_amount = max(0.0, safe_float(product[1]) - float(amount))
            cur.execute("UPDATE users SET spent=COALESCE(spent,0)+?,orders_count=COALESCE(orders_count,0)+1,total_saved=COALESCE(total_saved,0)+? WHERE user_id=?", (amount,saved_amount,user_id))
        cur.execute("UPDATE product_payment_orders SET delivered_key=?,api_order_id=?,fulfillment_status='completed',updated_at=? WHERE order_id=? AND status='paid'",
                    (key_text,str(generated.get('api_order_id') or ''),int(time.time()),order_id))
        conn.commit()
        return "completed"
    except Exception:
        if conn: conn.rollback()
        logger.exception("UPI product order finalization failed: %s", order_id)
        return "processing"
    finally:
        if conn: conn.close()


@dp.callback_query(F.data.startswith("productpay_"))
async def verify_product_payment_callback(call: CallbackQuery):
    order_id = call.data.split("_", 1)[1]
    row = db_query("SELECT user_id, product_id, product_name, amount_inr, status, gateway_order_id, expires_at, qr_url FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
    if not row or int(row[0]) != call.from_user.id:
        return await call.answer("Payment order not found.", show_alert=True)
    if row[4] == "refunded":
        return await call.answer("This order has been refunded.", show_alert=True)
    if row[4] == "paid":
        await call.answer("Payment confirmed. Checking delivery...")
        outcome = await fulfill_verified_product_payment(order_id)
        if outcome == "completed":
            saved = db_query("SELECT delivered_key FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
            key_text = saved[0] if saved else ""
            return await call.message.edit_text(f"✅ <b>Payment successful!</b>\n\n📦 {html.escape(str(row[2] or 'Product'))}\n💵 Paid: {fmt_curr(row[3])}\n🔑 <code>{html.escape(str(key_text))}</code>", reply_markup=back_kb("menu_shop"), parse_mode="HTML")
        return await call.answer("Your order is being processed. Please check again shortly.", show_alert=True)
    if row[4] in {"expired", "cancelled"}:
        return await call.answer(f"Order is {row[4]}.", show_alert=True)

    await call.answer("Checking payment...")
    result = await check_devendra_order_status(order_id, row[5])
    normalized = extract_payment_result(result, row[3])
    if not normalized["is_paid"]:
        if int(time.time()) >= int(row[6]):
            db_query("UPDATE product_payment_orders SET status='expired',updated_at=? WHERE order_id=? AND status='pending'", (int(time.time()), order_id))
            return await call.message.edit_text("⏳ Payment request expired. You can create a new request from the product page.", reply_markup=back_kb("menu_shop"))
        return await call.answer("Payment is still pending. This same order remains active; no new request was created.", show_alert=True)
    if not gateway_order_identity_matches(normalized, row[5], order_id):
        logger.error("Product payment gateway order identity mismatch order=%s", order_id)
        return await call.answer("Payment could not be matched securely to this order.", show_alert=True)
    if not normalized["amount_valid"] or abs(normalized["amount"]-float(row[3])) > .01:
        logger.error("Product payment amount mismatch order=%s", order_id)
        return await call.answer("Payment needs verification. Please contact support.", show_alert=True)

    claimed = db_query("UPDATE product_payment_orders SET status='paid',fulfillment_status='pending',fulfillment_idempotency_key=?,updated_at=? WHERE order_id=? AND status='pending' RETURNING order_id", (f"devendra-upi-{order_id}",int(time.time()),order_id), fetchone=True)
    if not claimed:
        latest = db_query("SELECT status FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
        if latest and latest[0] == 'paid':
            outcome = await fulfill_verified_product_payment(order_id)
            return await call.answer("Payment confirmed. Order status: " + outcome.replace('_',' '), show_alert=True)
        return await call.answer("Payment is already being processed.", show_alert=True)

    outcome = await fulfill_verified_product_payment(order_id)
    if outcome == "completed":
        saved = db_query("SELECT delivered_key FROM product_payment_orders WHERE order_id=?", (order_id,), fetchone=True)
        key_text = saved[0] if saved else ""
        await call.message.edit_text(f"✅ <b>Payment successful!</b>\n\n📦 {html.escape(str(row[2] or 'Product'))}\n💵 Paid: {fmt_curr(row[3])}\n🔑 <code>{html.escape(str(key_text))}</code>", reply_markup=back_kb("menu_shop"), parse_mode="HTML")
    elif outcome == "refunded":
        await call.message.edit_text(f"Product unavailable. {fmt_curr(row[3])} has been returned to your bot wallet.", reply_markup=back_kb("menu_shop"))
    else:
        await call.message.edit_text("Payment is confirmed. Your order is being processed; please check My Orders shortly.", reply_markup=back_kb("menu_shop"))


@dp.callback_query(F.data == "my_pending_orders")
async def my_pending_orders(call: CallbackQuery):
    rows = db_query("SELECT order_id,product_name,amount_inr,expires_at,status FROM product_payment_orders WHERE user_id=? AND status='pending' ORDER BY created_at DESC LIMIT 10", (call.from_user.id,), fetchall=True) or []
    if not rows: return await call.message.edit_text("You have no pending product payments.", reply_markup=back_kb())
    text = "🧾 <b>Your Pending Orders</b>\n\n"
    buttons=[]
    for r in rows:
        remaining=max(0,int(r[3])-int(time.time()))
        text += f"• {html.escape(str(r[1] or 'Product'))} — {fmt_curr(r[2])} — {remaining//60}:{remaining%60:02d} left\n<code>{html.escape(str(r[0]))}</code>\n\n"
        buttons.append([InlineKeyboardButton(text=f"Check {str(r[0])[-8:]}",callback_data=f"productpay_{r[0]}",style="primary")])
    buttons.append([InlineKeyboardButton(text="BACK",callback_data="back_main",style="danger")])
    await call.message.edit_text(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),parse_mode="HTML")


_purchase_locks: Dict[int, asyncio.Lock] = {}

async def finalize_purchase(target_message: Message, user_id: int, prod_id: int, android_id: Optional[str] = None):
    """Serialize purchases per user so simultaneous button taps cannot trigger duplicate API orders."""
    lock = _purchase_locks.setdefault(user_id, asyncio.Lock())
    if lock.locked():
        try:
            await target_message.answer("⏳ Your previous purchase is still processing. Please wait.")
        except Exception:
            pass
        return
    async with lock:
        await _finalize_purchase_locked(target_message, user_id, prod_id, android_id)


async def recover_wallet_purchase_order(order_id: str) -> str:
    """Retry a crashed/ambiguous wallet fulfillment using its original idempotency key."""
    row = db_query("SELECT user_id,product_id,amount_inr,status,idempotency_key,savings FROM wallet_purchase_orders WHERE order_id=?", (order_id,), fetchone=True)
    if not row or row[3] != 'processing':
        return "not_processing"
    user_id, product_id, amount, _, idem, savings = row
    now = int(time.time())
    claim = db_query("UPDATE wallet_purchase_orders SET updated_at=? WHERE order_id=? AND status='processing' AND COALESCE(updated_at,0)<? RETURNING order_id", (now,order_id,now-90), fetchone=True)
    if not claim:
        return "busy"
    prod = db_query("SELECT name,category,panel_name,device_limit FROM products WHERE id=?", (product_id,), fetchone=True)
    if not prod:
        return "needs_review"
    result = await fulfill_keys(product_id, 1, idempotency_key=str(idem))
    if not result.get('success') or not result.get('keys'):
        if result.get('ambiguous'):
            return "processing"
        conn=None
        try:
            conn=pg_connect(); cur=conn.cursor(); cur.execute("BEGIN")
            cur.execute("UPDATE wallet_purchase_orders SET status='failed',updated_at=? WHERE order_id=? AND status='processing' RETURNING user_id,amount_inr", (int(time.time()),order_id))
            claimed=cur.fetchone()
            if claimed: cur.execute("UPDATE users SET balance=COALESCE(balance,0)+? WHERE user_id=?", (claimed[1],claimed[0]))
            conn.commit()
            return "refunded" if claimed else "busy"
        except Exception:
            if conn: conn.rollback()
            logger.exception("Wallet recovery refund failed for %s",order_id)
            return "needs_review"
        finally:
            if conn: conn.close()
    key_text="\n".join(str(k) for k in result['keys'] if str(k).strip())
    if not key_text: return "processing"
    full_name=f"{prod[1]} - {prod[2]} ({prod[0]})"
    conn=None
    try:
        conn=pg_connect(); cur=conn.cursor(); cur.execute("BEGIN")
        cur.execute("SELECT status FROM wallet_purchase_orders WHERE order_id=? FOR UPDATE", (order_id,))
        state=cur.fetchone()
        if not state or state[0] != 'processing':
            conn.rollback(); return "busy"
        cur.execute("UPDATE users SET spent=COALESCE(spent,0)+?,orders_count=COALESCE(orders_count,0)+1,total_saved=COALESCE(total_saved,0)+? WHERE user_id=?", (amount,savings,user_id))
        cur.execute("INSERT INTO orders(user_id,product_name,price_paid,delivered_key,purchase_date,source,api_order_id,payment_order_id) VALUES (?,?,?,?,?,'API',?,?) ON CONFLICT (payment_order_id) DO NOTHING", (user_id,full_name,amount,key_text,datetime.now().strftime('%Y-%m-%d %H:%M:%S'),str(result.get('api_order_id') or ''),order_id))
        cur.execute("UPDATE wallet_purchase_orders SET status='completed',api_order_id=?,delivered_key=?,updated_at=? WHERE order_id=? AND status='processing'", (str(result.get('api_order_id') or ''),key_text,int(time.time()),order_id))
        conn.commit(); return "completed"
    except Exception:
        if conn: conn.rollback()
        logger.exception("Wallet purchase recovery finalization failed for %s",order_id)
        return "processing"
    finally:
        if conn: conn.close()


async def _finalize_purchase_locked(target_message: Message, user_id: int, prod_id: int, android_id: Optional[str] = None):
    """Reserve wallet funds and persist a stable AdminShops idempotency key before generation."""
    prod = db_query(
        "SELECT name, price_inr, stock, apk_link, validity, device_limit, category, reseller_price, panel_name, key_type "
        "FROM products WHERE id=? AND is_active=1", (prod_id,), fetchone=True)
    user = db_query("SELECT balance, is_reseller, total_saved, is_vip FROM users WHERE user_id=?", (user_id,), fetchone=True)
    if not prod or not user:
        return await target_message.edit_text("❌ Product or user profile not found. Please reopen the shop.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')

    normal_price = safe_float(prod[1]); reseller_price = safe_float(prod[7])
    base_price = (reseller_price if reseller_price > 0 else normal_price) if bool(user[1]) else normal_price
    final_price = base_price * (1 - VIP_DISCOUNT_PERCENTAGE / 100) if bool(user[3]) else base_price
    savings = normal_price - final_price
    if not math.isfinite(final_price) or final_price <= 0:
        return await target_message.edit_text("❌ Product is currently unavailable.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')

    # Prevent a second in-flight purchase for the same user/product across workers/restarts.
    active = db_query("SELECT order_id FROM wallet_purchase_orders WHERE user_id=? AND product_id=? AND status='processing' ORDER BY created_at DESC LIMIT 1", (user_id, prod_id), fetchone=True)
    if active:
        return await target_message.edit_text("⏳ Your previous purchase is still being processed. Please check My Orders before trying again.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')

    order_id = f"DVW{user_id}{int(time.time())}{uuid.uuid4().hex[:8].upper()}"
    idem = f"devendra-wallet-{order_id}"
    now = int(time.time())
    conn = None
    try:
        conn = pg_connect(); cur = conn.cursor(); cur.execute("BEGIN")
        cur.execute("UPDATE users SET balance=COALESCE(balance,0)-? WHERE user_id=? AND COALESCE(balance,0)>=?", (final_price, user_id, final_price))
        if cur.rowcount != 1:
            conn.rollback()
            return await target_message.edit_text(f"❌ Insufficient balance. You need {fmt_curr(final_price)}.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
        cur.execute("INSERT INTO wallet_purchase_orders(order_id,user_id,product_id,amount_inr,status,idempotency_key,savings,created_at,updated_at) VALUES (?,?,?,?,'processing',?,?,?,?)",
                    (order_id,user_id,prod_id,final_price,idem,savings,now,now))
        conn.commit()
    except Exception as exc:
        if conn: conn.rollback()
        # A concurrent request may have won the partial unique index.
        logger.info("Wallet purchase reservation blocked for user=%s product=%s (%s)", user_id, prod_id, type(exc).__name__)
        return await target_message.edit_text("⏳ Your previous purchase is still processing. Please check My Orders before retrying.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
    finally:
        if conn: conn.close()

    result = await fulfill_keys(prod_id, 1, android_id=android_id, idempotency_key=idem)
    if not result.get("success") or not result.get("keys"):
        # Never retry an ambiguous provider request with a new idempotency key.
        if result.get("ambiguous"):
            db_query("UPDATE wallet_purchase_orders SET api_order_id=?,updated_at=? WHERE order_id=? AND status='processing'", (str(result.get('api_order_id') or idem), int(time.time()), order_id))
            return await target_message.edit_text("⏳ Your order is being verified. Please do not purchase this product again yet.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
        conn = None
        try:
            conn = pg_connect(); cur = conn.cursor(); cur.execute("BEGIN")
            cur.execute("UPDATE wallet_purchase_orders SET status='failed',updated_at=? WHERE order_id=? AND status='processing' RETURNING user_id,amount_inr", (int(time.time()), order_id))
            claimed = cur.fetchone()
            if claimed:
                cur.execute("UPDATE users SET balance=COALESCE(balance,0)+? WHERE user_id=?", (claimed[1], claimed[0]))
            conn.commit()
        except Exception:
            if conn: conn.rollback()
            logger.exception("Wallet purchase refund reservation failed for %s", order_id)
        finally:
            if conn: conn.close()
        return await target_message.edit_text("❌ Product currently unavailable. Your wallet has been refunded.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')

    delivered_key = "\n".join(str(k) for k in result["keys"] if str(k).strip())
    if not delivered_key:
        return await target_message.edit_text("⏳ Your order is being verified. Please do not retry this purchase.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
    product_full_name = f"{prod[6]} - {prod[8]} ({prod[0]})"
    conn = None
    try:
        conn = pg_connect(); cur = conn.cursor(); cur.execute("BEGIN")
        cur.execute("SELECT status FROM wallet_purchase_orders WHERE order_id=? FOR UPDATE", (order_id,))
        state = cur.fetchone()
        if not state or state[0] != 'processing':
            conn.rollback()
            return await target_message.edit_text("⏳ Your order is being verified. Please check My Orders.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
        cur.execute("UPDATE users SET spent=COALESCE(spent,0)+?, orders_count=COALESCE(orders_count,0)+1, total_saved=COALESCE(total_saved,0)+? WHERE user_id=?", (final_price,savings,user_id))
        cur.execute("INSERT INTO orders(user_id,product_name,price_paid,delivered_key,purchase_date,source,api_order_id,payment_order_id) VALUES (?,?,?,?,?,'API',?,?) ON CONFLICT (payment_order_id) DO NOTHING",
                    (user_id,product_full_name,final_price,delivered_key,datetime.now().strftime('%Y-%m-%d %H:%M:%S'),result.get('api_order_id',''),order_id))
        cur.execute("UPDATE wallet_purchase_orders SET status='completed',api_order_id=?,delivered_key=?,updated_at=? WHERE order_id=? AND status='processing'",
                    (str(result.get('api_order_id') or ''),delivered_key,int(time.time()),order_id))
        conn.commit()
    except Exception:
        if conn: conn.rollback()
        logger.exception("Wallet purchase finalization failed for order %s", order_id)
        return await target_message.edit_text("⏳ Payment is secured and your order is being reconciled. Please do not retry.", reply_markup=back_kb("menu_shop"), parse_mode='HTML')
    finally:
        if conn: conn.close()

    msg = (f"✅ <b>PURCHASE SUCCESSFUL!</b>\n━━━━━━━━━━━━━━━━━━\n"
           f"📦 <b>Panel:</b> {html.escape(str(prod[6]))}\n📁 <b>Panel Name:</b> {html.escape(str(prod[8]))}\n"
           f"⏱ <b>Package:</b> {html.escape(str(prod[0]))}\n💸 <b>Amount Deducted:</b> {fmt_curr(final_price)}\n"
           f"📱 <b>Device Limit:</b> {html.escape(str(prod[5]))}\n🚀 <b>Delivered From:</b> AdminShops API\n━━━━━━━━━━━━━━━━━━\n"
           f"🔑 <b>Your Exclusive Key:</b>\n<code>{html.escape(delivered_key)}</code>")
    await target_message.edit_text(msg, reply_markup=back_kb("menu_shop"), disable_web_page_preview=True, parse_mode='HTML')

# ==============================================================================
# 15. USER DASHBOARD, FILES, VIP, RESELLER, ORDERS, PROFILE
# ==============================================================================

@dp.callback_query(F.data == "menu_vip_dash")
async def vip_dashboard(call: CallbackQuery):
    u = db_query("SELECT balance, is_vip, vip_since FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
    is_vip = bool(u[1])
    status_str = "🟢 Active (Lifetime)" if is_vip else "🔴 Not Subscribed"
    text = get_ui_text("vip_menu", vip_status=status_str)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if is_vip:
        text += f"\n📅 <b>Member Since:</b> {u[2]}\n\nEnjoy your permanent 15% discount!"
    else:
        text += f"\n\n💳 <b>Your Current Balance:</b> {fmt_curr(u[0])}\n"
        if u[0] >= VIP_PRICE_INR: kb.inline_keyboard.append([InlineKeyboardButton(text=f"✅ Purchase VIP for {fmt_curr(VIP_PRICE_INR)}", callback_data="execute_vip_upgrade", style="success")])
        else:
            kb.inline_keyboard.append([InlineKeyboardButton(text=f"❌ Need {fmt_curr(VIP_PRICE_INR)} to Upgrade", callback_data="ignore_stock_click", style="danger")])
            kb.inline_keyboard.append([InlineKeyboardButton(text="💳 Add Balance Now", callback_data="menu_add_balance", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "execute_vip_upgrade")
async def execute_vip_upgrade(call: CallbackQuery):
    now_date = datetime.now().strftime("%Y-%m-%d")
    try:
        with pg_connect() as conn:
            conn.execute("PRAGMA busy_timeout=15000")
            cur = conn.execute(
                "UPDATE users SET balance=balance-?, is_vip=1, vip_since=? "
                "WHERE user_id=? AND COALESCE(is_vip,0)=0 AND COALESCE(balance,0)>=?",
                (VIP_PRICE_INR, now_date, call.from_user.id, VIP_PRICE_INR))
            upgraded = cur.rowcount == 1
    except PostgresError:
        logger.exception("VIP upgrade transaction failed for user %s", call.from_user.id)
        return await call.answer("❌ Could not complete the upgrade. Please try again.", show_alert=True)
    if not upgraded:
        current = db_query("SELECT balance, is_vip FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
        if current and current[1]:
            return await call.answer("⚠️ You are already a VIP Member!", show_alert=True)
        return await call.answer(f"❌ You need at least {fmt_curr(VIP_PRICE_INR)} in your wallet.", show_alert=True)
    log_activity(call.from_user.id, "UPGRADED_VIP")
    try:
        await bot.send_message(ADMIN_ID, f"🌟 <b>NEW VIP UPGRADE</b>\n👤 User ID: <code>{call.from_user.id}</code>", parse_mode='HTML')
    except Exception:
        logger.exception("Could not notify admin about VIP upgrade")
    await call.answer("🎉 Upgrade Successful! You are now a VIP Member.", show_alert=True)
    await vip_dashboard(call)

@dp.callback_query(F.data == "menu_reseller_dash")
async def reseller_dashboard(call: CallbackQuery):
    u = db_query("SELECT balance, is_reseller, reseller_since, total_saved FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
    status_check = db_query("SELECT value FROM settings WHERE key='reseller_system_status'", fetchone=True)
    system_status = status_check[0] if status_check else "ON"
    setup_fee = safe_float(get_setting("reseller_setup_fee", "200.0"))
    min_balance = safe_float(get_setting("reseller_min_balance", "500.0"))
    if u[1]: 
        text = (f"{get_emoji('shield_icon')} <b><u>— RESELLER DASHBOARD —</u></b> {get_emoji('shield_icon')}\n\n🟢 <b>Status:</b> Active\n📅 <b>Since:</b> {u[2]}\n{get_emoji('money_icon')} <b>Total Saved:</b> {fmt_curr(u[3])}\n\n🎉 You are enjoying exclusive wholesale prices on all products!")
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]])
        await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')
        return
    if system_status == "OFF": return await call.answer("⚠️ Wholesale / Reseller registrations are currently closed by Admin.", show_alert=True)
    text = (f"⚡ <b><u>— BECOME A RESELLER —</u></b> ⚡\n\nUpgrade your account to access wholesale <b>Reseller Prices</b>!\n\n📋 <b>Requirements to Upgrade:</b>\n1️⃣ Must have a minimum balance of <b>{fmt_curr(min_balance)}</b>.\n2️⃣ A one-time setup fee of <b>{fmt_curr(setup_fee)}</b> will be deducted.\n\n💳 <b>Your Current Balance:</b> {fmt_curr(u[0])}\n")
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if u[0] >= min_balance: kb.inline_keyboard.append([InlineKeyboardButton(text=f"✅ Pay {fmt_curr(setup_fee)} & Become Reseller", callback_data="execute_reseller_upgrade", style="success")])
    else:
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"❌ Insufficient Balance (Need {fmt_curr(min_balance)})", callback_data="ignore_stock_click", style="danger")])
        kb.inline_keyboard.append([InlineKeyboardButton(text="💳 Add Balance", callback_data="menu_add_balance", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "execute_reseller_upgrade")
async def execute_reseller_upgrade(call: CallbackQuery):
    setup_fee = safe_float(get_setting("reseller_setup_fee", "200.0"))
    min_balance = safe_float(get_setting("reseller_min_balance", "500.0"))
    if not math.isfinite(setup_fee) or setup_fee < 0 or not math.isfinite(min_balance) or min_balance < setup_fee:
        return await call.answer("⚠️ Reseller pricing is misconfigured. Please contact admin.", show_alert=True)
    try:
        with pg_connect() as conn:
            conn.execute("PRAGMA busy_timeout=15000")
            cur = conn.execute(
                "UPDATE users SET balance=balance-?, is_reseller=1, reseller_since=?, account_type='Reseller' "
                "WHERE user_id=? AND COALESCE(is_reseller,0)=0 AND COALESCE(balance,0)>=?",
                (setup_fee, datetime.now().strftime("%Y-%m-%d"), call.from_user.id, min_balance))
            upgraded = cur.rowcount == 1
    except PostgresError:
        logger.exception("Reseller upgrade transaction failed for user %s", call.from_user.id)
        return await call.answer("❌ Could not complete the upgrade. Please try again.", show_alert=True)
    if not upgraded:
        current = db_query("SELECT balance, is_reseller FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
        if current and current[1]:
            return await call.answer("⚠️ You are already a Reseller!", show_alert=True)
        return await call.answer(f"❌ You need a minimum wallet balance of {fmt_curr(min_balance)}.", show_alert=True)
    log_activity(call.from_user.id, "UPGRADED_RESELLER")
    try:
        await bot.send_message(ADMIN_ID, f"👑 <b>NEW RESELLER UPGRADE</b>\n👤 User ID: <code>{call.from_user.id}</code>", parse_mode='HTML')
    except Exception:
        logger.exception("Could not notify admin about reseller upgrade")
    await call.answer("🎉 Upgrade Successful! Welcome to the Reseller tier.", show_alert=True)
    await reseller_dashboard(call)

@dp.callback_query(F.data == "menu_orders")
async def my_orders(call: CallbackQuery):
    orders = db_query("SELECT product_name, delivered_key, purchase_date, price_paid FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10", (call.from_user.id,), fetchall=True)
    if not orders: return await call.message.edit_text("🧾 You haven't made any purchases yet. Your vault is empty.", reply_markup=back_kb(), parse_mode='HTML')
    text = "🧾 <b><u>— YOUR RECENT ORDERS (LAST 10) —</u></b> 🧾\n\n"
    for o in orders: text += f"📦 <b>{html.escape(str(o[0] or ''))}</b> ({fmt_curr(o[3])})\n🔑 <code>{html.escape(str(o[1] or ''))}</code>\n📅 <i>{html.escape(str(o[2] or ''))}</i>\n━━━━━━━━━━━━━━━━\n"
    await call.message.edit_text(text, reply_markup=back_kb(), parse_mode='HTML')

def transaction_page_markup(prefix: str, page: int, total: int, per_page: int = 10):
    pages=max(1,(total+per_page-1)//per_page)
    row=[]
    if page>0: row.append(InlineKeyboardButton(text="⬅️ Previous",callback_data=f"{prefix}_{page-1}"))
    row.append(InlineKeyboardButton(text=f"{page+1}/{pages}",callback_data="noop"))
    if page+1<pages: row.append(InlineKeyboardButton(text="Next ➡️",callback_data=f"{prefix}_{page+1}"))
    return InlineKeyboardMarkup(inline_keyboard=[row,[InlineKeyboardButton(text="BACK",callback_data="back_main",style="danger")]])


@dp.callback_query(F.data.startswith("my_transactions_"))
async def my_transactions(call: CallbackQuery):
    page=max(0,int(call.data.rsplit("_",1)[1])); per=10; uid=call.from_user.id
    count=db_query("SELECT (SELECT COUNT(*) FROM transactions WHERE user_id=?) + (SELECT COUNT(*) FROM product_payment_orders WHERE user_id=?) + (SELECT COUNT(*) FROM orders WHERE user_id=?)",(uid,uid,uid),fetchone=True)
    total=int(count[0] if count else 0)
    rows=db_query("SELECT ts,label,amount,status,ref FROM ("
        "SELECT timestamp AS ts, 'WALLET TOP-UP' AS label, amount_inr AS amount, status, order_id AS ref FROM transactions WHERE user_id=? "
        "UNION ALL SELECT created_at AS ts, 'UPI PRODUCT: ' || COALESCE(product_name,'Product') AS label, amount_inr AS amount, status, order_id AS ref FROM product_payment_orders WHERE user_id=? "
        "UNION ALL SELECT EXTRACT(EPOCH FROM TO_TIMESTAMP(purchase_date,'YYYY-MM-DD HH24:MI:SS'))::BIGINT AS ts, 'WALLET PURCHASE: ' || COALESCE(product_name,'Product') AS label, price_paid AS amount, 'success' AS status, ('ORDER-' || id::TEXT) AS ref FROM orders WHERE user_id=?"
        ") AS tx ORDER BY ts DESC LIMIT ? OFFSET ?",(uid,uid,uid,per,page*per),fetchall=True) or []
    text=f"🧾 <b>Transaction History</b> — {total} records\n\n"
    if not rows: text += "No transactions found."
    for ts,label,amount,status,ref in rows:
        dt=datetime.fromtimestamp(int(ts or 0)).strftime("%d-%m-%Y %H:%M") if ts else "—"
        text+=f"<b>{html.escape(str(label))}</b>\n{fmt_curr(amount)} • {html.escape(str(status).upper())}\n<code>{html.escape(str(ref))}</code> • <i>{dt}</i>\n\n"
    await call.message.edit_text(text,reply_markup=transaction_page_markup("my_transactions",page,total),parse_mode="HTML")


@dp.callback_query(F.data.startswith("admin_transactions_"))
async def admin_transactions(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return await call.answer("Not allowed",show_alert=True)
    page=max(0,int(call.data.rsplit("_",1)[1])); per=10
    count=db_query("SELECT (SELECT COUNT(*) FROM transactions) + (SELECT COUNT(*) FROM product_payment_orders) + (SELECT COUNT(*) FROM orders)",fetchone=True)
    total=int(count[0] if count else 0)
    rows=db_query("SELECT ts,user_id,label,amount,status,ref FROM ("
        "SELECT timestamp AS ts,user_id,'WALLET TOP-UP' AS label,amount_inr AS amount,status,order_id AS ref FROM transactions "
        "UNION ALL SELECT created_at AS ts,user_id,'UPI PRODUCT: ' || COALESCE(product_name,'Product') AS label,amount_inr AS amount,status,order_id AS ref FROM product_payment_orders "
        "UNION ALL SELECT EXTRACT(EPOCH FROM TO_TIMESTAMP(purchase_date,'YYYY-MM-DD HH24:MI:SS'))::BIGINT AS ts,user_id,'WALLET PURCHASE: ' || COALESCE(product_name,'Product') AS label,price_paid AS amount,'success' AS status,('ORDER-' || id::TEXT) AS ref FROM orders"
        ") AS tx ORDER BY ts DESC LIMIT ? OFFSET ?",(per,page*per),fetchall=True) or []
    text=f"💳 <b>All Transactions</b> • {total} total\n\n"
    for ts,uid,label,amount,status,ref in rows:
        dt=datetime.fromtimestamp(int(ts or 0)).strftime("%d-%m-%Y %H:%M") if ts else "—"
        text+=f"<b>{html.escape(str(label))}</b>\nUser: <code>{uid}</code> • {fmt_curr(amount)} • {html.escape(str(status).upper())}\n<code>{html.escape(str(ref))}</code> • {dt}\n\n"
    await call.message.edit_text(text,reply_markup=transaction_page_markup("admin_transactions",page,total),parse_mode="HTML")


@dp.callback_query(F.data.startswith("admin_pending_orders_"))
async def admin_pending_orders(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return await call.answer("Not allowed",show_alert=True)
    page=max(0,int(call.data.rsplit("_",1)[1])); per=10
    rows=db_query("SELECT order_id,user_id,product_name,amount_inr,expires_at FROM product_payment_orders WHERE status='pending' ORDER BY created_at DESC LIMIT ? OFFSET ?",(per,page*per),fetchall=True) or []
    count=db_query("SELECT COUNT(*) FROM product_payment_orders WHERE status='pending'",fetchone=True); total=int(count[0] if count else 0)
    text=f"⏳ <b>Pending Product Orders</b> • {total} total\n\n"
    for r in rows: text+=f"User <code>{r[1]}</code> • {html.escape(str(r[2] or 'Product'))} • {fmt_curr(r[3])}\nOrder <code>{html.escape(str(r[0]))}</code>\n\n"
    await call.message.edit_text(text,reply_markup=transaction_page_markup("admin_pending_orders",page,total),parse_mode="HTML")


@dp.callback_query(F.data == "noop")
async def noop_callback(call: CallbackQuery):
    await call.answer()


@dp.callback_query(F.data == "menu_profile")
async def show_profile(call: CallbackQuery):
    try:
        u = db_query("SELECT user_id, first_name, account_type, balance, orders_count, spent, joined_date, is_reseller, reseller_since, total_saved, is_vip FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
        if not u:
            db_query(
                "INSERT INTO users (user_id, first_name, username, joined_date) VALUES (?, ?, ?, ?) ON CONFLICT (user_id) DO NOTHING",
                (call.from_user.id, call.from_user.first_name or "Customer", call.from_user.username or "", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            )
            u = db_query("SELECT user_id, first_name, account_type, balance, orders_count, spent, joined_date, is_reseller, reseller_since, total_saved, is_vip FROM users WHERE user_id=?", (call.from_user.id,), fetchone=True)
        if not u:
            await call.answer("Profile is temporarily unavailable. Please try again.", show_alert=True)
            return
    except Exception:
        logger.exception("Could not load profile for user %s", call.from_user.id)
        await call.answer("Could not open your profile. Please try again.", show_alert=True)
        return
    acc_type_display = []
    if u[7]: acc_type_display.append(f"{get_emoji('reseller')} Reseller")
    if u[10]: acc_type_display.append(f"{get_emoji('vip')} VIP")
    type_str = " | ".join(acc_type_display) if acc_type_display else f"{get_emoji('regular_user')} Regular User"
    text = (
        f"{get_emoji('grid_id')} <b><u>— YOUR SECURE PROFILE —</u></b> {get_emoji('grid_id')}\n\n"
        f"{get_emoji('grid_id')} <b>Grid ID:</b> <code>{u[0]}</code>\n"
        f"{get_emoji('name')} <b>Name:</b> {html.escape(str(u[1] or ''))}\n"
        f"{get_emoji('account_level')} <b>Account Level:</b> {type_str}\n\n"
        f"{get_emoji('wallet_left')} <b>— Wallet —</b> {get_emoji('wallet_right')}\n"
        f"{get_emoji('wallet_left')} <b>Current Balance:</b> {fmt_curr(u[3])} {get_emoji('wallet_right')}\n\n"
        f"{get_emoji('global_stats')} <b>— Global Statistics —</b>\n"
        f"{get_emoji('total_orders')} <b>Total Orders:</b> {u[4]}\n"
        f"{get_emoji('total_spent')} <b>Total Spent:</b> {fmt_curr(u[5])}\n"
    )
    if u[7]:
        text += f"{get_emoji('shield_icon')} <b>— RESELLER METRICS —</b> {get_emoji('shield_icon')}\n{get_emoji('money_icon')} <b>Total Saved via Reseller:</b> {fmt_curr(u[9])}\n\n"
    text += f"{get_emoji('joined_grid')} <b>Joined Grid:</b> {u[6]}\n\n"

    # Purchase history is shown directly inside Profile.
    orders = db_query(
        "SELECT delivered_key FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (call.from_user.id,), fetchall=True
    )
    text += "🧾 <b><u>— PURCHASE HISTORY —</u></b> 🧾\n\n"
    if orders:
        for o in orders:
            text += f"🔑 <code>{html.escape(str(o[0] or ''))}</code>\n"
    else:
        text += "📭 <i>No purchases yet.</i>\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="Redeem Promo Code",
            callback_data="redeem_coupon",
            icon_custom_emoji_id=get_emoji_icon('redeem_icon'),
            style="success"
        )],
        [InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    try:
        await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')
    except Exception:
        logger.exception("Profile message edit failed for user %s", call.from_user.id)
        await call.message.answer(text, reply_markup=kb, parse_mode='HTML')
    await call.answer()

@dp.callback_query(F.data == "redeem_coupon")
async def redeem_coupon_start(call: CallbackQuery, state: FSMContext):
    await call.message.edit_text("🎟 <b>Please enter your VIP / Promo redeem code below:</b>", reply_markup=back_kb("menu_profile"), parse_mode='HTML')
    await state.set_state(UserStates.wait_for_redeem)

@dp.message(UserStates.wait_for_redeem)
async def process_redeem(m: Message, state: FSMContext):
    code = (m.text or "").strip().upper()
    user_id = m.from_user.id
    if not code or len(code) > 64:
        await m.answer("❌ Please enter a valid promo code.", reply_markup=main_menu_kb(user_id), parse_mode='HTML')
        await state.clear()
        return
    outcome = "invalid"
    amount = 0.0
    try:
        with pg_connect() as conn:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM redeemed WHERE user_id=? AND code=?", (user_id, code)).fetchone():
                outcome = "used"
            else:
                coupon = conn.execute("SELECT amount, uses_left FROM coupons WHERE code=?", (code,)).fetchone()
                if coupon and int(coupon[1] or 0) > 0:
                    amount = safe_float(coupon[0])
                    if amount > 0 and math.isfinite(amount):
                        cur = conn.execute("UPDATE coupons SET uses_left=uses_left-1 WHERE code=? AND uses_left>0", (code,))
                        if cur.rowcount == 1:
                            cur = conn.execute("UPDATE users SET balance=COALESCE(balance,0)+? WHERE user_id=?", (amount, user_id))
                            if cur.rowcount == 1:
                                conn.execute("INSERT INTO redeemed (user_id, code) VALUES (?, ?)", (user_id, code))
                                outcome = "success"
                            else:
                                raise RuntimeError("User account not found during coupon redemption")
                        else:
                            outcome = "exhausted"
                    else:
                        outcome = "invalid_amount"
                elif coupon:
                    outcome = "exhausted"
            conn.commit()
    except Exception:
        logger.exception("Atomic coupon redemption failed for user %s", user_id)
        outcome = "error"
    if outcome == "success":
        log_activity(user_id, "PROMO_REDEEMED", f"Code: {code}, Amount: {amount}")
        await m.answer(f"🎉 <b>Success!</b>\nSafely added {fmt_curr(amount)} to your balance!", reply_markup=main_menu_kb(user_id), parse_mode='HTML')
        try:
            user_info = db_query("SELECT first_name FROM users WHERE user_id=?", (user_id,), fetchone=True)
            uname = html.escape(str(user_info[0] if user_info else "Unknown User"))
            await bot.send_message(ADMIN_ID, f"🎟 <b>PROMO CODE REDEEMED!</b>\n👤 User: {uname} (<code>{user_id}</code>)\n🔖 Code: <b>{html.escape(code)}</b>\n💵 Amount: {fmt_curr(amount)}", parse_mode='HTML')
        except Exception:
            logger.exception("Could not notify admin about coupon redemption")
    else:
        messages = {
            "used": "❌ You have already redeemed this code.",
            "exhausted": "❌ This code's usage limit has been fully claimed.",
            "invalid_amount": "❌ This coupon has an invalid credit amount. Contact admin.",
            "error": "❌ Could not redeem the code right now. Please try again.",
            "invalid": "❌ Invalid or expired code.",
        }
        await m.answer(messages.get(outcome, messages["invalid"]), reply_markup=main_menu_kb(user_id), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "menu_how_to")
async def tutorial_system(call: CallbackQuery):
    video_link_query = db_query("SELECT value FROM settings WHERE key='how_to_video'", fetchone=True)
    video_link = video_link_query[0] if video_link_query and video_link_query[0] != 'None' else None
    text = (f"{get_emoji('tutorial')} <b><u>— TUTORIALS & GUIDE —</u></b> {get_emoji('tutorial')}\n\n1️⃣ Add funds via <b>Add Balance</b>\n2️⃣ Navigate to <b>Product Store</b>\n3️⃣ Choose your desired Panel and Package validity.\n4️⃣ The Key and Installation APK link will be instantly provided.")
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if video_link: kb.inline_keyboard.append([InlineKeyboardButton(text="Watch Full Video Tutorial", url=video_link, icon_custom_emoji_id=get_emoji_icon("tutorial"), style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "menu_support")
async def support_center(call: CallbackQuery):
    telegram_link = get_setting("support_telegram", "https://t.me/YourSupport")
    whatsapp_link = get_setting("support_whatsapp", "https://wa.me/YourNumber")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Contact on Telegram", url=telegram_link, icon_custom_emoji_id=get_emoji_icon("telegram"), style="primary")],
        [InlineKeyboardButton(text="Contact on WhatsApp", url=whatsapp_link, icon_custom_emoji_id=get_emoji_icon("whatsapp"), style="primary")],
        [InlineKeyboardButton(text="🎫 Open New Ticket", callback_data="open_ticket", style="primary"), InlineKeyboardButton(text="📋 My Open Tickets", callback_data="my_tickets", style="primary")], 
        [InlineKeyboardButton(text="BACK", callback_data="back_main", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text(f"{get_emoji('telegram')}{get_emoji('whatsapp')} <b><u>— PREMIUM SUPPORT CENTER —</u></b>\n\nContact us via Telegram or WhatsApp for instant help, or open a support ticket for admin assistance.", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "my_tickets")
async def view_my_tickets(call: CallbackQuery):
    tickets = db_query("SELECT id, message, status, created_at FROM tickets WHERE user_id=? ORDER BY id DESC LIMIT 5", (call.from_user.id,), fetchall=True)
    if not tickets: return await call.message.edit_text("📋 You do not have any active or previous support tickets.", reply_markup=back_kb("menu_support"), parse_mode='HTML')
    text = "📋 <b><u>— Your Recent Tickets —</u></b> 📋\n\n"
    for t in tickets:
        status_icon = "🟢" if t[2] == 'Open' else "🔴"
        text += f"🎫 <b>Ticket #{t[0]}</b> | Status: {status_icon} <b>{html.escape(str(t[2]))}</b>\n📅 <i>{html.escape(str(t[3]))}</i>\n📝 <i>{html.escape(str(t[1] or '')[:80])}...</i>\n\n"
    await call.message.edit_text(text, reply_markup=back_kb("menu_support"), parse_mode='HTML')

@dp.callback_query(F.data == "open_ticket")
async def open_ticket_start(call: CallbackQuery, state: FSMContext):
    await call.message.edit_text("📝 <b>Please type your issue/message below in detail:</b>", reply_markup=back_kb("menu_support"), parse_mode='HTML')
    await state.set_state(UserStates.wait_for_ticket)

@dp.message(UserStates.wait_for_ticket)
async def process_ticket(m: Message, state: FSMContext):
    db_query("INSERT INTO tickets (user_id, message, created_at) VALUES (?, ?, ?)", (m.from_user.id, m.text, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    await m.answer("✅ <b>Ticket Submitted Successfully!</b> Admins will reply soon.", reply_markup=main_menu_kb(m.from_user.id), parse_mode='HTML')
    try: await bot.send_message(ADMIN_ID, f"🚨 <b>NEW SUPPORT TICKET</b>\nFrom: <code>{m.from_user.id}</code>\nMsg: {html.escape(m.text or '')}", parse_mode='HTML')
    except: pass
    log_activity(m.from_user.id, "OPENED_TICKET")
    await state.clear()

# ==============================================================================
# 18. ADMIN PANEL
# ==============================================================================
@dp.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    if ADMIN_ID <= 0 or message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await message.answer("⚙️ <b>Advanced Admin Terminal</b>\n<i>Authorized Access Granted.</i>", reply_markup=admin_kb(), parse_mode='HTML')

@dp.callback_query(F.data == "admin_panel_back")
async def back_to_admin(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await call.message.edit_text("⚙️ <b>Advanced Admin Terminal</b>\n<i>Authorized Access Granted.</i>", reply_markup=admin_kb(), parse_mode='HTML')

@dp.callback_query(F.data == "admin_toggle_vip_sys")
async def toggle_vip_sys(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    res = db_query("SELECT value FROM settings WHERE key='vip_status'", fetchone=True)
    current = res[0] if res else 'OFF'
    new_status = 'ON' if current == 'OFF' else 'OFF'
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('vip_status', ?)", (new_status,))
    await call.message.edit_reply_markup(reply_markup=admin_kb())

@dp.callback_query(F.data == "admin_user_control_start")
async def admin_user_control_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Download Full User List", callback_data="admin_download_userlist", style="success")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text("💻 <b>User Control Terminal</b>\n\n✏️ Enter the <b>User ID</b> or <b>@Username</b> you want to investigate or manage:\n\n👇 <b>OR</b> download the full user CSV format list:", reply_markup=kb, parse_mode='HTML')
    await state.set_state(AdminStates.manage_target_user)

@dp.callback_query(F.data == "admin_download_userlist")
async def admin_download_userlist(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    users = db_query("SELECT username, user_id, phone, balance, orders_count, is_vip, is_reseller FROM users", fetchall=True)
    if not users: return await call.answer("❌ No users found in the database.", show_alert=True)
    file_content = "FULL DATABASE DUMP\n" + "="*100 + "\n"
    for u in users:
        uname = u[0] if u[0] else "No_Username"
        uid = u[1]
        phone = u[2] if u[2] else "No_Phone"
        bal = u[3]
        orders = u[4]
        vip_status = "YES" if u[5] else "NO"
        res_status = "YES" if u[6] else "NO"
        file_content += f"UID: {uid} | UNAME: {uname} | PHONE: {phone} | BAL: ₹{bal:.2f} | BUY: {orders} | VIP: {vip_status} | RES: {res_status}\n"
    doc = BufferedInputFile(file_content.encode('utf-8'), filename=f"DB_{datetime.now().strftime('%Y%m%d')}.txt")
    await call.message.answer_document(document=doc, caption="📋 <b>Database export complete.</b>", parse_mode='HTML')
    await call.answer()

@dp.message(AdminStates.manage_target_user)
async def process_user_lookup(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    target = m.text.strip()
    if target.startswith('@'): target = target[1:]
    loader_msg = await hacker_loading(m, "Querying User Database")
    user_q = db_query("SELECT user_id, first_name, username, balance, is_reseller, orders_count, spent, joined_date, is_banned, warnings, is_vip FROM users WHERE user_id=? OR LOWER(username)=LOWER(?)", (target, target), fetchone=True)
    if not user_q: return await loader_msg.edit_text("❌ Target not found in the grid. Check ID/Username syntax.", reply_markup=admin_back_kb(), parse_mode='HTML')
    u_id, u_name, u_user, bal, is_res, orders, spent, joined, is_banned, warnings, is_vip = user_q
    await state.update_data(target_u_id=u_id)
    status_emoji = "🔴 BANNED" if is_banned else "🟢 ACTIVE"
    tags = []
    if is_res: tags.append("👑 Reseller")
    if is_vip: tags.append("🌟 VIP")
    type_str = " | ".join(tags) if tags else "👤 Regular"
    text = (f"🛡 <b><u>USER CONTROL TERMINAL</u></b> 🛡\n━━━━━━━━━━━━━━━━━━\n📛 <b>Name:</b> {u_name} (@{u_user})\n🆔 <b>ID:</b> <code>{u_id}</code>\n📊 <b>Status:</b> {status_emoji}\n🔰 <b>Type:</b> {type_str}\n⚠️ <b>Warnings Issued:</b> {warnings}\n━━━━━━━━━━━━━━━━━━\n💰 <b>Wallet Balance:</b> {fmt_curr(bal)}\n📦 <b>Orders:</b> {orders} | 💸 <b>Total Spent:</b> {fmt_curr(spent)}\n📅 <b>Joined:</b> {joined}")
    ban_btn_text = "Unban ✅" if is_banned else "Ban 🚫"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Add Funds ➕", callback_data=f"usrctrl_add_{u_id}", style="success"), InlineKeyboardButton(text="Minus Funds ➖", callback_data=f"usrctrl_min_{u_id}", style="danger")],
        [InlineKeyboardButton(text=ban_btn_text, callback_data=f"usrctrl_ban_{u_id}", style="danger"), InlineKeyboardButton(text="Warn User ⚠️", callback_data=f"usrctrl_warn_{u_id}", style="danger")],
        [InlineKeyboardButton(text="Give VIP 🌟" if not is_vip else "Remove VIP 🚫", callback_data=f"usrctrl_vip_{u_id}", style="success")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await loader_msg.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("usrctrl_"))
async def handle_user_actions(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    action = call.data.split("_")[1]
    u_id = int(call.data.split("_")[2])
    await state.update_data(target_u_id=u_id)
    if action == "ban":
        current_status = db_query("SELECT is_banned FROM users WHERE user_id=?", (u_id,), fetchone=True)[0]
        if current_status == 0:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✅ Yes, Ban", callback_data=f"confirm_ban_{u_id}", style="danger"), InlineKeyboardButton(text="❌ Cancel", callback_data="admin_user_control_start", style="danger")]
            ])
            await call.message.edit_text(f"⚠️ Are you sure you want to <b>BAN</b> user <code>{u_id}</code>?", reply_markup=kb, parse_mode='HTML')
            await state.set_state(AdminStates.confirm_ban)
        else:
            db_query("UPDATE users SET is_banned=0 WHERE user_id=?", (u_id,))
            await call.answer("✅ User unbanned successfully!", show_alert=True)
            m = call.message; m.text = str(u_id); await process_user_lookup(m, state)
    elif action == "vip":
        current_status = db_query("SELECT is_vip FROM users WHERE user_id=?", (u_id,), fetchone=True)[0]
        if current_status == 1:
            db_query("UPDATE users SET is_vip=0 WHERE user_id=?", (u_id,))
            await call.answer("✅ VIP Removed!", show_alert=True)
        else:
            db_query("UPDATE users SET is_vip=1, vip_since=? WHERE user_id=?", (datetime.now().strftime("%Y-%m-%d"), u_id))
            await call.answer("✅ VIP Granted!", show_alert=True)
        m = call.message; m.text = str(u_id); await process_user_lookup(m, state)
    elif action == "add":
        await call.message.edit_text("💰 Enter the amount to <b>ADD</b> to this user's wallet:", reply_markup=admin_back_kb(), parse_mode='HTML')
        await state.set_state(AdminStates.wait_for_add_money)
    elif action == "min":
        await call.message.edit_text("💸 Enter the amount to <b>DEDUCT</b> from this user's wallet:", reply_markup=admin_back_kb(), parse_mode='HTML')
        await state.set_state(AdminStates.wait_for_minus_money)
    elif action == "warn":
        await call.message.edit_text("⚠️ Type the strict warning message you want to send directly to this user:", reply_markup=admin_back_kb(), parse_mode='HTML')
        await state.set_state(AdminStates.wait_for_warning)

@dp.callback_query(F.data.startswith("confirm_ban_"))
async def confirm_ban(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    u_id = int(call.data.split("_")[2])
    db_query("UPDATE users SET is_banned=1 WHERE user_id=?", (u_id,))
    await call.answer("🔴 User has been banned!", show_alert=True)
    await state.clear()
    m = call.message; m.text = str(u_id); await process_user_lookup(m, state)

@dp.message(AdminStates.wait_for_add_money)
async def exec_add_money(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        amt = float(m.text)
        data = await state.get_data()
        u_id = data['target_u_id']
        db_query("UPDATE users SET balance = balance + ? WHERE user_id=?", (amt, u_id))
        await m.answer(f"✅ Successfully added {fmt_curr(amt)} to target <code>{u_id}</code>.", reply_markup=admin_kb(), parse_mode='HTML')
        try: await bot.send_message(u_id, f"💰 <b>Wallet Top-up!</b>\nAdmin has manually added {fmt_curr(amt)} to your wallet.", parse_mode='HTML')
        except: pass
        await state.clear()
    except ValueError: await m.answer("❌ Critical Error: Input must be a valid number.")

@dp.message(AdminStates.wait_for_minus_money)
async def exec_minus_money(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        amt = float(m.text)
        data = await state.get_data()
        u_id = data['target_u_id']
        db_query("UPDATE users SET balance = balance - ? WHERE user_id=?", (amt, u_id))
        await m.answer(f"✅ Successfully deducted {fmt_curr(amt)} from target <code>{u_id}</code>.", reply_markup=admin_kb(), parse_mode='HTML')
        await state.clear()
    except ValueError: await m.answer("❌ Critical Error: Input must be a valid number.")

@dp.message(AdminStates.wait_for_warning)
async def exec_warn_user(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    u_id = data['target_u_id']
    warn_text = m.text
    db_query("UPDATE users SET warnings = warnings + 1 WHERE user_id=?", (u_id,))
    await m.answer(f"✅ Official warning dispatched to <code>{u_id}</code>.", reply_markup=admin_kb(), parse_mode='HTML')
    try: await bot.send_message(u_id, f"⚠️ <b>OFFICIAL WARNING FROM SYSTEM ADMIN:</b>\n\n{warn_text}\n\n<i>Subsequent infractions may lead to an automated grid ban.</i>", parse_mode='HTML')
    except: pass
    await state.clear()

# ==============================================================================
# 19. ADMIN STATISTICS
# ==============================================================================
@dp.callback_query(F.data == "admin_view_stats")
async def admin_dashboard_stats(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    t_users = db_query("SELECT COUNT(*) FROM users", fetchone=True)[0]
    t_resellers = db_query("SELECT COUNT(*) FROM users WHERE is_reseller=1", fetchone=True)[0]
    t_vip = db_query("SELECT COUNT(*) FROM users WHERE is_vip=1", fetchone=True)[0]
    t_prods = db_query("SELECT COUNT(*) FROM products", fetchone=True)[0]
    t_rev = db_query("SELECT SUM(spent) FROM users", fetchone=True)[0] or 0.0
    today_str = datetime.now().strftime("%Y-%m-%d")
    msg = (f"📊 <b><u>GRID INTELLIGENCE DASHBOARD</u></b> 📊\n━━━━━━━━━━━━━━━━━━\n👥 <b>Total Grid Users:</b> {t_users}\n👑 <b>Wholesale Resellers:</b> {t_resellers}\n🌟 <b>Elite VIP Members:</b> {t_vip}\n━━━━━━━━━━━━━━━━━━\n📦 <b>Active Products:</b> {t_prods}\n⚡ <b>Fulfillment:</b> AdminShops API only\n💰 <b>Total Gross Revenue:</b> {fmt_curr(t_rev)}\n━━━━━━━━━━━━━━━━━━")
    await call.message.edit_text(msg, reply_markup=admin_back_kb(), parse_mode='HTML')

# ==============================================================================
# 20. ADMIN PRODUCT MANAGEMENT
# ==============================================================================

@dp.callback_query(F.data == "admin_bulk_products")
async def bulk_products_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for cat in FIXED_CATEGORIES:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=cat, callback_data=f"bulkprod_cat_{cat}", style="primary")
        ])
    kb.inline_keyboard.append([
        InlineKeyboardButton(text="Cancel", callback_data="admin_panel_back", style="danger")
    ])
    await state.clear()
    await call.message.edit_text(
        "📥 <b>Bulk Product Import</b>\n\n"
        "Choose one category for this import. Then paste all product rows together.",
        reply_markup=kb, parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data.startswith("bulkprod_cat_"))
async def bulk_products_category(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    category = call.data.split("bulkprod_cat_", 1)[1]
    await state.clear()
    db_query("INSERT INTO categories (name, created_at) VALUES (?, ?) ON CONFLICT (name) DO NOTHING",
             (category, int(time.time())))
    # Keep old products visible and include newly created empty parent groups.
    db_query("INSERT INTO product_groups (category,name,is_active,created_at) SELECT DISTINCT category,panel_name,1,0 FROM products WHERE category=? AND COALESCE(panel_name,'')<>'' ON CONFLICT (category,name) DO NOTHING", (category,))
    groups = db_query(
        "SELECT g.name, COUNT(p.id) FROM product_groups g LEFT JOIN products p ON p.category=g.category AND p.panel_name=g.name AND p.is_active=1 WHERE g.category=? AND g.is_active=1 GROUP BY g.name ORDER BY g.name",
        (category,), fetchall=True) or []
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for group, count in groups:
        label = f"{group} ({count} plans)"
        kb.inline_keyboard.append([InlineKeyboardButton(text=label[:60], callback_data=f"prodgroup_{category}|{group}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="➕ Add New Product", callback_data=f"newprod_{category}", style="success")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="⬅ Categories", callback_data="admin_add_prod", style="danger")])
    await call.message.edit_text(f"📁 <b>{html.escape(category)}</b>\nChoose a product or add a new product.", reply_markup=kb, parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("newprod_"))
async def new_product_group(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    category = call.data[len("newprod_"):]
    await state.clear()
    await state.update_data(new_group_category=category)
    await state.set_state(AdminStates.create_product_group)
    await call.message.edit_text(
        f"➕ <b>Add New Product in {html.escape(category)}</b>\n\nSend product name, for example <code>DRIP WIRE</code>.\n\nAfter creating it, open the product to Rename, Add Plan, or Delete Product.",
        reply_markup=admin_back_kb(), parse_mode="HTML")
    await call.answer()


@dp.message(AdminStates.create_product_group)
async def save_new_product_group(message: Message, state: FSMContext):
    if ADMIN_ID <= 0 or message.from_user.id != ADMIN_ID: return
    data = await state.get_data()
    name = " ".join((message.text or "").strip().split())
    category = data.get("new_group_category")
    if not name or len(name) > 80:
        return await message.answer("❌ Product name must be between 1 and 80 characters.")
    try:
        db_query("INSERT INTO product_groups (category,name,is_active,created_at) VALUES (?,?,1,?) ON CONFLICT (category,name) DO UPDATE SET is_active=1",
                 (category, name, int(time.time())))
    except Exception:
        logger.exception("Could not create product group")
        return await message.answer("❌ Could not create product. Please try again.")
    await state.clear()
    await message.answer(
        f"✅ Product <b>{html.escape(name)}</b> created.\nChoose Add Plan to add AdminShops PID and prices.",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 Open Product", callback_data=f"prodgroup_{category}|{name}", style="success")],
            [InlineKeyboardButton(text="⬅ Back to Category", callback_data=f"bulkprod_cat_{category}", style="primary")]
        ]))


@dp.callback_query(F.data.startswith("prodgroup_"))
async def open_product_group(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    payload = call.data[len("prodgroup_"):]
    category, _, group = payload.partition("|")
    rows = db_query("SELECT id,name,product_pid,duration_string,price_inr,reseller_price FROM products WHERE category=? AND COALESCE(panel_name,'')=? AND is_active=1 ORDER BY id",
                    (category, group), fetchall=True) or []
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for row in rows:
        kb.inline_keyboard.append([InlineKeyboardButton(
            text=f"{row[3] or row[1]} | ₹{row[4]}",
            callback_data=f"plan_{row[0]}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="✏️ Rename Product", callback_data=f"renamegrp_{category}|{group}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="➕ Add Plan", callback_data=f"addplan_{category}|{group}", style="success")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="🗑 Delete Product", callback_data=f"groupdel_confirm_{category}|{group}", style="danger")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="⬅ Back", callback_data=f"bulkprod_cat_{category}", style="danger")])
    await call.message.edit_text(f"📦 <b>{html.escape(group or 'Unnamed Product')}</b>\nSelect a plan to edit.", reply_markup=kb, parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("addplan_"))
async def add_plan_to_group(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    category, _, group = call.data[len("addplan_"):].partition("|")
    await state.update_data(bulk_category=category, product_group=group)
    await state.set_state(AdminStates.bulk_prod_rows)
    await call.message.edit_text(
        "➕ <b>Add Plan</b>\nPaste rows for this product:\n"
        "<code>PID,product_name,duration,customer_price,reseller_price</code> or "
        "<code>PID,product_name,duration,customer_price</code>\n"
        "You can paste multiple rows. Reseller price omitted = <b>Not Set</b>.",
        reply_markup=admin_back_kb(), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("groupdel_confirm_"))
async def confirm_delete_product_group(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    category, _, group = call.data[len("groupdel_confirm_"):].partition("|")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Yes, Delete Product", callback_data=f"groupdel_do_{category}|{group}", style="danger")],
        [InlineKeyboardButton(text="Cancel", callback_data=f"prodgroup_{category}|{group}", style="primary")]
    ])
    await call.message.edit_text(
        f"⚠️ Delete product <b>{html.escape(group)}</b>?\nAll its plans will be hidden from the store. Existing orders and transaction history will remain safe.",
        reply_markup=kb, parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("groupdel_do_"))
async def delete_product_group(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    category, _, group = call.data[len("groupdel_do_"):].partition("|")
    db_query("UPDATE products SET is_active=0 WHERE category=? AND panel_name=?", (category, group))
    db_query("UPDATE product_groups SET is_active=0 WHERE category=? AND name=?", (category, group))
    await call.answer("Product deleted")
    # Return to the selected category.
    groups = db_query("SELECT g.name, COUNT(p.id) FROM product_groups g LEFT JOIN products p ON p.category=g.category AND p.panel_name=g.name AND p.is_active=1 WHERE g.category=? AND g.is_active=1 GROUP BY g.name ORDER BY g.name", (category,), fetchall=True) or []
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for name, count in groups:
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{name} ({count} plans)"[:60], callback_data=f"prodgroup_{category}|{name}", style="primary")])
    kb.inline_keyboard.extend([[InlineKeyboardButton(text="➕ Add New Product", callback_data=f"newprod_{category}", style="success")], [InlineKeyboardButton(text="⬅ Categories", callback_data="admin_add_prod", style="danger")]])
    await call.message.edit_text(f"📁 <b>{html.escape(category)}</b>\nProduct deleted. Select another product or add a new one.", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("plan_"))
async def plan_detail(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    plan_id = int(call.data.split("_",1)[1])
    p = db_query("SELECT id,panel_name,name,product_pid,duration_string,price_inr,reseller_price,category FROM products WHERE id=?",
                 (plan_id,), fetchone=True)
    if not p: return await call.answer("Plan not found", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Edit Customer Price", callback_data=f"planedit_{plan_id}_price")],
        [InlineKeyboardButton(text="Edit Reseller Price", callback_data=f"planedit_{plan_id}_rprice")],
        [InlineKeyboardButton(text="Edit PID", callback_data=f"planedit_{plan_id}_pid")],
        [InlineKeyboardButton(text="Delete Plan", callback_data=f"plandel_{plan_id}", style="danger")],
        [InlineKeyboardButton(text="Back", callback_data=f"prodgroup_{p[7]}|{p[1] or ''}")]])
    await call.message.edit_text(
        f"📦 <b>{html.escape(str(p[1] or p[2]))}</b>\nPlan: {html.escape(str(p[4] or p[2]))}\n"
        f"PID: <code>{p[3] or 'Missing'}</code>\nCustomer: ₹{p[5]}\n"
        f"Reseller: {'Not Set' if not p[6] or float(p[6])<=0 else '₹'+str(p[6])}",
        reply_markup=kb, parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data.startswith("planedit_"))
async def plan_edit_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    _, pid, field = call.data.split("_")
    await state.update_data(edit_plan_id=int(pid), edit_plan_field=field)
    await state.set_state(AdminStates.edit_plan_value)
    label = {"price":"customer price","rprice":"reseller price","pid":"AdminShops PID"}[field]
    await call.message.edit_text(f"Send new {label}. Send 0 for reseller price to reset it to Not Set.", reply_markup=admin_back_kb())
    await call.answer()


@dp.message(AdminStates.edit_plan_value)
async def plan_edit_save(message: Message, state: FSMContext):
    if ADMIN_ID <= 0 or message.from_user.id != ADMIN_ID: return
    data = await state.get_data()
    field = data.get("edit_plan_field")
    raw = (message.text or "").strip()
    try:
        if field == "pid":
            if not raw.isdigit() or int(raw) <= 0: raise ValueError()
            col, value = "product_pid", raw
        else:
            value = float(raw)
            if value < 0 or (field == "price" and value == 0): raise ValueError()
            col = "price_inr" if field == "price" else "reseller_price"
        db_query(f"UPDATE products SET {col}=? WHERE id=?", (value, data["edit_plan_id"]))
        await message.answer("✅ Plan updated.")
    except Exception:
        await message.answer("❌ Invalid value. Try again.")
        return
    await state.clear()


@dp.callback_query(F.data.startswith("plandel_"))
async def delete_plan(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    plan_id = int(call.data.split("_",1)[1])
    db_query("UPDATE products SET is_active=0 WHERE id=?", (plan_id,))
    await call.answer("Plan deleted")
    await call.message.edit_text("🗑 Plan deleted. Reopen the product to see remaining plans.")


@dp.callback_query(F.data.startswith("renamegrp_"))
async def rename_group_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID: return
    category, _, old = call.data[len("renamegrp_"):].partition("|")
    await state.update_data(rename_category=category, rename_old=old)
    await state.set_state(AdminStates.rename_product_group)
    await call.message.edit_text("Send the new product name. This renames all plans in this product.", reply_markup=admin_back_kb())
    await call.answer()


@dp.message(AdminStates.rename_product_group)
async def rename_group_save(message: Message, state: FSMContext):
    if ADMIN_ID <= 0 or message.from_user.id != ADMIN_ID: return
    data = await state.get_data()
    new_name = (message.text or "").strip()
    if not new_name or len(new_name)>80: return await message.answer("Enter a product name up to 80 characters.")
    db_query("UPDATE products SET panel_name=? WHERE category=? AND COALESCE(panel_name,'')=?",
             (new_name, data["rename_category"], data["rename_old"]))
    db_query("UPDATE product_groups SET name=? WHERE category=? AND name=?",
             (new_name, data["rename_category"], data["rename_old"]))
    await state.clear()
    await message.answer("✅ Product renamed.")


@dp.message(AdminStates.bulk_prod_rows)
async def bulk_products_import(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    raw = (m.text or "").strip()
    if not raw:
        await m.answer("❌ Please paste at least one product row.")
        return

    data = await state.get_data()
    category = data.get("bulk_category")
    if not category:
        await m.answer("❌ Category missing. Open Add Product and select the category again.")
        return
    # Keep category records in sync with legacy products and avoid false FSM-expired errors.
    db_query("INSERT INTO categories (name, created_at) VALUES (?, ?) ON CONFLICT (name) DO NOTHING",
             (category, int(time.time())))

    conn = pg_connect()
    added, errors = [], []
    try:
        cur = conn.cursor()
        for line_no, raw_line in enumerate(raw.splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue
            if line.lower().startswith("pid,"):
                continue
            parts = [x.strip() for x in line.split(",")]
            if len(parts) not in (4, 5):
                errors.append(f"Line {line_no}: expected 4 or 5 comma-separated values")
                continue
            pid, product_name, duration, customer_raw = parts[:4]
            reseller_raw = parts[4] if len(parts) == 5 else ""
            try:
                api_pid = str(int(pid))
                customer_price = float(customer_raw)
                if customer_price <= 0:
                    raise ValueError("customer price must be greater than zero")
                reseller_price = float(reseller_raw) if reseller_raw else 0.0
                if reseller_raw and reseller_price <= 0:
                    raise ValueError("reseller price must be greater than zero or leave it blank")
                if not product_name or not duration:
                    raise ValueError("product_name and duration are required")
            except Exception as exc:
                errors.append(f"Line {line_no}: {html.escape(str(exc))}")
                continue

            # Existing schema: product_name -> panel_name; duration -> package name/duration.
            selected_group = data.get("product_group") or product_name
            cur.execute("INSERT INTO product_groups (category,name,is_active,created_at) VALUES (?,?,1,?) ON CONFLICT (category,name) DO UPDATE SET is_active=1",
                        (category, selected_group, int(time.time())))
            cur.execute(
                "INSERT INTO products "
                "(category, panel_name, name, price_inr, reseller_price, stock, apk_link, validity, "
                "device_limit, product_pid, duration_string, key_type) "
                "VALUES (?, ?, ?, ?, ?, 0, '', ?, '1 Device', ?, ?, 'V2')",
                (category, selected_group, duration, customer_price, reseller_price,
                 duration, api_pid, duration)
            )
            added.append(f"{api_pid} — {product_name} — {duration}")

        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("Bulk product import failed")
        await m.answer("❌ Import failed due to a database error. No rows were saved.")
        return
    finally:
        conn.close()

    await state.clear()
    summary = f"✅ <b>Bulk import complete</b>\nAdded: <b>{len(added)}</b>"
    if added:
        summary += "\n\n" + "\n".join(f"• {html.escape(x)}" for x in added[:30])
        if len(added) > 30:
            summary += f"\n… and {len(added)-30} more"
    if errors:
        summary += "\n\n⚠️ <b>Skipped rows:</b>\n" + "\n".join(f"• {x}" for x in errors[:20])
        if len(errors) > 20:
            summary += f"\n… and {len(errors)-20} more"
    await m.answer(summary, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅ Back to Category", callback_data=f"bulkprod_cat_{category}", style="primary")],
        [InlineKeyboardButton(text="Admin Home", callback_data="admin_panel_back", style="danger")]
    ]))


@dp.callback_query(F.data == "admin_categories")
async def admin_categories(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID: return await call.answer("Not allowed", show_alert=True)
    rows=db_query("SELECT id,name FROM categories ORDER BY name",fetchall=True) or []
    text="🗂 <b>Category Management</b>\n\n" + ("\n".join(f"{r[0]}. {html.escape(str(r[1]))}" for r in rows) if rows else "No categories yet.")
    kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➕ Add Category",callback_data="admin_add_category",style="success")],[InlineKeyboardButton(text="BACK",callback_data="admin_panel_back",style="danger")]])
    await call.message.edit_text(text,reply_markup=kb,parse_mode="HTML")


@dp.callback_query(F.data.in_({"admin_add_category", "admin_add_category_from_product"}))
async def admin_add_category_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID: return await call.answer("Not allowed", show_alert=True)
    await state.update_data(return_to_product=(call.data == "admin_add_category_from_product"))
    await state.set_state(AdminStates.add_category_name)
    await call.message.edit_text("Send the new category name (2–40 characters).",reply_markup=admin_back_kb())


@dp.message(AdminStates.add_category_name)
async def admin_add_category_save(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    name=" ".join((message.text or "").strip().upper().split())
    if len(name)<2 or len(name)>40:
        return await message.answer("Category name must be 2–40 characters. Try again.")
    data=await state.get_data(); back_to_product=bool(data.get("return_to_product"))
    try:
        db_query("INSERT INTO categories (name,created_at) VALUES (?,?) ON CONFLICT (name) DO NOTHING",(name,int(time.time())))
    except Exception:
        logger.exception("Category save failed")
        return await message.answer("Could not save category. Please try again.")
    await state.clear()
    if back_to_product:
        await message.answer(f"✅ Category <b>{html.escape(name)}</b> added. Select it to continue adding the product:",parse_mode="HTML",reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=name,callback_data=f"bulkprod_cat_{name}",style="success")],[InlineKeyboardButton(text="Back to Categories",callback_data="admin_add_prod",style="primary")]]))
    else:
        await message.answer(f"✅ Category <b>{html.escape(name)}</b> saved.",reply_markup=admin_kb(),parse_mode="HTML")


@dp.callback_query(F.data == "admin_add_prod")
async def add_prod_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await state.clear()
    cats = db_query("SELECT name FROM categories ORDER BY name", fetchall=True) or []
    names = [str(x[0]) for x in cats] or list(FIXED_CATEGORIES)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📁 {cat}", callback_data=f"bulkprod_cat_{cat}", style="primary")]
        for cat in names
    ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="➕ Add New Category", callback_data="admin_add_category_from_product", style="success")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back", callback_data="admin_panel_back", style="danger")])
    await call.message.edit_text("📦 <b>Product Categories</b>\nSelect a category to manage its products.", reply_markup=kb, parse_mode="HTML")
    await call.answer()

@dp.callback_query(F.data.startswith("addprod_cat_"))
async def add_prod_category_selected(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    category = call.data.split("addprod_cat_", 1)[1]
    await state.update_data(cat=category)
    await call.message.edit_text(f"<b>Step 2:</b> Enter <b>PANEL NAME</b>\n(e.g., 'MST PANEL', 'DRIP PANEL'):", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_panel_name)

@dp.message(AdminStates.add_prod_panel_name)
async def add_prod_panel_name(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(panel_name=m.text)
    await m.answer("<b>Step 3:</b> Enter <b>PACKAGE DURATION/DATE NAME</b>\n(e.g., '7 Days', '1 Month'):", parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_name)

@dp.message(AdminStates.add_prod_name)
async def add_prod_name(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(name=m.text)
    await m.answer("⏳ Enter Time Validity String (e.g., '24 Hours'):", parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_validity)

@dp.message(AdminStates.add_prod_validity)
async def add_prod_validity(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(validity=m.text)
    await m.answer("📱 Enter strict Device Enforcement Limit (e.g., '1 Device HWID'):", parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_device_limit)

@dp.message(AdminStates.add_prod_device_limit)
async def add_prod_device_limit(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(device_limit=m.text)
    await m.answer("💰 Enter standard **User Price** in Rupees (₹) (e.g., 500):", parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_price)

@dp.message(AdminStates.add_prod_price)
async def add_prod_price(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        await state.update_data(price=float(m.text))
        await m.answer("👑 Enter wholesale **Reseller Price** in Rupees (₹) (e.g., 300):", parse_mode='HTML')
        await state.set_state(AdminStates.add_prod_reseller_price)
    except ValueError: await m.answer("❌ Invalid input datatype! Must be numerical.")

@dp.message(AdminStates.add_prod_reseller_price)
async def add_prod_reseller_price(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        await state.update_data(reseller_price=float(m.text))
        await m.answer("🔗 Enter direct APK/Payload Download Link (or type 'none' to omit):", parse_mode='HTML')
        await state.set_state(AdminStates.add_prod_apk)
    except ValueError: await m.answer("❌ Invalid input datatype! Must be numerical.")

@dp.message(AdminStates.add_prod_apk)
async def add_prod_apk(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(apk="" if m.text.lower() == 'none' else m.text)
    await m.answer(
        "🔌 <b>Step:</b> Enter the <b>AdminShops Product ID</b> for this package.\n"
        "(Use the exact <code>product_id</code> shown in AdminShops /catalog. Used for live key generation.)\n"
        "A valid numeric PID is required. Local-key-only products are not supported.",
        parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_pid)

@dp.message(AdminStates.add_prod_pid)
async def add_prod_pid(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    pid = m.text.strip()
    if not pid.isdigit() or int(pid) <= 0:
        return await m.answer("❌ Invalid PID. Enter the numeric product_id from AdminShops /catalog.")
    await state.update_data(product_pid=pid)
    await m.answer(
        "⏱ <b>Step:</b> Enter a <b>Duration Label</b> for this package (display/reference only).\n"
        "Example: <code>1 Day</code>, <code>7 Days</code>, <code>30 Days</code>. AdminShops uses the numeric product_id, not this label.",
        parse_mode='HTML')
    await state.set_state(AdminStates.add_prod_duration)

@dp.message(AdminStates.add_prod_duration)
async def add_prod_duration(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(duration_string=m.text.strip())
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="V2 / Direct Key (No android_id)", callback_data="keytype_V2", style="primary")],
        [InlineKeyboardButton(text="V1 / Device-Lock (android_id required)", callback_data="keytype_V1", style="primary")],
    ])
    await m.answer("🔐 <b>Step:</b> Select the <b>Key Type</b> for this package:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("keytype_"))
async def add_prod_key_type(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kt = call.data.split("_", 1)[1]
    await state.update_data(key_type=kt)
    data = await state.get_data()
    try:
        _persist_new_product(data, [])
    except Exception:
        logger.exception("API-only product creation failed")
        return await call.message.edit_text("❌ Failed to save product. Please check the logs and try again.", reply_markup=admin_back_kb(), parse_mode='HTML')
    await call.message.edit_text(_new_product_success_text(data, 0, skipped=True),
                                 reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()
    await call.answer("API-only product saved.")


def _persist_new_product(data: Dict[str, Any], keys: Optional[List[str]] = None) -> int:
    """Insert a product mapped to AdminShops. Local keys are intentionally ignored."""
    pid = str(data.get('product_pid') or '').strip()
    if not pid.isdigit() or int(pid) <= 0:
        raise ValueError("A valid AdminShops PID is required for every product.")
    conn = pg_connect()
    try:
        c = conn.cursor()
        c.execute(
            "INSERT INTO products (category, panel_name, name, price_inr, reseller_price, stock, apk_link, validity, device_limit, product_pid, duration_string, key_type) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)",
            (data['cat'], data['panel_name'], data['name'], data['price'], data['reseller_price'],
             data['apk'], data['validity'], data['device_limit'],
             pid, data.get('duration_string', ''), data.get('key_type', 'V2'))
        )
        prod_id = c.lastrowid
        conn.commit()
        return prod_id
    except Exception as e:
        conn.rollback()
        logger.error(f"_persist_new_product failed: {e}")
        raise
    finally:
        conn.close()


def _new_product_success_text(data: Dict[str, Any], stock: int = 0, skipped: bool = True) -> str:
    header = "✅ <b>API-Only Product Saved Successfully!</b>"
    return (
        f"{header}\n\n"
        f"📦 Panel '{data['cat']}' -> Panel Name '{data['panel_name']}' -> Package '{data['name']}'\n"
        f"🔌 AdminShops Product ID: {data.get('product_pid') or '—'} | ⏱ Duration: {data.get('duration_string') or '—'} | 🔐 Type: {data.get('key_type', 'V2')}\n"
        f"⚡ Fulfillment: AdminShops API only (local keys disabled).\n"
        f"💰 User Price: {fmt_curr(data['price'])} | 👑 Reseller: {fmt_curr(data['reseller_price']) if safe_float(data['reseller_price']) > 0 else 'Not set'}"
    )


@dp.callback_query(F.data == "admin_manage_prods")
async def admin_manage_prods(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    prods = db_query("SELECT id, name, category, panel_name, stock, is_active, product_pid FROM products ORDER BY category, panel_name", fetchall=True)
    if not prods: return await call.message.edit_text("📦 Store Database is completely empty.", reply_markup=admin_back_kb(), parse_mode='HTML')
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for p in prods:
        status_dot = "🟢" if p[5] else "🔴"
        panel_name = p[3] if p[3] is not None else ""
        pid_label = f"PID: {p[6]}" if p[6] else "PID missing"
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{status_dot} [{p[2]}] {panel_name} - {p[1]} ({pid_label})", callback_data=f"admin_view_p_{p[0]}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text("📦 <b>Database Editor: Select Node to modify</b>", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("admin_view_p_"))
async def admin_view_product(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    try:
        p_id = int(call.data.split("_")[3])
        prod = db_query("SELECT * FROM products WHERE id=?", (p_id,), fetchone=True)
        if not prod: return await call.answer("❌ Architecture fault: Node lost!", show_alert=True)
        panel_name = prod[2] if prod[2] is not None else ""
        price_inr = safe_float(prod[4])
        reseller_price = safe_float(prod[5])
        text = (f"📦 <b><u>NODE DEEP DIVE DETAILS</u></b>\n━━━━━━━━━━━━━━━━━━\n<b>ID:</b> <code>{prod[0]}</code>\n<b>Panel Group:</b> {prod[1]}\n<b>Panel Name:</b> {panel_name}\n<b>Package Date/Time:</b> {prod[3]}\n<b>Standard Price:</b> {fmt_curr(price_inr)}\n👑 <b>Wholesale Price:</b> {fmt_curr(reseller_price)}\n<b>Fulfillment:</b> AdminShops API only\n<b>AdminShops PID:</b> <code>{prod[11] or 'Missing'}</code>\n<b>API Duration Label:</b> {prod[12] or '—'}\n<b>Payload Link:</b> {prod[7] if prod[7] else 'None'}\n<b>Time Config:</b> {prod[8]}\n<b>HWID Limit:</b> {prod[9]}\n<b>Visibility:</b> {'Active' if prod[10] else 'Hidden'}\n━━━━━━━━━━━━━━━━━━")
        toggle_btn_text = "Hide Product 👁‍🗨" if prod[10] else "Unhide Product 👁"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Edit Panel Group 🏷️", callback_data=f"edit_p_{p_id}_cat", style="primary"), InlineKeyboardButton(text="Edit Panel Name 🏷️", callback_data=f"edit_p_{p_id}_panel_name", style="primary")],
            [InlineKeyboardButton(text="Edit Package Name ✏️", callback_data=f"edit_p_{p_id}_name", style="primary")],
            [InlineKeyboardButton(text="Edit Price 💰", callback_data=f"edit_p_{p_id}_price", style="primary"), InlineKeyboardButton(text="Edit R-Price 👑", callback_data=f"edit_p_{p_id}_rprice", style="primary")],
            [InlineKeyboardButton(text="Edit Validity ⏳", callback_data=f"edit_p_{p_id}_validity", style="primary"), InlineKeyboardButton(text="Edit Device 📱", callback_data=f"edit_p_{p_id}_device", style="primary")],
            [InlineKeyboardButton(text="Edit APK Link 🔗", callback_data=f"edit_p_{p_id}_apk", style="primary")],
            [InlineKeyboardButton(text="Edit AdminShops PID 🔌", callback_data=f"edit_p_{p_id}_pid", style="primary"), InlineKeyboardButton(text="Edit Duration ⏱", callback_data=f"edit_p_{p_id}_duration", style="primary")],
            [InlineKeyboardButton(text="Edit Key Type 🔐", callback_data=f"edit_p_{p_id}_keytype", style="primary")],
            [InlineKeyboardButton(text=toggle_btn_text, callback_data=f"toggle_p_{p_id}", style="danger")],
            [InlineKeyboardButton(text="Nuke Full Node 🗑", callback_data=f"delete_p_{p_id}", style="danger"), InlineKeyboardButton(text="BACK", callback_data="admin_manage_prods", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
        ])
        await call.message.edit_text(text, reply_markup=kb, disable_web_page_preview=True, parse_mode='HTML')
    except Exception as e:
        logger.error(f"Error in admin_view_product: {e}")
        await call.message.edit_text(f"❌ Error loading product: {str(e)}", reply_markup=admin_back_kb(), parse_mode='HTML')

@dp.callback_query(F.data.startswith("toggle_p_"))
async def admin_toggle_product(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    p_id = int(call.data.split("_")[2])
    current = db_query("SELECT is_active FROM products WHERE id=?", (p_id,), fetchone=True)[0]
    new_val = 0 if current == 1 else 1
    db_query("UPDATE products SET is_active=? WHERE id=?", (new_val, p_id))
    await call.answer("Visibility updated successfully!", show_alert=True)
    await admin_view_product(call)

# ==============================================================================
# FIX: Edit product field – correctly handle different data types and multi-word fields
# ==============================================================================
@dp.callback_query(F.data.startswith("edit_p_"))
async def start_edit_product(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    # Use split with maxsplit=3 to keep field name intact (may contain underscores)
    parts = call.data.split("_", 3)
    if len(parts) < 4:
        return await call.answer("Invalid callback data.", show_alert=True)
    p_id = int(parts[2])
    field = parts[3]
    await state.update_data(edit_p_id=p_id, edit_field=field)
    field_name_map = {'cat': 'New Panel Group/Category Name', 'panel_name': 'New Panel Name', 'name': 'New Package/Date Name', 'price': 'New Standard Price in ₹', 'rprice': 'New Reseller Price in ₹', 'validity': 'New Time Validity String', 'device': 'New HWID Limit String', 'apk': 'New Payload Link (or type "none")', 'pid': 'New numeric AdminShops product_id', 'duration': 'New Duration Label', 'keytype': 'New Key Type (V1/V2)'}
    await call.message.edit_text(f"✏️ Input the required data for: <b>{field_name_map.get(field, field)}</b>", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_new_value)

@dp.message(AdminStates.wait_for_new_value)
async def process_edit_value(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    p_id = data['edit_p_id']; field = data['edit_field']; new_val = m.text.strip()
    
    # Convert price fields to float, others remain strings
    if field in ['price', 'rprice']:
        try:
            new_val = float(new_val)
        except ValueError:
            return await m.answer("❌ Invalid number format. Please enter a valid price (e.g., 500).")
    elif field == 'apk':
        new_val = "" if new_val.lower() == 'none' else new_val
    elif field == 'pid':
        if not new_val.isdigit() or int(new_val) <= 0:
            return await m.answer("❌ Enter a valid numeric AdminShops product_id. Local-only products are disabled.")
    elif field == 'keytype':
        new_val = new_val.upper()
        if new_val not in ('V1', 'V2'):
            return await m.answer("❌ Invalid Key Type. Enter V1 (Device-Lock) or V2 (Direct).")
    # For panel_name, cat, name, validity, device, duration – keep as string
    
    db_col_map = {'cat': 'category', 'panel_name': 'panel_name', 'name': 'name', 'price': 'price_inr', 'rprice': 'reseller_price', 'validity': 'validity', 'device': 'device_limit', 'apk': 'apk_link', 'pid': 'product_pid', 'duration': 'duration_string', 'keytype': 'key_type'}
    db_query(f"UPDATE products SET {db_col_map[field]}=? WHERE id=?", (new_val, p_id))
    await m.answer("✅ <b>Node updated gracefully!</b>", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

# ==============================================================================
# 20C. RESELLER API SETTINGS (global credentials)
# ==============================================================================
@dp.callback_query(F.data == "admin_reseller_api")
async def admin_reseller_api(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    cfg = get_adminshops_config()
    token = cfg["token"] or ""
    masked = (token[:5] + "..." + token[-4:]) if len(token) > 12 else ("Configured" if token and not token.startswith("YOUR_") else "Not configured")
    status = cfg["status"]
    text = ("🔌 <b><u>ADMINSHOPS API SETTINGS</u></b>\n━━━━━━━━━━━━━━━━━━\n"
            f"🌐 <b>Base URL:</b> <code>{html.escape(cfg['base_url'])}</code>\n"
            f"🔑 <b>Bearer Token:</b> <code>{html.escape(masked)}</code>\n"
            f"📡 <b>Status:</b> {'🟢 ON' if status == 'ON' else '🔴 OFF'}\n"
            "🛒 <b>Product mapping:</b> Use AdminShops catalog product_id in each product's PID field\n"
            "━━━━━━━━━━━━━━━━━━\n<i>All new purchases are generated through AdminShops using each product's PID. Local key stock is disabled.</i>")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔑 Set Bearer Token", callback_data="adminshops_edit_token", style="primary")],
        [InlineKeyboardButton(text="💰 Check API Balance", callback_data="adminshops_balance", style="success")],
        [InlineKeyboardButton(text="📚 View API Catalog", callback_data="adminshops_catalog", style="primary")],
        [InlineKeyboardButton(text="🚀 Glory Launches", callback_data="adminshops_glory", style="primary")],
        [InlineKeyboardButton(text=f"Toggle Status ({status})", callback_data="reseller_toggle_status", style="success" if status == 'ON' else "danger")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")],
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "reseller_toggle_status")
async def reseller_toggle_status(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    cur = get_adminshops_config()["status"]
    new_status = "OFF" if cur == "ON" else "ON"
    set_setting("adminshops_api_status", new_status)
    await admin_reseller_api(call)

@dp.callback_query(F.data == "adminshops_edit_token")
async def adminshops_edit_token(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("🔑 Send your AdminShops Bearer API token. It will be stored in the bot database; alternatively set ADMINSHOPS_API_TOKEN in Railway variables.", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_adminshops_token)

@dp.message(AdminStates.wait_for_adminshops_token)
async def save_adminshops_token(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    token = (m.text or "").strip()
    if len(token) < 8 or len(token) > 2048:
        return await m.answer("❌ Token format looks invalid. Please send the Bearer token again.")
    set_setting("adminshops_api_token", token)
    await state.clear()
    await m.answer("✅ AdminShops token saved.", reply_markup=admin_kb(), parse_mode='HTML')

@dp.callback_query(F.data == "adminshops_balance")
async def adminshops_balance_button(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.answer("Checking AdminShops balance...")
    result = await adminshops_get_balance()
    if result.get("ok") is True and isinstance(result.get("data"), dict):
        d = result["data"]
        balance = safe_float(d.get("balance"))
        currency = html.escape(str(d.get("currency") or "INR"))
        # India-only storefront: display the AdminShops balance in INR only.
        await call.message.edit_text(
            f"💰 <b>ADMINSHOPS BALANCE</b>\n\n"
            f"Balance: <b>₹{balance:,.2f} INR</b>",
            reply_markup=admin_back_kb(), parse_mode='HTML'
        )
    else:
        err = result.get("error", {})
        msg = err.get("message") if isinstance(err, dict) else err
        await call.message.edit_text(f"❌ Could not fetch balance: {html.escape(str(msg or 'Unknown API error'))}", reply_markup=admin_back_kb(), parse_mode='HTML')

@dp.callback_query(F.data == "adminshops_glory")
async def adminshops_glory_button(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.answer("Checking Glory launches...")
    result = await adminshops_get_glory()
    launches = result.get("launches") if isinstance(result.get("launches"), list) else []
    if not launches and result.get("ok") is not True:
        err = result.get("error", {})
        msg = err.get("message") if isinstance(err, dict) else err
        return await call.message.edit_text(f"❌ Glory API error: {html.escape(str(msg or 'Unknown API error'))}", reply_markup=admin_back_kb(), parse_mode='HTML')
    lines = ["🚀 <b>ADMINSHOPS GLORY LAUNCHES</b>", "━━━━━━━━━━━━━━━━━━"]
    for launch in launches[:25]:
        if not isinstance(launch, dict):
            continue
        lines.append(
            f"ID: <code>{html.escape(str(launch.get('id', '—')))}</code> | "
            f"State: <b>{html.escape(str(launch.get('state', 'unknown')))}</b>\n"
            f"Guild: <code>{html.escape(str(launch.get('guild_id', '—')))}</code> | "
            f"Price: ₹{safe_float(launch.get('price')):,.2f} | Refunded: {html.escape(str(launch.get('refunded', False)))}"
        )
        if launch.get("detail"):
            lines.append(f"Detail: {html.escape(str(launch.get('detail')))}")
    if not launches:
        lines.append("No Glory launches returned.")
    await call.message.edit_text("\n".join(lines)[:3900], reply_markup=admin_back_kb(), parse_mode='HTML')

@dp.callback_query(F.data == "adminshops_catalog")
async def adminshops_catalog_button(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.answer("Loading AdminShops catalog...")
    result = await adminshops_get_catalog()
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    products = data.get("products") if isinstance(data.get("products"), list) else []
    if result.get("ok") is not True:
        err = result.get("error", {})
        msg = err.get("message") if isinstance(err, dict) else err
        return await call.message.edit_text(f"❌ Catalog error: {html.escape(str(msg or 'Unknown API error'))}", reply_markup=admin_back_kb(), parse_mode='HTML')
    lines = ["📚 <b>ADMINSHOPS CATALOG</b>", "━━━━━━━━━━━━━━━━━━"]
    for item in products[:35]:
        if not isinstance(item, dict):
            continue
        pid = html.escape(str(item.get("product_id", "—")))
        name = html.escape(str(item.get("product_name", "Unnamed product")))
        duration = html.escape(str(item.get("duration", "")))
        price = safe_float(item.get("price"))
        lines.append(f"🆔 <code>{pid}</code> | <b>{name}</b> | {duration} | ₹{price:,.2f} INR")
    if not products:
        lines.append("No products returned by catalog.")
    lines.append("\n<i>Copy the product_id into the PID field when adding/editing a bot product.</i>")
    output = "\n".join(lines)
    await call.message.edit_text(output[:3900], reply_markup=admin_back_kb(), parse_mode='HTML')

@dp.callback_query(F.data.startswith("delete_p_"))
async def admin_delete_product(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    p_id = int(call.data.split("_")[2])
    db_query("DELETE FROM products WHERE id=?", (p_id,))
    db_query("DELETE FROM product_keys WHERE product_id=?", (p_id,))
    await call.answer("Product deleted successfully.", show_alert=True)
    await admin_manage_prods(call)

# ==============================================================================
# 21. ADMIN TICKETS, BROADCAST, COUPONS
# ==============================================================================
@dp.callback_query(F.data == "admin_view_tickets")
async def admin_view_tickets(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    tickets = db_query("SELECT id, user_id, message, created_at FROM tickets WHERE status='Open' LIMIT 1", fetchall=True)
    if not tickets: return await call.answer("✅ Zero pending issues. Grid is clean!", show_alert=True)
    t = tickets[0]
    text = (f"🎫 <b><u>ACTIVE TICKET #{t[0]}</u></b>\n👤 <b>Origin UID:</b> <code>{t[1]}</code>\n📅 <b>Timestamp:</b> {html.escape(str(t[3]))}\n\n📝 <b>Payload:</b>\n{html.escape(str(t[2] or ''))}")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Formulate Reply", callback_data=f"reply_ticket_{t[0]}_{t[1]}", style="primary")],
        [InlineKeyboardButton(text="❌ Force Close Ticket", callback_data=f"close_ticket_{t[0]}", style="danger")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("close_ticket_"))
async def close_ticket(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    ticket_id = call.data.split("_")[2]
    db_query("UPDATE tickets SET status='Closed' WHERE id=?", (ticket_id,))
    await call.answer("✅ Status set to Closed.", show_alert=True)
    await admin_view_tickets(call) 

@dp.callback_query(F.data.startswith("reply_ticket_"))
async def reply_ticket_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    data = call.data.split("_")
    ticket_id, user_id = data[2], data[3]
    await state.update_data(ticket_id=ticket_id, user_id=user_id)
    await call.message.edit_text(f"💬 Formulating reply for node <code>{user_id}</code>.\n\nType your message payload:", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.ticket_reply_msg)

@dp.message(AdminStates.ticket_reply_msg)
async def send_ticket_reply(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    try:
        await bot.send_message(data['user_id'], f"📞 <b>Admin Reply (Ref #{data['ticket_id']}):</b>\n\n{html.escape(m.text or '')}", parse_mode='HTML')
        db_query("UPDATE tickets SET status='Closed' WHERE id=?", (data['ticket_id'],))
        await m.answer("✅ Payload delivered and connection closed successfully.", reply_markup=admin_kb(), parse_mode='HTML')
    except Exception as e: await m.answer(f"❌ Transmission Error: {e}", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_broadcast_btn")
async def admin_broadcast_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("📢 <b>Mass Broadcast Protocol</b>\n\nSend the rich message payload you wish to transmit globally across the grid:", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.broadcast_msg)

@dp.message(AdminStates.broadcast_msg)
async def admin_broadcast_send(message: Message, state: FSMContext):
    if ADMIN_ID <= 0 or message.from_user.id != ADMIN_ID:
        return
    users = db_query("SELECT user_id FROM users", fetchall=True)
    sent, failed = 0, 0
    m = await message.answer("⏳ Broadcast protocol initiated... Do not interrupt.", parse_mode='HTML')
    for u in users:
        try:
            await message.send_copy(chat_id=u[0])
            sent += 1
        except Exception: failed += 1
        await asyncio.sleep(0.06) 
    await m.edit_text(f"✅ <b>Global Broadcast Complete!</b>\n\n🟢 Nodes reached: {sent}\n🔴 Nodes failed/blocked: {failed}", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_create_coupon")
async def admin_create_coupon_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("🎟 Enter a highly secure alphanumeric sequence for the Promo Code:", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.add_coupon_code)

@dp.message(AdminStates.add_coupon_code)
async def admin_coupon_code(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    await state.update_data(code=m.text.strip().upper())
    await m.answer("💰 Enter the monetary reward payload in <b>RUPEES (₹)</b>:", parse_mode='HTML')
    await state.set_state(AdminStates.add_coupon_amount)

@dp.message(AdminStates.add_coupon_amount)
async def admin_coupon_amount(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        await state.update_data(amount=float(m.text)) 
        await m.answer("👥 Enter the exact maximum threshold uses for this code:", parse_mode='HTML')
        await state.set_state(AdminStates.add_coupon_uses)
    except ValueError: await m.answer("❌ Non-numerical data detected. Aborting.")

@dp.message(AdminStates.add_coupon_uses)
async def admin_coupon_uses(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        uses = int(m.text)
        data = await state.get_data()
        db_query("INSERT OR REPLACE INTO coupons (code, amount, uses_left) VALUES (?, ?, ?)", (data['code'], data['amount'], uses))
        await m.answer(f"✅ Protocol <b>{data['code']}</b> encoded!\nReward Vector: {fmt_curr(data['amount'])}\nThreshold Limit: {uses} executions.", reply_markup=admin_kb(), parse_mode='HTML')
        await state.clear()
    except ValueError: await m.answer("❌ Non-numerical data detected. Aborting.")

# ==============================================================================
# 22. ADMIN RESELLER & SPIN SETTINGS
# ==============================================================================
@dp.callback_query(F.data == "admin_reseller_menu")
async def admin_reseller_menu(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    status_check = db_query("SELECT value FROM settings WHERE key='reseller_system_status'", fetchone=True)
    sys_status = status_check[0] if status_check else "ON"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Grant Reseller Rights", callback_data="reseller_make", style="success"), InlineKeyboardButton(text="➖ Revoke Reseller", callback_data="reseller_remove", style="danger")],
        [InlineKeyboardButton(text="📋 Audit Active Resellers", callback_data="reseller_view", style="primary")],
        [InlineKeyboardButton(text=f"{'🟢' if sys_status == 'ON' else '🔴'} Auto-Upgrade System: {sys_status}", callback_data="admin_toggle_reseller_sys", style="success" if sys_status == 'ON' else "danger")], 
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text("👑 <b>Wholesale Reseller Protocols</b>\nSelect administrative action:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "admin_toggle_reseller_sys")
async def toggle_reseller_sys(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    res = db_query("SELECT value FROM settings WHERE key='reseller_system_status'", fetchone=True)
    current = res[0] if res else 'ON'
    new_status = 'OFF' if current == 'ON' else 'ON'
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('reseller_system_status', ?)", (new_status,))
    await admin_reseller_menu(call)

@dp.callback_query(F.data.in_(["reseller_make", "reseller_remove"]))
async def reseller_prompt_id(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    action = call.data
    await state.update_data(reseller_action=action)
    await call.message.edit_text("👤 Identify target node. Input <b>User ID</b> or <b>@username</b>:", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.reseller_manage_id)

@dp.message(AdminStates.reseller_manage_id)
async def process_reseller_manage(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    target = m.text.strip()
    if target.startswith('@'): target = target[1:]
    user_q = db_query("SELECT user_id, first_name FROM users WHERE user_id=? OR LOWER(username)=LOWER(?)", (target, target), fetchone=True)
    if not user_q: return await m.answer("❌ Target completely ghosted. Not in database.", reply_markup=admin_back_kb(), parse_mode='HTML')
    u_id, u_name = user_q[0], user_q[1]
    if data['reseller_action'] == "reseller_make":
        db_query("UPDATE users SET is_reseller=1, reseller_since=?, account_type='Reseller' WHERE user_id=?", (datetime.now().strftime("%Y-%m-%d"), u_id))
        await m.answer(f"✅ Credentials upgraded. <b>{u_name}</b> (<code>{u_id}</code>) has reseller rights.", reply_markup=admin_kb(), parse_mode='HTML')
    else:
        db_query("UPDATE users SET is_reseller=0, account_type='Regular' WHERE user_id=?", (u_id,))
        await m.answer(f"✅ Credentials revoked. <b>{u_name}</b> (<code>{u_id}</code>) is back to regular user.", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "reseller_view")
async def reseller_view(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    resellers = db_query("SELECT user_id, first_name, username FROM users WHERE is_reseller=1", fetchall=True)
    if not resellers: return await call.message.edit_text("📋 Zero active resellers found.", reply_markup=admin_back_kb(), parse_mode='HTML')
    text = "👑 <b><u>ACTIVE RESELLER AUDIT LOG</u></b> 👑\n━━━━━━━━━━━━━━━━━━\n"
    for r in resellers:
        uname = f"(@{r[2]})" if r[2] else ""
        text += f"👤 {r[1]} {uname}\n🆔 <code>{r[0]}</code>\n\n"
    await call.message.edit_text(text, reply_markup=admin_back_kb(), parse_mode='HTML')


@dp.callback_query(F.data == "admin_toggle_bot")
async def toggle_bot(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    res = db_query("SELECT value FROM settings WHERE key='bot_status'", fetchone=True)
    current = res[0] if res else 'ON'
    new_status = 'OFF' if current == 'ON' else 'ON'
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('bot_status', ?)", (new_status,))
    await call.message.edit_reply_markup(reply_markup=admin_kb())


@dp.callback_query(F.data == "admin_set_video")
async def admin_set_video_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("📹 Input direct streaming / YouTube Link for Tutorial system:\n<i>(Or type 'None' to clear registry):</i>", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_howto_video)

@dp.message(AdminStates.wait_for_howto_video)
async def exec_set_video(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    link = m.text.strip()
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('how_to_video', ?)", (link,))
    await m.answer("✅ Routing complete. Video linked.", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()


@dp.callback_query(F.data == "admin_edit_emojis")
async def admin_edit_emojis(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    rows = db_query("SELECT key, value FROM settings WHERE key LIKE 'emoji_%' ORDER BY key", fetchall=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for row in rows:
        key = row[0]
        slot = key.replace("emoji_", "")
        current_id = row[1] if row[1] else "Not set"
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{slot} (ID: {current_id})", callback_data=f"edit_emoji_{slot}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text("🎨 <b>Edit All Emojis</b>\nChoose an emoji slot to change its ID:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("edit_emoji_"))
async def admin_edit_emoji_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    slot = call.data.split("edit_emoji_", 1)[1]
    await state.update_data(emoji_slot=slot)
    current = get_setting(f"emoji_{slot}", "Not set")
    await call.message.edit_text(f"✏️ Enter new emoji ID for <b>{slot}</b>:\nCurrent: {current}\n(Leave empty to reset to default)", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_emoji_slot)

@dp.message(AdminStates.wait_for_emoji_slot)
async def save_emoji_slot(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    slot = data['emoji_slot']
    new_id = m.text.strip()
    if new_id == "":
        db_query("DELETE FROM settings WHERE key=?", (f"emoji_{slot}",))
        await m.answer(f"✅ Reset emoji for '{slot}' to default.", reply_markup=admin_kb(), parse_mode='HTML')
    else:
        if not new_id.isdigit():
            await m.answer("❌ Invalid ID! Must be numeric.", reply_markup=admin_kb(), parse_mode='HTML')
            return
        set_setting(f"emoji_{slot}", new_id)
        await m.answer(f"✅ Emoji for '{slot}' updated to ID {new_id}.", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_edit_ui_menu")
async def admin_edit_ui_menu(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Edit Start Menu Text", callback_data="edit_ui_start", style="primary")],
        [InlineKeyboardButton(text="Edit VIP Menu Text", callback_data="edit_ui_vip", style="primary")],
        [InlineKeyboardButton(text="Edit Add Balance Text", callback_data="edit_ui_add_balance", style="primary")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text("✏️ <b>Edit User Interface Texts</b>\nSelect which text you want to modify:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("edit_ui_"))
async def admin_edit_ui_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    ui_key = call.data.split("_")[2]
    await state.update_data(ui_key=ui_key)
    current_text = get_ui_text(ui_key)
    await call.message.edit_text(f"📝 Send the new text for <b>{ui_key.upper()}</b> menu.\n\nCurrent text:\n{current_text}", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.edit_ui_text)

@dp.message(AdminStates.edit_ui_text)
async def admin_save_ui_text(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    ui_key = data['ui_key']
    new_text = m.text
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (f"ui_{ui_key}", new_text))
    await m.answer(f"✅ UI text <b>{ui_key}</b> updated successfully!", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_edit_reseller_price")
async def admin_edit_reseller_price_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    prods = db_query("SELECT id, name, category, panel_name, reseller_price FROM products ORDER BY category, panel_name", fetchall=True)
    if not prods: return await call.message.edit_text("No products to edit.", reply_markup=admin_back_kb(), parse_mode='HTML')
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for p in prods:
        panel_name = p[3] if p[3] is not None else ""
        r_price = safe_float(p[4])
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{p[2]} - {panel_name} - {p[1]} (₹{r_price:.2f})", callback_data=f"edit_reseller_{p[0]}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text("👑 <b>Edit Reseller Price per Product</b>\nSelect a product to change its wholesale price:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("edit_reseller_"))
async def admin_edit_reseller_price_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    prod_id = int(call.data.split("_")[2])
    await state.update_data(edit_reseller_prod_id=prod_id)
    await call.message.edit_text("💰 Enter the new <b>Reseller Price</b> in Rupees (₹) for this product:", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.edit_reseller_price)

@dp.message(AdminStates.edit_reseller_price)
async def admin_save_reseller_price(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        new_price = float(m.text)
        data = await state.get_data()
        prod_id = data['edit_reseller_prod_id']
        db_query("UPDATE products SET reseller_price=? WHERE id=?", (new_price, prod_id))
        await m.answer(f"✅ Reseller price updated to {fmt_curr(new_price)} for product ID {prod_id}.", reply_markup=admin_kb(), parse_mode='HTML')
        await state.clear()
    except ValueError: await m.answer("❌ Invalid number. Please enter a valid price.")

@dp.callback_query(F.data == "admin_set_reseller_fee")
async def admin_set_reseller_fee(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("💰 Enter the new <b>Reseller Setup Fee</b> in Rupees (₹):\nCurrent: " + get_setting("reseller_setup_fee", "200.0"), reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_reseller_setup_fee)

@dp.message(AdminStates.wait_for_reseller_setup_fee)
async def admin_save_reseller_fee(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        fee = float(m.text)
        set_setting("reseller_setup_fee", str(fee))
        await m.answer(f"✅ Reseller setup fee updated to {fmt_curr(fee)}.", reply_markup=admin_kb(), parse_mode='HTML')
        await state.clear()
    except ValueError: await m.answer("❌ Invalid number. Please enter a valid amount.")

@dp.callback_query(F.data == "admin_set_reseller_min")
async def admin_set_reseller_min(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("💳 Enter the new <b>Minimum Balance</b> required to become reseller (₹):\nCurrent: " + get_setting("reseller_min_balance", "500.0"), reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_reseller_min_balance)

@dp.message(AdminStates.wait_for_reseller_min_balance)
async def admin_save_reseller_min(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    try:
        min_bal = float(m.text)
        set_setting("reseller_min_balance", str(min_bal))
        await m.answer(f"✅ Minimum reseller balance updated to {fmt_curr(min_bal)}.", reply_markup=admin_kb(), parse_mode='HTML')
        await state.clear()
    except ValueError: await m.answer("❌ Invalid number. Please enter a valid amount.")

@dp.callback_query(F.data == "admin_set_support_links")
async def admin_set_support_links(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📞 Set Telegram Link", callback_data="admin_set_telegram", style="primary")],
        [InlineKeyboardButton(text="📱 Set WhatsApp Link", callback_data="admin_set_whatsapp", style="primary")],
        [InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")]
    ])
    await call.message.edit_text("📌 <b>Support Contact Links</b>\nSet the URLs for Telegram and WhatsApp support:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data == "admin_set_telegram")
async def admin_set_telegram(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("✈️ Enter the Telegram contact URL (e.g., https://t.me/YourSupport):", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_support_telegram)

@dp.message(AdminStates.wait_for_support_telegram)
async def save_telegram_link(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    link = m.text.strip()
    set_setting("support_telegram", link)
    await m.answer("✅ Telegram support link updated!", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_set_whatsapp")
async def admin_set_whatsapp(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("📱 Enter the WhatsApp contact URL (e.g., https://wa.me/1234567890):", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_support_whatsapp)

@dp.message(AdminStates.wait_for_support_whatsapp)
async def save_whatsapp_link(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    link = m.text.strip()
    set_setting("support_whatsapp", link)
    await m.answer("✅ WhatsApp support link updated!", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_set_category_emojis")
async def admin_set_category_emojis(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for cat in FIXED_CATEGORIES:
        current = get_setting(f"cat_emoji_{cat}", "Not set")
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{cat} (ID: {current})", callback_data=f"set_cat_emoji_{cat}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text("🎨 <b>Set Category Emojis</b>\nChoose a category to set its custom emoji ID:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("set_cat_emoji_"))
async def admin_set_category_emoji_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    category = call.data.split("set_cat_emoji_", 1)[1]
    await state.update_data(cat_emoji_category=category)
    await call.message.edit_text(f"🎨 Enter the emoji ID for <b>{category}</b>:\n(Leave empty to reset to default)", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_category_emoji)

@dp.message(AdminStates.wait_for_category_emoji)
async def save_category_emoji(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    category = data['cat_emoji_category']
    emoji_id = m.text.strip()
    if emoji_id == "":
        db_query("DELETE FROM settings WHERE key=?", (f"cat_emoji_{category}",))
        await m.answer(f"✅ Reset emoji for {category} to default.", reply_markup=admin_kb(), parse_mode='HTML')
    else:
        if not emoji_id.isdigit():
            await m.answer("❌ Invalid ID! Must be numeric.", reply_markup=admin_kb(), parse_mode='HTML')
            return
        set_setting(f"cat_emoji_{category}", emoji_id)
        await m.answer(f"✅ Emoji set for {category} successfully!", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

@dp.callback_query(F.data == "admin_set_panel_emojis")
async def admin_set_panel_emojis(call: CallbackQuery):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    panels = db_query("SELECT DISTINCT panel_name FROM products WHERE panel_name != '' ORDER BY panel_name", fetchall=True)
    if not panels:
        await call.message.edit_text("No panel names found in products.", reply_markup=admin_back_kb(), parse_mode='HTML')
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for p in panels:
        panel = p[0]
        current = get_setting(f"panel_emoji_{panel}", "Not set")
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{panel} (ID: {current})", callback_data=f"set_panel_emoji_{panel}", style="primary")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Back to Admin", callback_data="admin_panel_back", icon_custom_emoji_id=get_emoji_icon("back"), style="danger")])
    await call.message.edit_text("🖼 <b>Set Panel Emojis</b>\nChoose a panel name to set its custom emoji ID:", reply_markup=kb, parse_mode='HTML')

@dp.callback_query(F.data.startswith("set_panel_emoji_"))
async def admin_set_panel_emoji_prompt(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    panel_name = call.data.split("set_panel_emoji_", 1)[1]
    await state.update_data(panel_emoji_name=panel_name)
    await call.message.edit_text(f"🎨 Enter the emoji ID for panel <b>{panel_name}</b>:\n(Leave empty to reset to default)", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_panel_emoji_id)

@dp.message(AdminStates.wait_for_panel_emoji_id)
async def save_panel_emoji(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    panel_name = data['panel_emoji_name']
    emoji_id = m.text.strip()
    if emoji_id == "":
        db_query("DELETE FROM settings WHERE key=?", (f"panel_emoji_{panel_name}",))
        await m.answer(f"✅ Reset emoji for panel '{panel_name}'.", reply_markup=admin_kb(), parse_mode='HTML')
    else:
        if not emoji_id.isdigit():
            await m.answer("❌ Invalid ID! Must be numeric.", reply_markup=admin_kb(), parse_mode='HTML')
            return
        set_setting(f"panel_emoji_{panel_name}", emoji_id)
        await m.answer(f"✅ Emoji set for panel '{panel_name}'!", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

# ==============================================================================
# 23. ADMIN PAYMENT GATEWAY (DEVENDRA) SETUP
# ==============================================================================
@dp.callback_query(F.data == "admin_setup_devendra")
async def setup_devendra_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    current_token = get_famgateway_token() or "Not set"
    await call.message.edit_text(
        f"⚙️ <b>DEVENDRA PAYMENT GATEWAY SETUP</b>\n\n"
        f"🔑 Current API Token: {current_token[:8] if current_token != 'Not set' else 'Not set'}... (hidden)\n\n"
        f"Send the new <b>DEVENDRA API Token</b>:\n<i>(Type /cancel to abort)</i>",
        reply_markup=admin_back_kb(), parse_mode='HTML'
    )
    await state.set_state(AdminStates.wait_for_devendra_token)

@dp.message(AdminStates.wait_for_devendra_token)
async def setup_devendra_token(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    if m.text == '/cancel':
        await state.clear()
        return await m.answer("Sequence killed.", reply_markup=admin_kb(), parse_mode='HTML')
    token = m.text.strip()
    if len(token) < 8:
        return await m.answer("❌ Invalid API Token! Please send a valid token.", parse_mode='HTML')
    set_setting("devendra_token", token)
    await m.answer(f"✅ <b>DEVENDRA Payment Gateway configured successfully!</b>\n\n🔑 API Token: Saved\n\nGateway is now ready for payments.", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

# ==============================================================================
# 24. ADMIN BINANCE SETUP
# ==============================================================================
@dp.callback_query(F.data == "admin_setup_binance")
async def setup_binance_start(call: CallbackQuery, state: FSMContext):
    if ADMIN_ID <= 0 or call.from_user.id != ADMIN_ID:
        return
    await call.message.edit_text("🪙 <b>CRYPTO NODE INIT: Step 1/3</b>\nInput Master <b>Binance API Key</b>:\n<i>(Type /cancel to halt protocol)</i>", reply_markup=admin_back_kb(), parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_binance_api)

@dp.message(AdminStates.wait_for_binance_api)
async def setup_binance_api(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    if m.text == '/cancel':
        await state.clear()
        return await m.answer("Sequence aborted.", reply_markup=admin_kb(), parse_mode='HTML')
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('binance_api', ?)", (m.text.strip(),))
    await m.answer("🪙 <b>CRYPTO NODE INIT: Step 2/3</b>\nNow inject the highly secure <b>Binance Secret Key</b>:", parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_binance_secret)

@dp.message(AdminStates.wait_for_binance_secret)
async def setup_binance_secret(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('binance_secret', ?)", (m.text.strip(),))
    await m.answer("🪙 <b>CRYPTO NODE INIT: Step 3/3</b>\nFinal variable: Set the public <b>USDT Deposit Address (TRC20/BEP20)</b>\nUsers will broadcast to this ledger:", parse_mode='HTML')
    await state.set_state(AdminStates.wait_for_binance_address)

@dp.message(AdminStates.wait_for_binance_address)
async def setup_binance_address(m: Message, state: FSMContext):
    if ADMIN_ID <= 0 or m.from_user.id != ADMIN_ID:
        return
    db_query("INSERT OR REPLACE INTO settings (key, value) VALUES ('binance_address', ?)", (m.text.strip(),))
    await m.answer("✅ <b>Blockchain node synchronized.</b> Crypto gateway is fully armed.", reply_markup=admin_kb(), parse_mode='HTML')
    await state.clear()

# ==============================================================================
# FamGateway webhook (fast path; polling remains the backup)
# ==============================================================================
async def start_famgateway_webhook_server():
    from aiohttp import web
    import hmac

    async def famgateway_webhook(request):
        raw = await request.read()
        token = get_famgateway_token()
        signature = request.headers.get("x-famgateway-signature", "")
        expected = hmac.new(token.encode("utf-8"), raw, hashlib.sha256).hexdigest() if token else ""
        if not signature or not expected or not hmac.compare_digest(expected, signature):
            return web.Response(status=401, text="Invalid signature")
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                return web.Response(status=400, text="Invalid payload")
            event = str(payload.get("event") or "").lower()
            status = str(payload.get("status") or "").lower()
            if event not in ("payment.success", "") and status not in ("success", "paid", "completed"):
                return web.Response(text="Ignored")
            gateway_order_id = str(payload.get("order_id") or "")
            if not gateway_order_id:
                return web.Response(status=400, text="Missing order id")
            order = db_query("SELECT order_id,amount_inr FROM product_payment_orders WHERE gateway_order_id=? ORDER BY created_at DESC LIMIT 1", (gateway_order_id,), fetchone=True)
            if order:
                local_id, expected_amount = order
                verified_result = await check_devendra_order_status(local_id, gateway_order_id)
                verified = extract_payment_result(verified_result, expected_amount)
                hook_amount = safe_float(payload.get("amount") or payload.get("payable_amount"), 0.0)
                if verified["is_paid"] and gateway_order_identity_matches(verified, gateway_order_id, local_id) and verified["amount_valid"] and abs(verified["amount"]-float(expected_amount)) <= .01 and abs(hook_amount-float(expected_amount)) <= .01:
                    claim = db_query("UPDATE product_payment_orders SET status='paid',fulfillment_status='pending',fulfillment_idempotency_key=?,updated_at=? WHERE order_id=? AND status='pending' RETURNING order_id", (f"devendra-upi-{local_id}",int(time.time()),local_id), fetchone=True)
                    if claim:
                        await fulfill_verified_product_payment(local_id)
                return web.Response(text="OK")

            # Wallet top-ups are handled by the existing auto-verifier; webhook never credits from payload alone.
            return web.Response(text="OK")
        except Exception:
            logger.exception("FamGateway webhook processing failed")
            return web.Response(status=500, text="Webhook processing failed")

    app = web.Application(client_max_size=256 * 1024)
    app.router.add_post("/famgateway/webhook", famgateway_webhook)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info("FamGateway webhook listening on port %s", port)
    return runner


# ==============================================================================
# 25. BOOTSTRAPPING & MAIN
# ==============================================================================
async def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in the environment before starting the bot.")
    if ADMIN_ID <= 0:
        raise RuntimeError("Set a valid numeric ADMIN_ID in the environment before starting the bot.")
    init_db()
    logger.info("Initializing DB structure...")
    migrate_categories()
    webhook_runner = await start_famgateway_webhook_server()
    verifier_task = asyncio.create_task(auto_verify_task(), name="payment-auto-verifier")
    logger.info("DEVENDRA Auto-Verifier Daemon Running in Background.")
    logger.info("🚀 CORE SYSTEM IS FULLY OPERATIONAL...")
    try:
        await dp.start_polling(bot)
    except Exception:
        logger.exception("Critical System Failure in Polling")
        raise
    finally:
        verifier_task.cancel()
        try:
            await verifier_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
        await webhook_runner.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("System shutting down gracefully. Goodbye.")
