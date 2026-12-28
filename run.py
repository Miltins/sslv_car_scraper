import asyncio
import random
import sys

from playwright.async_api import async_playwright

from scraper.listings import get_all_listings_for_brand
from scraper.details import scrape_listing_details
from storage.db import (
    init_db,
    upsert_listing,
    set_removed,
    update_listing_statuses,
    get_all_listing_ids,
    get_recent_active_listings,
    get_active_listings_to_refresh,
)

# Hard-coded brand for now
BASE = "https://ss.lv/lv/transport/cars/"

BRAND_PATHS_OR_URLS = [
    #"alfa-romeo/sell/",
    #"audi/sell/",
    #"bmw/sell/",
    #"chevrolet/sell/",
    #"chrysler/sell/",
    #"citroen/sell/",
    #"cupra/sell/",
    #"dacia/sell/",
    #"dodge/sell/",
    #"fiat/sell/",
    #"ford/sell/",
    #"honda/sell/",
    #"hyundai/sell/",
    #"infiniti/sell/",
    #"jaguar/sell/",
    #"jeep/sell/",
    #"kia/sell/",
    #"lancia/sell/",
    #"land-rover/sell/",
    #"lexus/sell/",
    #"mazda/sell/",
    #"mercedes/sell/",
    #"mini/sell/",
    #"mitsubishi/sell/",
    #"nissan/sell/",
    #"opel/sell/",
    #"peugeot/sell/",
    #"porsche/sell/",
    #"renault/sell/",
    #"saab/sell/",
    #"seat/sell/",
    #"skoda/sell/",
    #"subaru/sell/",
    #"suzuki/sell/",
    #"tesla/sell/",
    #"toyota/sell/",
    #"volkswagen/sell/",
    #"volvo/sell/",
    "gaz/sell/",
    #"vaz/sell/",
    #"citas markas/sell/",
    #"electric-cars/sell/",
]

def normalize_brand_url(path_or_url: str) -> str:
    if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
        return path_or_url
    if not path_or_url.startswith("/"):
        path_or_url = "/" + path_or_url
    return BASE + path_or_url

# Tuning
MAX_NEW_LISTINGS = None
RECENT_REFRESH_HOURS = 24
RECENT_REFRESH_LIMIT = 2000
ROLLING_REFRESH_LIMIT = 5000

WORKERS = 4
JITTER_MS = (0, 30)


async def block_heavy(route):
    rtype = route.request.resource_type
    if rtype in ("image", "font", "media", "stylesheet"):
        await route.abort()
    else:
        await route.continue_()


async def process_one(page, listing_id, url):
    data = await scrape_listing_details(page, url)

    if isinstance(data, dict) and data.get("_removed") is True:
        set_removed(listing_id)
        return "removed"

    upsert_listing(listing_id, url, data)
    return "ok"


async def worker(name, context, queue):
    page = await context.new_page()
    page.set_default_timeout(30_000)

    try:
        while True:
            item = await queue.get()
            if item is None:
                queue.task_done()
                break

            try:
                await asyncio.sleep(random.randint(*JITTER_MS) / 1000.0)
                result = await process_one(page, item["listing_id"], item["url"])
                print(f"[{name}] {result.upper()} {item.get('_n')}/{item.get('_total')}")
            except Exception as e:
                print(f"[{name}] FAIL {item.get('_n')}/{item.get('_total')}: {e}")
            finally:
                queue.task_done()

    finally:
        await page.close()


async def run_batch(context, items, label):
    if not items:
        print(f"{label}: 0")
        return

    total = len(items)
    print(f"{label}: {total}")

    queue = asyncio.Queue()
    for n, it in enumerate(items, start=1):
        await queue.put({**it, "_n": n, "_total": total})

    tasks = [asyncio.create_task(worker(f"W{i+1}", context, queue)) for i in range(WORKERS)]

    await queue.join()

    for _ in tasks:
        await queue.put(None)
    await asyncio.gather(*tasks)


async def cmd_new(context):
    # Collect new listing URLs (stop early using known IDs)
    known_ids = get_all_listing_ids()
    print(f"Known listings in DB: {len(known_ids)}")

    page = await context.new_page()
    print("Collecting NEW listing URLs across brands...")

    all_new = []
    seen = {}  # listing_id -> brand lists it was found in
    complete_brands = set()
    for i, brand_path in enumerate(BRAND_PATHS_OR_URLS, start=1):
        brand_url = normalize_brand_url(brand_path)
        print(f"[{i}/{len(BRAND_PATHS_OR_URLS)}] Brand: {brand_url}")

        listings, complete = await get_all_listings_for_brand(page, brand_url)
        if complete:
            complete_brands.add(brand_path)

        # Keep only the listings we don't have yet
        for it in listings:
            lid = it["listing_id"]
            seen.setdefault(lid, set()).add(brand_path)
            if lid not in known_ids:
                known_ids.add(lid)
                all_new.append(it)

    await page.close()
    counts = update_listing_statuses(seen, complete_brands, BRAND_PATHS_OR_URLS)
    print(f"Listed: {len(seen)}, newly missing: {counts['missing']}, "
          f"removed: {counts['removed']}, back again: {counts['returned']}")
    await run_batch(context, all_new, "New listings (all brands)")



async def cmd_check(context):
    # Re-check recent listings (catch fast price edits)
    recent = get_recent_active_listings(hours=RECENT_REFRESH_HOURS, limit=RECENT_REFRESH_LIMIT)
    await run_batch(context, recent, f"Recent refresh (< {RECENT_REFRESH_HOURS}h)")


async def cmd_old(context):
    # Rolling refresh of older active listings
    rolling = get_active_listings_to_refresh(limit=ROLLING_REFRESH_LIMIT)
    await run_batch(context, rolling, "Rolling refresh (older actives)")

async def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("new", "check", "old"):
        print("Usage:")
        print("  python run.py new    # scrape brand pages and process NEW listings")
        print("  python run.py check  # re-check recent listings (last 24h)")
        print("  python run.py old    # rolling refresh of older active listings")
        print("  python run.py export # export database to csv")
        return

    init_db()
    mode = sys.argv[1]

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        await context.route("**/*", block_heavy)

        if mode == "new":
            await cmd_new(context)
        elif mode == "check":
            await cmd_check(context)
        else:
            await cmd_old(context)

        await browser.close()
        print("Done.")


if __name__ == "__main__":
    asyncio.run(main())
