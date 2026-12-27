import re
from urllib.parse import urljoin

BASE_URL = "https://ss.lv"


def extract_listing_id(url: str) -> str | None:
    m = re.search(r"/(\w+)\.html", url)
    return m.group(1) if m else None


async def get_listings_from_brand_page(page):
    await page.wait_for_selector("td.msg2 div.d1 a.am", timeout=15000)

    listings = []
    links = await page.query_selector_all("td.msg2 div.d1 a.am")
    for link in links:
        href = await link.get_attribute("href")
        if not href:
            continue
        full_url = urljoin(BASE_URL, href)
        listing_id = extract_listing_id(full_url)
        if listing_id:
            listings.append({"listing_id": listing_id, "url": full_url})
    return listings


async def get_all_listings_for_brand(
    page,
    brand_url: str,
    known_ids=None,
    stop_after_known_streak: int = 10,
    max_pages: int = 200,
    max_listings: int | None = None
):
    """
    - Works with empty DB (known_ids can be empty set)
    - Stops once max_listings collected (for testing)
    - Avoids infinite loops by tracking visited URLs
    """
    if known_ids is None:
        known_ids = set()

    all_listings = []
    seen_ids = set()
    known_streak = 0

    current_url = brand_url
    visited_urls = set()

    for page_num in range(1, max_pages + 1):
        if current_url in visited_urls:
            print(f"  [listings] URL repeated, stopping: {current_url}")
            break
        visited_urls.add(current_url)

        print(f"  [listings] Page {page_num}: {current_url}")
        await page.goto(current_url, wait_until="domcontentloaded")

        try:
            listings = await get_listings_from_brand_page(page)
        except Exception as e:
            print(f"  [listings] Could not find listing links: {e}")
            break

        for l in listings:
            lid = l["listing_id"]
            if lid in seen_ids:
                continue
            seen_ids.add(lid)

            # stop-early on known streak (useful when DB not empty)
            if lid in known_ids:
                known_streak += 1
                if known_streak >= stop_after_known_streak:
                    print(f"  [listings] Stop-early triggered ({known_streak} known in a row).")
                    return all_listings
                continue

            known_streak = 0
            all_listings.append(l)

            # HARD STOP for testing
            if max_listings is not None and len(all_listings) >= max_listings:
                print(f"  [listings] Reached max_listings={max_listings}, stopping.")
                return all_listings

        next_link = await page.query_selector("a.navi[rel='next']")
        if not next_link:
            print("  [listings] No next page, done.")
            break

        href = await next_link.get_attribute("href")
        if not href:
            print("  [listings] Next link missing href, done.")
            break

        current_url = urljoin(BASE_URL, href)

    return all_listings
