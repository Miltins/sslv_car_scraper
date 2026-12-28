import asyncio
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


def is_first_page_url(url: str) -> bool:
    """List pages after the first one end in pageN.html."""
    return re.search(r"/page\d+\.html$", url) is None


async def load_brand_page(page, url: str, attempts: int = 3):
    """
    Open one list page and return its listings.
    Retries, so one slow page doesn't spoil the whole list.
    Returns None if the page never loaded properly.
    """
    for attempt in range(1, attempts + 1):
        try:
            response = await page.goto(url, wait_until="domcontentloaded")
            if response is not None and not response.ok:
                raise RuntimeError(f"HTTP {response.status}")
            return await get_listings_from_brand_page(page)
        except Exception as e:
            print(f"  [listings] Attempt {attempt}/{attempts} failed: {e}")
            if attempt < attempts:
                await asyncio.sleep(2 * attempt)
    return None


async def get_all_listings_for_brand(page, brand_url: str, max_pages: int = 300):
    """
    Read every page of a brand list.

    Returns (listings, complete). `complete` is True only if we reached the
    real end of the list. If it is False, a listing that is not in the result
    may still be live, so it must not be treated as gone.
    """
    all_listings = []
    seen_ids = set()

    current_url = brand_url

    for page_num in range(1, max_pages + 1):
        print(f"  [listings] Page {page_num}: {current_url}")

        listings = await load_brand_page(page, current_url)
        if listings is None:
            print("  [listings] Page could not be read, list is INCOMPLETE.")
            return all_listings, False

        for l in listings:
            if l["listing_id"] not in seen_ids:
                seen_ids.add(l["listing_id"])
                all_listings.append(l)

        next_link = await page.query_selector("a.navi[rel='next']")
        href = await next_link.get_attribute("href") if next_link else None

        if not href:
            # Only a list with a single page has no "next" link
            complete = page_num == 1
            print(f"  [listings] No next page, {'done' if complete else 'list is INCOMPLETE'}.")
            return all_listings, complete

        # On the last page, ss.lv's "next" link goes back to the first page
        if is_first_page_url(href):
            print("  [listings] Last page reached, done.")
            return all_listings, True

        current_url = urljoin(BASE_URL, href)

    print(f"  [listings] Stopped at max_pages={max_pages}, list is INCOMPLETE.")
    return all_listings, False
