# SS.lv car scraper

Collects car listings from [ss.lv](https://www.ss.lv/lv/transport/cars/) into a local SQLite database, and keeps track of new listings, price changes and listings that have disappeared.

## Setup

You need Python 3.10 or newer.

For mac:
```
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
```

On Windows, activate with `venv\Scripts\activate` instead, and also run `python -m pip install tzdata`.

## Usage

Run the commands from the project folder with the virtual environment active - `source venv/bin/activate`. The database, `data.db`, is created in the folder you run from.

| Command | What it does |
| --- | --- |
| `python run.py new` | Reads the full brand lists, saves new listings and updates which ones are active or removed |
| `python run.py check` | Reopens active listings posted in the last 24 hours to catch price changes |
| `python run.py old` | Reopens up to 5,000 active listings, starting with those checked longest ago |

For normal use, run `new` about twice a day. The first run takes the longest, because it opens every listing.

### Choosing brands

Edit `BRAND_PATHS_OR_URLS` in `run.py`. Remove the `#` in front of a brand to turn it on, or add one to turn it off.

### How removed listings are detected

A listing that is missing from the brand lists is noted on the first run and marked `removed` if the next run doesn't find it either. If it comes back, it becomes active again. If a list can't be read to the end, its missing listings are not judged in that run.

## Viewing the data

Open `data.db` in a tool such as [DB Browser for SQLite](https://sqlitebrowser.org/), or use the terminal:

```
sqlite3 -header -column data.db "SELECT make, model, year, mileage, price FROM listings WHERE status = 'active' ORDER BY price LIMIT 20;"
```

Listings whose price has changed:

```
sqlite3 -header -column data.db "SELECT listing_id, COUNT(*) AS prices, MIN(price) AS lowest, MAX(price) AS highest FROM price_history GROUP BY listing_id HAVING COUNT(*) > 1;"
```

| Table | Contents |
| --- | --- |
| `listings` | One row per listing: car details, current price, location, status and dates |
| `price_history` | Each price seen for a listing, with the date |
| `listing_sources` | Which brand lists each listing was found in |

Useful dates in `listings`: `first_seen_at`, `last_seen_at`, `missing_since` and `removed_at`. Times are in Latvian time.

## Starting over

Rename the database or delete it, and the next `new` run creates an empty one:

```
rm data.db
mv data.db data_backup.db
```