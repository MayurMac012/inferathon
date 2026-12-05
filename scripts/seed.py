r"""
Task 9 -- Nashik Wholesale Kirana AI: seed script.

Populates realistic demo data:
  - 60+ FMCG catalog SKUs (Maggi, Parle-G, oils, atta, dal, rice,
    biscuits, detergents, Surf Excel) with Hindi + Marathi aliases.
  - stock rows (normal, low, zero).
  - 15 Nashik-area kirana buyers across 4 delivery routes.
  - credit_ledger rows (healthy accounts, one overdue >30 days).
  - policies: MOV, approval_threshold, route schedule, 5+ schemes.
  - 20+ sample text messages in conversations + messages tables.

Idempotent: deletes all seed rows in FK-safe order before inserting,
so running twice produces identical row counts.

Usage:
    cd d:\luma
    .venv\Scripts\python scripts\seed.py [--db PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from app.db.schema import create_schema


# ---------------------------------------------------------------------------
# DB connection helper
# ---------------------------------------------------------------------------

def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    return conn


# ---------------------------------------------------------------------------
# Idempotent wipe (FK-safe order)
# ---------------------------------------------------------------------------

def _wipe(conn: sqlite3.Connection) -> None:
    """Delete all seed data in FK-safe reverse order."""
    conn.execute("PRAGMA foreign_keys = OFF")
    for table in [
        "agent_traces", "approvals", "order_items", "orders",
        "messages", "conversations", "credit_ledger",
        "stock", "policies", "buyers", "catalog",
    ]:
        conn.execute(f"DELETE FROM {table}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()


# ---------------------------------------------------------------------------
# 9.1  Catalog — 60+ SKUs
# ---------------------------------------------------------------------------

CATALOG_ROWS = [
    # (id, name, category, unit, pack_size, price_per_unit, aliases_json)
    # --- Maggi (noodles) ---
    ("SKU001", "Maggi Noodles 12pk Box", "noodles", "box", "12pk", 120.0,
     '["Maggi", "Maggi 12 wala", "maggi noodles", "magi", "मॅगी", "मॅगी नूडल्स"]'),
    ("SKU002", "Maggi Noodles 24pk Carton", "noodles", "carton", "24pk", 220.0,
     '["Maggi carton", "Maggi 24", "मॅगी कार्टन"]'),
    ("SKU003", "Maggi Masala Noodles 12pk", "noodles", "box", "12pk", 125.0,
     '["Maggi masala", "masala Maggi", "मसाला मॅगी"]'),
    ("SKU004", "Maggi Chicken Noodles 12pk", "noodles", "box", "12pk", 130.0,
     '["Maggi chicken", "chicken Maggi"]'),
    ("SKU005", "Maggi Oats Noodles 8pk", "noodles", "box", "8pk", 90.0,
     '["Maggi oats", "oats wala Maggi"]'),

    # --- Parle-G (biscuits) ---
    ("SKU006", "Parle-G Original 1kg Tin", "biscuits", "tin", "1kg", 55.0,
     '["Parle G", "Parle-G biscuit", "पारले जी", "paarle g"]'),
    ("SKU007", "Parle-G Original 500g Pack", "biscuits", "pack", "500g", 30.0,
     '["Parle G small", "पारले जी छोटा"]'),
    ("SKU008", "Parle Krackjack 400g Pack", "biscuits", "pack", "400g", 35.0,
     '["Krackjack", "crackers"]'),
    ("SKU009", "Parle Hide & Seek 150g", "biscuits", "pack", "150g", 25.0,
     '["Hide and seek", "chocolate biscuit"]'),
    ("SKU010", "Parle Bourbon 150g", "biscuits", "pack", "150g", 22.0,
     '["Bourbon", "bourbon biscuit"]'),

    # --- Sunflower Oil ---
    ("SKU011", "Fortune Sunflower Oil 1L Pouch", "oil", "pouch", "1L", 140.0,
     '["sunflower oil 1L", "Fortune tel", "सूर्यफूल तेल", "tel 1 litre"]'),
    ("SKU012", "Fortune Sunflower Oil 5L Jar", "oil", "jar", "5L", 650.0,
     '["sunflower oil 5L", "Fortune 5 litre", "5 litre tel dabba"]'),
    ("SKU013", "Fortune Sunflower Oil 15L Tin", "oil", "tin", "15L", 1800.0,
     '["sunflower oil 15L", "15 litre tel", "tel 15 litre dabba", "सूर्यफूल तेल 15 लिटर"]'),
    ("SKU014", "Saffola Gold Oil 1L", "oil", "pouch", "1L", 165.0,
     '["Saffola", "saffola 1L", "सफोला तेल"]'),
    ("SKU015", "Saffola Gold Oil 5L Jar", "oil", "jar", "5L", 790.0,
     '["Saffola 5L", "saffola 5 litre"]'),

    # --- Mustard Oil ---
    ("SKU016", "Dhara Mustard Oil 1L", "oil", "pouch", "1L", 160.0,
     '["Dhara tel", "sarso tel", "mohri tel", "मोहरी तेल"]'),
    ("SKU017", "Dhara Mustard Oil 5L", "oil", "jar", "5L", 760.0,
     '["Dhara 5L", "sarso tel 5L"]'),

    # --- Atta ---
    ("SKU018", "Aashirvaad Atta 10kg Bag", "atta", "bag", "10kg", 350.0,
     '["Aashirvaad", "atta 10kg", "gehun aata", "गव्हाचे पीठ", "aata"]'),
    ("SKU019", "Aashirvaad Atta 5kg Bag", "atta", "bag", "5kg", 185.0,
     '["Aashirvaad 5kg", "atta 5kg"]'),
    ("SKU020", "Pillsbury Atta 10kg Bag", "atta", "bag", "10kg", 340.0,
     '["Pillsbury", "pillsbury atta"]'),
    ("SKU021", "MP Chakki Atta 10kg Bag", "atta", "bag", "10kg", 310.0,
     '["Chakki atta", "chakki aata", "chakki gehun"]'),

    # --- Dal ---
    ("SKU022", "Toor Dal 1kg Pack", "dal", "pack", "1kg", 110.0,
     '["Toor dal", "arhar dal", "toovar dal", "तूर डाळ"]'),
    ("SKU023", "Toor Dal 5kg Bag", "dal", "bag", "5kg", 530.0,
     '["Toor dal 5kg", "dal 5kg", "डाळ 5 किलो"]'),
    ("SKU024", "Chana Dal 1kg Pack", "dal", "pack", "1kg", 95.0,
     '["Chana dal", "Bengal gram dal", "चना डाळ"]'),
    ("SKU025", "Moong Dal 1kg Pack", "dal", "pack", "1kg", 120.0,
     '["Moong dal", "mung dal", "मूग डाळ"]'),
    ("SKU026", "Urad Dal 1kg Pack", "dal", "pack", "1kg", 105.0,
     '["Urad dal", "black gram dal", "उडीद डाळ"]'),

    # --- Rice ---
    ("SKU027", "India Gate Basmati 5kg", "rice", "bag", "5kg", 480.0,
     '["India Gate", "basmati rice", "बासमती तांदूळ"]'),
    ("SKU028", "India Gate Basmati 1kg", "rice", "pack", "1kg", 100.0,
     '["India Gate 1kg", "basmati 1kg"]'),
    ("SKU029", "Kolam Rice 5kg Bag", "rice", "bag", "5kg", 240.0,
     '["Kolam", "kolam rice", "कोलम तांदूळ"]'),
    ("SKU030", "Sona Masoori Rice 5kg", "rice", "bag", "5kg", 290.0,
     '["Sona Masoori", "sona masuri", "सोना मसूरी"]'),

    # --- Detergents ---
    ("SKU031", "Surf Excel 1kg Pack", "detergent", "pack", "1kg", 165.0,
     '["Surf Excel", "surf", "कपडे धुण्याची पूड", "kapde dhone ki powder"]'),
    ("SKU032", "Surf Excel 2kg Pack", "detergent", "pack", "2kg", 300.0,
     '["Surf 2kg", "Surf Excel 2kg"]'),
    ("SKU033", "Ariel 1kg Pack", "detergent", "pack", "1kg", 155.0,
     '["Ariel", "ariel 1kg", "ariel powder"]'),
    ("SKU034", "Tide 1kg Pack", "detergent", "pack", "1kg", 110.0,
     '["Tide", "tide powder", "टाइड"]'),
    ("SKU035", "Rin 1kg Pack", "detergent", "pack", "1kg", 85.0,
     '["Rin", "rin powder"]'),
    ("SKU036", "Nirma 1kg Pack", "detergent", "pack", "1kg", 65.0,
     '["Nirma", "nirma powder", "निर्मा"]'),

    # --- Dish wash ---
    ("SKU037", "Vim Bar 200g", "dish_wash", "bar", "200g", 25.0,
     '["Vim", "vim bar", "भांडी घासण्याची वडी"]'),
    ("SKU038", "Vim Liquid 500ml", "dish_wash", "bottle", "500ml", 65.0,
     '["Vim liquid", "dish wash liquid"]'),
    ("SKU039", "Pril Liquid 500ml", "dish_wash", "bottle", "500ml", 70.0,
     '["Pril", "pril liquid"]'),

    # --- Sugar / Salt ---
    ("SKU040", "Sugar 1kg Pack", "grocery", "pack", "1kg", 42.0,
     '["Chini", "sugar", "साखर"]'),
    ("SKU041", "Sugar 5kg Bag", "grocery", "bag", "5kg", 200.0,
     '["Chini 5kg", "sugar 5kg", "साखर 5 किलो"]'),
    ("SKU042", "Salt Iodised 1kg Pack", "grocery", "pack", "1kg", 18.0,
     '["Namak", "salt", "मीठ"]'),

    # --- Spices ---
    ("SKU043", "MDH Haldi 100g", "spices", "pack", "100g", 35.0,
     '["Haldi", "turmeric", "हळद"]'),
    ("SKU044", "MDH Red Chilli 100g", "spices", "pack", "100g", 40.0,
     '["Lal mirch", "red chilli", "लाल मिरची"]'),
    ("SKU045", "Everest Garam Masala 100g", "spices", "pack", "100g", 55.0,
     '["Garam masala", "गरम मसाला"]'),

    # --- Beverages ---
    ("SKU046", "Tata Tea Premium 500g", "tea", "pack", "500g", 165.0,
     '["Tata tea", "chai", "चहा पावडर"]'),
    ("SKU047", "Red Label Tea 250g", "tea", "pack", "250g", 85.0,
     '["Red Label", "red label tea"]'),
    ("SKU048", "Nescafe Classic 50g", "coffee", "jar", "50g", 125.0,
     '["Nescafe", "coffee", "कॉफी"]'),
    ("SKU049", "Bournvita 500g Jar", "health_drink", "jar", "500g", 275.0,
     '["Bournvita", "bournvita 500g", "बोर्नविटा"]'),
    ("SKU050", "Horlicks 500g Jar", "health_drink", "jar", "500g", 285.0,
     '["Horlicks", "horlicks 500g"]'),

    # --- Soap ---
    ("SKU051", "Lux Soap 100g Bar", "soap", "bar", "100g", 28.0,
     '["Lux", "lux soap", "साबण"]'),
    ("SKU052", "Lifebuoy Soap 125g", "soap", "bar", "125g", 25.0,
     '["Lifebuoy", "lifebuoy soap"]'),
    ("SKU053", "Dettol Soap 75g", "soap", "bar", "75g", 35.0,
     '["Dettol", "dettol soap"]'),

    # --- Toothpaste ---
    ("SKU054", "Colgate Total 150g", "toothpaste", "tube", "150g", 90.0,
     '["Colgate", "toothpaste", "टूथपेस्ट"]'),
    ("SKU055", "Pepsodent 150g", "toothpaste", "tube", "150g", 80.0,
     '["Pepsodent", "pepsodent toothpaste"]'),

    # --- Ghee ---
    ("SKU056", "Amul Ghee 1L Tin", "ghee", "tin", "1L", 580.0,
     '["Amul ghee", "ghee", "तूप", "amul toop"]'),
    ("SKU057", "Mother Dairy Ghee 500ml", "ghee", "jar", "500ml", 295.0,
     '["Mother Dairy ghee", "घी 500ml"]'),

    # --- Poha / Semolina ---
    ("SKU058", "Poha (Flattened Rice) 1kg", "grocery", "pack", "1kg", 55.0,
     '["Poha", "chivda", "पोहे"]'),
    ("SKU059", "Semolina (Suji/Rawa) 1kg", "grocery", "pack", "1kg", 45.0,
     '["Suji", "rawa", "semolina", "रवा"]'),

    # --- Coconut Oil ---
    ("SKU060", "Parachute Coconut Oil 500ml", "oil", "bottle", "500ml", 150.0,
     '["Parachute", "coconut oil", "khobra tel", "नारळ तेल"]'),
    ("SKU061", "Parachute Coconut Oil 1L", "oil", "bottle", "1L", 290.0,
     '["Parachute 1L", "coconut oil 1L"]'),

    # --- Jam / Sauce ---
    ("SKU062", "Kissan Mixed Fruit Jam 500g", "grocery", "jar", "500g", 110.0,
     '["Kissan jam", "jam", "जाम"]'),
    ("SKU063", "Maggi Tomato Ketchup 500g", "sauce", "bottle", "500g", 90.0,
     '["Maggi ketchup", "tomato sauce", "टोमॅटो सॉस"]'),

    # --- Namkeen ---
    ("SKU064", "Haldiram Aloo Bhujia 400g", "namkeen", "pack", "400g", 85.0,
     '["Haldiram", "bhujia", "namkeen", "भुजिया"]'),
    ("SKU065", "Kurkure Masala Munch 90g", "namkeen", "pack", "90g", 20.0,
     '["Kurkure", "chips"]'),
]


def seed_catalog(conn: sqlite3.Connection) -> int:
    for row in CATALOG_ROWS:
        conn.execute(
            "INSERT INTO catalog (id, name, category, unit, pack_size, price_per_unit, aliases_json, active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            row,
        )
    conn.commit()
    return len(CATALOG_ROWS)


# ---------------------------------------------------------------------------
# Stock rows
# ---------------------------------------------------------------------------

def seed_stock(conn: sqlite3.Connection) -> int:
    # Assign stock levels: normal (100+), low (<10), zero for a few
    zero_stock = {"SKU005", "SKU009", "SKU039"}
    low_stock = {"SKU002", "SKU013", "SKU023", "SKU060"}

    for row in CATALOG_ROWS:
        sku_id = row[0]
        if sku_id in zero_stock:
            qty = 0.0
        elif sku_id in low_stock:
            qty = 3.0
        else:
            # Vary stock naturally
            idx = int(sku_id[3:])
            qty = float(50 + (idx % 7) * 20)
        conn.execute(
            "INSERT INTO stock (sku_id, qty_available, qty_reserved) VALUES (?, ?, 0.0)",
            (sku_id, qty),
        )
    conn.commit()
    return len(CATALOG_ROWS)


# ---------------------------------------------------------------------------
# 9.2  Buyers — 15 Nashik-area kirana stores
# ---------------------------------------------------------------------------

ROUTES = ["nashik_city", "nashik_road", "igatpuri", "sinnar"]

BUYERS = [
    ("BUY001", "Raju General Store",       "+919876543201", "nashik_city",  50000.0),
    ("BUY002", "Sharma Kirana",            "+919876543202", "nashik_city",  35000.0),
    ("BUY003", "Patil Provision Store",    "+919876543203", "nashik_city",  60000.0),
    ("BUY004", "Laxmi Traders",            "+919876543204", "nashik_road",  40000.0),
    ("BUY005", "Ganesh Kirana Mart",       "+919876543205", "nashik_road",  45000.0),
    ("BUY006", "Sai Provision",            "+919876543206", "nashik_road",  25000.0),
    ("BUY007", "Mahalaxmi Stores",         "+919876543207", "igatpuri",     30000.0),
    ("BUY008", "Trimurti General Store",   "+919876543208", "igatpuri",     20000.0),
    ("BUY009", "Ambika Traders",           "+919876543209", "igatpuri",     55000.0),
    ("BUY010", "Vitthal Kirana",           "+919876543210", "sinnar",       38000.0),
    ("BUY011", "Shivaji Provision Mart",   "+919876543211", "sinnar",       42000.0),
    ("BUY012", "Hanuman Stores",           "+919876543212", "sinnar",       15000.0),
    ("BUY013", "Renuka General Merchants", "+919876543213", "nashik_city",  70000.0),
    ("BUY014", "Om Kirana",                "+919876543214", "nashik_road",  22000.0),
    ("BUY015", "Kalyan Provision Store",   "+919876543215", "igatpuri",     48000.0),
]


def seed_buyers(conn: sqlite3.Connection) -> int:
    for row in BUYERS:
        conn.execute(
            "INSERT INTO buyers (id, name, phone, route_id, credit_limit) VALUES (?, ?, ?, ?, ?)",
            row,
        )
    conn.commit()
    return len(BUYERS)


# ---------------------------------------------------------------------------
# Credit ledger — healthy + one overdue account
# ---------------------------------------------------------------------------

def seed_credit_ledger(conn: sqlite3.Connection) -> int:
    today = date.today()
    rows = [
        # (buyer_id, amount, days_ago, paid)
        # BUY001 — healthy, partial outstanding
        ("BUY001", 5000.0,  10, False),
        ("BUY001", 3000.0,  25, False),
        ("BUY001", 8000.0,   5, True),   # paid
        # BUY002 — clean
        ("BUY002", 2000.0,   3, True),
        # BUY003 — large outstanding but within limit
        ("BUY003", 15000.0, 20, False),
        ("BUY003", 10000.0,  8, False),
        # BUY004 — OVERDUE (>30 days) — credit hold scenario
        ("BUY004", 12000.0, 45, False),   # overdue!
        ("BUY004",  3000.0,  5, False),
        # BUY005 — small outstanding
        ("BUY005",  5000.0, 15, False),
        # BUY010 — fresh account
        ("BUY010",  1000.0,  2, False),
    ]

    for buyer_id, amount, days_ago, paid in rows:
        due = (today - timedelta(days=days_ago)).isoformat()
        paid_at = (today - timedelta(days=days_ago - 2)).isoformat() if paid else None
        conn.execute(
            "INSERT INTO credit_ledger (id, buyer_id, amount, due_date, paid_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), buyer_id, amount, due, paid_at),
        )
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# 9.3  Policies — MOV, approval_threshold, route schedules, schemes
# ---------------------------------------------------------------------------

def seed_policies(conn: sqlite3.Connection) -> int:
    policies = []

    # MOV per route (₹500–₹1500 depending on route)
    for route_id, mov in [
        ("nashik_city", 500.0), ("nashik_road", 750.0),
        ("igatpuri", 1000.0),   ("sinnar", 600.0),
    ]:
        policies.append((str(uuid.uuid4()), route_id, "mov", f"MOV {route_id}",
                          json.dumps({"mov": mov}), 1))

    # Approval threshold per route
    for route_id, threshold in [
        ("nashik_city", 20000.0), ("nashik_road", 15000.0),
        ("igatpuri", 10000.0),    ("sinnar", 12000.0),
    ]:
        policies.append((str(uuid.uuid4()), route_id, "approval_threshold",
                          f"Threshold {route_id}",
                          json.dumps({"threshold": threshold}), 1))

    # Delivery route schedules
    for route_id, days in [
        ("nashik_city", ["Monday", "Wednesday", "Friday"]),
        ("nashik_road", ["Tuesday", "Thursday", "Saturday"]),
        ("igatpuri",    ["Monday", "Thursday"]),
        ("sinnar",      ["Wednesday", "Saturday"]),
    ]:
        policies.append((str(uuid.uuid4()), route_id, "route", f"Route {route_id}",
                          json.dumps({"delivery_days": days}), 1))

    # Scheme 1: Maggi carton discount — buy 10+ boxes, get 5%
    policies.append((str(uuid.uuid4()), "nashik_city", "scheme", "Maggi Carton Scheme",
                      json.dumps({"sku_id": "SKU001", "min_qty": 10.0,
                                  "discount_pct": 5.0, "stackable": False}), 1))

    # Scheme 2: Oil bulk discount — buy 10+ litres (5L jars), get 4%
    policies.append((str(uuid.uuid4()), "nashik_city", "scheme", "Oil Bulk Scheme",
                      json.dumps({"sku_id": "SKU013", "min_qty": 2.0,
                                  "discount_pct": 4.0, "stackable": True}), 1))

    # Scheme 3: Atta bag tier — 3+ bags of 10kg atta, get 3%
    policies.append((str(uuid.uuid4()), "nashik_city", "scheme", "Atta Bag Scheme",
                      json.dumps({"category": "atta", "min_qty": 3.0,
                                  "discount_pct": 3.0, "stackable": True}), 1))

    # Scheme 4: Biscuit volume — 20+ packs any biscuit, get 6%
    policies.append((str(uuid.uuid4()), "nashik_road", "scheme", "Biscuit Volume Scheme",
                      json.dumps({"category": "biscuits", "min_qty": 20.0,
                                  "discount_pct": 6.0, "stackable": False}), 1))

    # Scheme 5: Detergent monthly — 15+ packs any detergent, get 7%
    policies.append((str(uuid.uuid4()), "nashik_road", "scheme", "Detergent Monthly Scheme",
                      json.dumps({"category": "detergent", "min_qty": 15.0,
                                  "discount_pct": 7.0, "stackable": False}), 1))

    # Scheme 6: Parle-G slab — 50+ packs, get 8%
    policies.append((str(uuid.uuid4()), "sinnar", "scheme", "Parle-G Slab Scheme",
                      json.dumps({"sku_id": "SKU006", "min_qty": 50.0,
                                  "discount_pct": 8.0, "stackable": False}), 1))

    for pol in policies:
        conn.execute(
            "INSERT INTO policies (id, route_id, type, name, params_json, active) VALUES (?, ?, ?, ?, ?, ?)",
            pol,
        )
    conn.commit()
    return len(policies)


# ---------------------------------------------------------------------------
# 9.5  Sample text messages (20+)
# ---------------------------------------------------------------------------

SAMPLE_MESSAGES = [
    # (buyer_id, language, body)
    ("BUY001", "hinglish",
     "Maggi 10 box aur sunflower oil 15 litre chahiye bhai"),
    ("BUY001", "hinglish",
     "Ariel 1kg 5 packet do aur surf excel bhi 3 piece"),
    ("BUY002", "english",
     "Please send me 2 cartons of Parle-G and 5 kg Toor dal"),
    ("BUY002", "english",
     "Need Aashirvaad atta 10kg x 3 bags and tata tea 500g x 2"),
    ("BUY003", "marathi",
     "मला मॅगी 10 बॉक्स आणि सूर्यफूल तेल 15 लिटर हवे"),
    ("BUY003", "marathi",
     "5 किलो तूर डाळ आणि 10 किलो गहू आटा पाठवा"),
    ("BUY004", "hinglish",
     "Bhai Maggi 5 box aur namak 10 pkt bhej do"),
    ("BUY004", "hinglish",
     "Haldi 100g 20 pack aur lal mirch bhi same amount"),
    ("BUY005", "english",
     "Order: Sugar 5kg x 4, Salt 1kg x 10, Poha 1kg x 5"),
    ("BUY005", "hinglish",
     "Dettol soap 10 bar aur Lux 20 bar chahiye urgent"),
    ("BUY006", "hinglish",
     "Mujhe India Gate basmati 5kg 4 bag chahiye aur Kissan jam 2 jar"),
    ("BUY007", "marathi",
     "अमूल तूप 1 लिटर 3 टिन आणि बोर्नविटा 500 ग्रॅम 2 जार"),
    ("BUY007", "hinglish",
     "Nescafe classic 50g 10 jar aur bournvita 500g 5 jar"),
    ("BUY008", "english",
     "Kurkure 90g x 20 and Haldirams bhujia 400g x 10 please"),
    ("BUY009", "hinglish",
     "Colgate 150g 12 tube aur pepsodent 150g 8 tube"),
    ("BUY010", "marathi",
     "सर्फ एक्सेल 2 किलो 5 पॅक आणि टाइड 1 किलो 10 पॅक"),
    ("BUY010", "hinglish",
     "Parachute tel 1L 6 bottle aur vim bar 20 piece"),
    ("BUY011", "english",
     "Need Maggi 12pk x 5, Parle-G 1kg x 3, Surf Excel 1kg x 4"),
    ("BUY012", "hinglish",
     "Tel khatam ho gaya — sunflower oil 15 litre 1 tin bhej do ASAP"),
    ("BUY013", "marathi",
     "मला रिन 1 किलो 10 पॅक आणि निर्मा 1 किलो 5 पॅक हवे"),
    ("BUY013", "hinglish",
     "Sona masoori chawal 5kg 3 bag aur Kolam chawal 5kg 2 bag"),
    ("BUY014", "english",
     "Pril liquid 500ml x 8, Vim liquid 500ml x 5, Dettol soap x 15"),
    ("BUY015", "hinglish",
     "Everest garam masala 100g 15 pack aur MDH haldi 100g 10 pack"),
]


def seed_text_messages(conn: sqlite3.Connection) -> int:
    """Insert sample conversations + messages (one conversation per buyer used above)."""
    buyer_phones = {b[0]: b[2] for b in BUYERS}
    created = 0
    for buyer_id, language, body in SAMPLE_MESSAGES:
        phone = buyer_phones.get(buyer_id, "+910000000000")
        # get_or_create conversation
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id FROM conversations WHERE buyer_phone = ?", (phone,)
        ).fetchone()
        if row:
            conv_id = row["id"]
        else:
            conv_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO conversations (id, buyer_phone, language, updated_at) VALUES (?, ?, ?, datetime('now'))",
                (conv_id, phone, language),
            )
        conn.execute(
            "INSERT INTO messages (id, conversation_id, message_id, direction, type, body, created_at) "
            "VALUES (?, ?, ?, 'inbound', 'text', ?, datetime('now'))",
            (str(uuid.uuid4()), conv_id, f"wamid_seed_{uuid.uuid4().hex[:8]}", body),
        )
        created += 1
    conn.commit()
    return created


# ---------------------------------------------------------------------------
# 9.4  Media fixtures stub — seed/media/manifest.json
# ---------------------------------------------------------------------------

def seed_media_manifest() -> Path:
    """Write manifest.json (placeholder media files described in manifest)."""
    media_dir = ROOT / "seed" / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "voice_notes": [
            {"file": "voice_hinglish_maggi.ogg",    "language": "hinglish",
             "transcript": "Maggi 10 box aur sunflower oil 15 litre chahiye",
             "buyer_id": "BUY001"},
            {"file": "voice_marathi_order.ogg",     "language": "marathi",
             "transcript": "मला मॅगी 10 बॉक्स आणि सूर्यफूल तेल 15 लिटर हवे",
             "buyer_id": "BUY003"},
            {"file": "voice_english_dal.ogg",       "language": "english",
             "transcript": "Please send 5kg Toor dal and 10kg Aashirvaad atta",
             "buyer_id": "BUY002"},
        ],
        "chit_images": [
            {"file": "chit_hinglish_list.jpg",      "language": "hinglish",
             "ocr_expected": "Maggi 10 box\nSurf Excel 2kg\nAriel 1kg x 5",
             "buyer_id": "BUY005"},
            {"file": "chit_marathi_mixed.jpg",      "language": "marathi",
             "ocr_expected": "मॅगी 10 बॉक्स\nतूर डाळ 5 किलो",
             "buyer_id": "BUY007"},
            {"file": "chit_english_po.jpg",         "language": "english",
             "ocr_expected": "India Gate 5kg x 2\nSaffola 5L x 1",
             "buyer_id": "BUY002"},
        ],
        "pdf_orders": [
            {"file": "po_nashik_city_01.pdf",       "language": "english",
             "content": "Purchase Order: Maggi 12pk x 20, Surf Excel 2kg x 10",
             "buyer_id": "BUY013"},
            {"file": "po_nashik_road_01.pdf",       "language": "english",
             "content": "Purchase Order: Parle-G 1kg x 50, Tata Tea 500g x 20",
             "buyer_id": "BUY004"},
        ],
    }

    # Write manifest
    (media_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # Write 1-byte placeholder files so the paths exist
    for group in manifest.values():
        for item in group:
            fpath = media_dir / item["file"]
            if not fpath.exists():
                fpath.write_bytes(b"\x00")

    return media_dir


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def run_seed(db_path: str) -> None:
    print(f"Seeding database: {db_path}")
    conn = _connect(db_path)

    print("  Wiping existing seed data...")
    _wipe(conn)

    n = seed_catalog(conn)
    print(f"  catalog:        {n} SKUs")
    n = seed_stock(conn)
    print(f"  stock:          {n} rows (includes 3 zero-stock, 4 low-stock)")
    n = seed_buyers(conn)
    print(f"  buyers:         {n} Nashik kirana stores")
    n = seed_credit_ledger(conn)
    print(f"  credit_ledger:  {n} rows (BUY004 has overdue >30d)")
    n = seed_policies(conn)
    print(f"  policies:       {n} rows (MOV+threshold+route+6 schemes)")
    n = seed_text_messages(conn)
    print(f"  messages:       {n} sample messages")

    media_dir = seed_media_manifest()
    print(f"  media manifest: {media_dir / 'manifest.json'}")

    print("Done.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed the Nashik Order Desk database.")
    parser.add_argument(
        "--db",
        default=os.environ.get("DB_PATH", str(ROOT / "nashik_order_desk.db")),
        help="Path to the SQLite database file.",
    )
    args = parser.parse_args()
    run_seed(args.db)
