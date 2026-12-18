"""Write Pinterest RSS feeds (feeds/<feed>.xml) containing every scheduled pin whose date has arrived.
Runs daily in GitHub Actions (.github/workflows/daily-feed.yml) and at every local site build.
Pinterest reads each feed about once a day and auto-publishes new items to the connected board."""
import datetime as dt, html, json, sys
from pathlib import Path

site = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
data = json.load(open(site / "_feeds" / "schedule.json", encoding="utf-8"))
cp = site / "_feeds" / "creatives.json"  # fresh AI pins added daily by _creatives/daily_creatives.py
# 18 Dec: old-blog (recovered) pins dated from 28 Dec on go only through the bulk CSV (tools/image_csv.py -> replan.py
# daily caps); RSS releasing them at 10/day would bypass the posting ramp.
RSS_CUTOFF = "2026-12-28"
data["items"] = [x for x in data["items"] if x["date"] < RSS_CUTOFF]
if cp.exists():
    data["items"] = sorted(data["items"] + json.load(open(cp, encoding="utf-8"))["items"], key=lambda x: x["date"])
now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
# pins posted through the bulk CSV instead (tools/image_csv.py) are left out so nothing posts twice
skip_p = site / "_feeds" / "csv_ids.json"
skip = set(json.load(open(skip_p, encoding="utf-8"))) if skip_p.exists() else set()
data["items"] = [x for x in data["items"] if f"dlc-rss-{x['i']}" not in skip]
e = html.escape
(site / "feeds").mkdir(exist_ok=True)
for feed, board in data["feeds"].items():
    live = [x for x in data["items"] if x["feed"] == feed and x["date"] <= now][-60:]
    items = ""
    for x in reversed(live):
        d = dt.datetime.strptime(x["date"], "%Y-%m-%dT%H:%M:%SZ").strftime("%a, %d %b %Y %H:%M:%S +0000")
        items += (f"<item><title>{e(x['title'])}</title><link>{e(x['link'])}</link><guid isPermaLink=\"false\">dlc-rss-{x['i']}</guid>"
                  f"<pubDate>{d}</pubDate><description>{e(x['description'])}</description>"
                  f"<enclosure url=\"{e(x['image'])}\" type=\"image/jpeg\" length=\"0\"/>"
                  f"<media:content url=\"{e(x['image'])}\" medium=\"image\" type=\"image/jpeg\"/></item>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>'
           f"<title>Dream Life Cooking: {e(board)}</title><link>https://dreamlifecooking.net/recipe/</link>"
           f"<description>Free cozy vegan recipes from Dream Life Cooking</description><language>en-us</language>{items}</channel></rss>")
    (site / "feeds" / f"{feed}.xml").write_text(xml, encoding="utf-8")
    print(feed, len(live), "items live")
