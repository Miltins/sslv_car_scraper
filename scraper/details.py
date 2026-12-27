# scraper/details.py

import re


# ---------- Generic helpers ----------

def parse_int(text: str):
    """
    Parse an integer reliably from text that may contain:
    spaces, NBSP, commas, etc.
    Keeps only digits.
    """
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else None


def parse_price(text: str):
    """
    Examples:
      "15 000 €"
      "15000 EUR"
    Returns: (15000.0, "EUR")
    """
    if not text:
        return None, None

    t = text.strip()
    currency = "EUR" if ("€" in t or "EUR" in t.upper()) else None

    m = re.search(r"([\d\s.,\u00A0]+)", t)
    if not m:
        return None, currency

    num = m.group(1).replace(" ", "").replace("\u00A0", "").replace(",", "")
    try:
        return float(num), currency
    except:
        return None, currency


def parse_engine_size(text: str):
    """
    Examples:
      "6.0 dīzelis" -> 6.0
      "2.0 benzīns" -> 2.0
      "1998 cm3" -> 1.998
    """
    if not text:
        return None

    t = text.strip().lower().replace(",", ".")
    m = re.search(r"(\d+(\.\d+)?)", t)
    if not m:
        return None

    try:
        val = float(m.group(1))
    except:
        return None

    if val >= 100:  # cm3 case
        return round(val / 1000.0, 3)

    return val


def normalize_fuel(text: str):
    """
    Normalize fuel/engine type into Latvian canonical values.
    Handles typos like "Eleketriskais".
    """
    if not text:
        return None
    low = text.lower()

    if "elektr" in low or "eleket" in low:
        return "elektrisks"
    if "benz" in low:
        return "benzīns"
    if "dīz" in low or "diz" in low:
        return "dīzelis"
    if "hibr" in low or "hybrid" in low:
        return "hibrīds"
    if "gāz" in low or "gaz" in low:
        return "gāze"
    return None


def split_make_model(marka_value: str):
    # "Dodge RAM" -> ("Dodge", "RAM")
    if not marka_value:
        return None, None
    parts = marka_value.strip().split()
    if len(parts) == 1:
        return parts[0], None
    return parts[0], " ".join(parts[1:])


def normalize_page_text(text: str) -> str:
    """
    Normalize NBSP and whitespace so regex works more reliably.
    """
    if not text:
        return ""
    t = text.replace("\u00A0", " ")
    t = re.sub(r"[ \t]+", " ", t)
    return t


# ---------- Visits + posted_at (Datums) ----------

def parse_sslv_datums_to_iso_minutes(text: str):
    # "23.01.2026 10:13" -> "2026-01-23 10:13"
    if not text:
        return None
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})", text.strip())
    if not m:
        return None
    dd, mm, yyyy, hh, mins = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
    return f"{yyyy}-{mm}-{dd} {hh}:{mins}"


def extract_posted_at(body_text: str):
    # ss.lv shows: "Datums: 23.01.2026 10:13"
    if not body_text:
        return None
    m = re.search(r"Datums\s*:\s*([0-9.]+\s+[0-9:]+)", body_text, re.IGNORECASE)
    if not m:
        return None
    return parse_sslv_datums_to_iso_minutes(m.group(1))


def parse_visits_from_text(body_text: str):
    """
    Regex fallback if DOM method fails.
    """
    if not body_text:
        return None

    m = re.search(
        r"Unikālo\s+apmeklējumu\s+skaits\s*:\s*([0-9][0-9 \u00A0]*)",
        body_text,
        re.IGNORECASE
    )
    if m:
        return parse_int(m.group(1))

    # optional fallback
    m = re.search(
        r"Apmeklējumu\s+skaits\s*:\s*([0-9][0-9 \u00A0]*)",
        body_text,
        re.IGNORECASE
    )
    if m:
        return parse_int(m.group(1))

    return None


async def extract_visits_dom(page):
    """
    Try to extract visits from DOM in a *strict* way (avoid picking unrelated numbers).
    We look for known label texts (LV/RU) and then parse the number after ':'.
    """
    labels = [
        "Unikālo apmeklējumu skaits",
        "Apmeklējumu skaits",
        "Skatījumi",
        "Apskatīts",
        "Просмотров",
        "Просмотры",
    ]

    try:
        for lbl in labels:
            loc = page.locator(f"text={lbl}").first
            if await loc.count() == 0:
                continue

            # Sometimes label + number are on the same line, sometimes in parent/container.
            t = (await loc.inner_text()).replace("\u00A0", " ").strip()
            parent = loc.locator("xpath=..")
            pt = (await parent.inner_text()).replace("\u00A0", " ").strip()

            for cand in (t, pt):
                m = re.search(r":\s*([0-9][0-9 \u00A0]*)", cand)
                if m:
                    return parse_int(m.group(1))

        return None
    except:
        return None


# ---------- Removed detection ----------

def looks_removed_page(body_text: str) -> bool:
    if not body_text:
        return False
    t = body_text.lower()
    bad_phrases = [
        "sludinājums nav atrasts",
        "sludinājums nav pieejams",
        "sludinājums ir dzēsts",
        "šāds sludinājums neeksistē",
        "объявление не найдено",
        "удалено",
        "not found",
        "does not exist",
    ]
    return any(p in t for p in bad_phrases)


# ---------- Page parsing helpers ----------

async def extract_label_value_table(page) -> dict:
    """
    Reads table rows and returns {Label: Value}.
    """
    out = {}
    rows = await page.query_selector_all("tr")
    for row in rows:
        tds = await row.query_selector_all("td")
        if len(tds) < 2:
            continue

        label = (await tds[0].inner_text()).strip().rstrip(":")
        value = (await tds[1].inner_text()).strip()

        if not label or not value:
            continue
        if len(label) > 80:
            continue

        if label not in out:
            out[label] = value

    return out


def pick(raw: dict, *keys):
    for k in keys:
        if k in raw:
            return raw[k]
    return None


# ---------- Main scraper ----------

async def scrape_listing_details(page, url: str) -> dict:
    await page.goto(url, wait_until="domcontentloaded")

    # Read body once (used for removed detection + posted_at + fallback visits)
    raw_body = await page.inner_text("body")
    body_text = normalize_page_text(raw_body)

    if looks_removed_page(body_text):
        return {"_removed": True}

    posted_at = extract_posted_at(body_text)

    # Table fields (also used for visits)
    raw = await extract_label_value_table(page)

    # Visits (prefer table value to avoid false matches)
    visits = parse_int(pick(
        raw,
        "Unikālo apmeklējumu skaits",
        "Apmeklējumu skaits",
        "Skatījumi",
        "Apskatīts",
        "Просмотров",
        "Просмотры",
    ))
    if visits is None:
        visits = await extract_visits_dom(page)
    if visits is None:
        visits = parse_visits_from_text(body_text)

    # Price
    price_text = None
    price_el = await page.query_selector("#tdo_8")
    if price_el:
        price_text = (await price_el.inner_text()).strip()
    price, currency = parse_price(price_text or "")

    marka_raw = pick(raw, "Marka")
    make, model = split_make_model(marka_raw)

    year = parse_int(pick(raw, "Izlaiduma gads", "Gads"))

    motors_raw = pick(raw, "Motors", "Dzinējs")
    dzineja_tips = pick(raw, "Dzinēja tips")  # e.g. "Elektriskais"

    engine_size = parse_engine_size(motors_raw)
    fuel_type = normalize_fuel(motors_raw) or normalize_fuel(dzineja_tips)

    transmission = pick(raw, "Ātrumkārba", "Ātr.kārba")
    mileage = parse_int(pick(raw, "Nobraukums, km", "Nobraukums km", "Nobraukums"))

    color = pick(raw, "Krāsa")
    body_type = pick(raw, "Virsbūves tips", "Virsbūve")
    tech_inspection = pick(raw, "Tehniskā apskate", "Tehn. apskate", "TA")

    location = pick(raw, "Vieta", "Atrašanās vieta", "Pilsēta")

    return {
        "posted_at": posted_at,

        "price": price,
        "currency": currency,

        "make": make,
        "model": model,
        "year": year,

        "engine_size": engine_size,
        "fuel_type": fuel_type,
        "transmission": transmission,
        "mileage": mileage,

        "color": color,
        "body_type": body_type,
        "tech_inspection": tech_inspection,

        "location": location,
        "visits": visits,
    }
