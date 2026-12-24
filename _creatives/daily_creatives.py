"""Daily FRESH AI pin creatives for @dreamlifecooking.

Every day: pick recipes (optimizer book weights + trend/season keywords, nothing repeated within 60 days),
write fresh Pinterest copy in the account's proven style (content/PIN_COPY_BRIEF.md), generate a NEW AI photo per
design, compose 1000x1500 branded pins (Fraunces + DM Sans, brand colours), and add them to the RSS feeds.

Runs in GitHub Actions (repo mohicanzog/dreamlifecooking, workflow "Daily Pinterest feed") with the PC off.
Keys: repo secret GEMINI_API_KEY (preferred) or OPENAI_API_KEY. Locally: dreamlife-pinterest/.env.

Modes
  py tools/daily_creatives.py --catalog build/site        write <site>/_creatives/catalog.json (+script, fonts); run by build_site
  python _creatives/daily_creatives.py --site .           the daily run (CI): writes cp/<date>-<n>.jpg, _feeds/creatives.json,
                                                           cp/index.html (gallery), cp/runs.json (log)
  py tools/daily_creatives.py --offline --out DIR [--n 3]  local preview with EXISTING photos + template copy (no API, no feed)
Flags: --date YYYY-MM-DD, --force (run again on a day that already ran), --dry (no API calls; plan only)
Guardrails: vegan-only prompts, no health claims, numbers only from the recipe's own data, no duplicate titles,
monthly image cap, never touches prices/products.
"""
import base64, csv, datetime as dt, html, json, os, random, re, shutil, subprocess, sys, tempfile, time, unicodedata
import urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # project root when run from tools/
SITE = "dreamlifecooking.net"
e = lambda s: html.escape(str(s or ""))

FEED_BOARDS = {"desserts": "Vegan Dessert Delights", "breakfast": "Healthy Vegan Breakfast Recipes",
               "dinners": "Cozy Vegan Dinners", "everyday": "Healthy Everyday Vegan Recipes"}
# scroll-stopping but on-brand colours (book accents + warm extras); soft = matching light tint
PALETTE = [("#C2412D", "#F6DDD3"), ("#B23A62", "#F6DCE5"), ("#1E6E74", "#D3E9EA"), ("#4E6B2A", "#E2EBD3"),
           ("#D9822B", "#FBE6CC"), ("#8C5A2B", "#F0E2D2"), ("#2B2620", "#EDE3D3")]
SEASON = {12: ["cozy", "soup", "stew", "chili", "hot chocolate", "gingerbread", "peppermint", "holiday", "cookie", "oat", "latte", "pie"],
          1: ["meal prep", "overnight", "chia", "mousse", "pudding", " dip", "hummus", "protein", "soup", "stew", "lentil", "bean", "one-pot", "curry"],
          2: ["chocolate", "valentine", "heart", "brownie", "pasta", "curry", "cozy", "soup"],
          3: ["spring", "bowl", "salad", "lemon", "green", "pasta", "protein"], 4: ["spring", "bowl", "salad", "lemon", "easter", "carrot"],
          5: ["salad", "bowl", "taco", "lemon", "strawberry"], 6: ["salad", "smoothie", "grill", "taco", "berry"],
          7: ["no-bake", "smoothie", "salad", "frozen", "berry"], 8: ["salad", "zucchini", "tomato", "no-bake", "peach"],
          9: ["apple", "pumpkin", "soup", "meal prep", "chili"], 10: ["pumpkin", "apple", "soup", "stew", "chili", "cozy"],
          11: ["pumpkin", "thanksgiving", "pie", "soup", "stew", "casserole", "cozy"]}
BANNED = re.compile(r"weight[- ]?loss|lose weight|detox|cleanse|burn(s|ing)? fat|fat[- ]burn|immun|\bcur(e|es|ing)\b|\bheal(s|ing)?\b|anti-?inflam|skinny|guilt[- ]free|\bslim(ming)?\b|flat belly|low[- ]?cal|zero[- ]calorie|\bgut\b|\btonic\b|antioxidant|christmas", re.I)
# same words replan.py holds back until next season: pins for 26 Dec onward must not use them
HOLIDAY = re.compile(r"christmas|holiday|gingerbread|peppermint|thanksgiving|candy cane|yule|festive|eggnog|new year'?s eve", re.I)
NONVEGAN = re.compile(r"\b(chicken|beef|pork|bacon|fish|salmon|tuna|shrimp|egg|eggs|honey|(?<!peanut )(?<!almond )(?<!cocoa )(?<!apple )butter(?!nut| beans| bean)|cheddar|parmesan|feta|yogurt|cream cheese)\b", re.I)
# filler endings that say nothing about the dish (23 Dec: past winners are a dish plus one plain modifier)
FILLER = re.compile(r"\bfor (your|busy|snowy|cold|a cozy)\b|january meal plan|lovers who", re.I)
DESIGNS = {
    "band": "the dish filling most of the frame, appetising texture, gentle steam if warm, "
            "on a linen or wooden table with one or two fresh garnish ingredients nearby.",
    "overlay": "the dish in the lower two thirds of the frame on a {tone} solid-colour backdrop in {colour_name}, "
               "a few fresh raw ingredients from the recipe around it. Keep the top third calm and plain (text will go there).",
    "poster": "the dish in a simple ceramic bowl or plate, clean seamless background in a soft {colour_name} tone, "
              "crisp detail, minimal props, modern cookbook look.",
    # cookbook/meal-plan pins (MOVE 4c): photo fills the top ~64%, a text panel + book mockup sit below
    "cover": "the dish centered in the upper part of the frame, simple table setting with one or two real ingredients "
             "from the recipe nearby, inviting home-cooked cookbook look.",
    # 20 Dec (competitor teardown, 04_thumbnails.md): text band across the middle; the photo shows above AND below it
    "band-mid": "the food fills the frame edge to edge, natural home-cooked styling, one or two real ingredients from the recipe nearby.",
    # 23 Dec: modelled on last winter's best clickers: two photos, huge dish name on a clean card in the middle, small foot line
    "stack": "the finished dish centred in the frame, filling about 80% of the width, with calm space above and below it, "
             "so a horizontal strip through the middle still shows the whole dish; natural home-cooked styling.",
    # 23 Dec: same look as "stack" at 1000x2000 (1:2). About half of the top-ranking vegan pins are this shape; "stack" stays 2:3 so the two sizes can be compared
    "tall": "the finished dish centred in the frame, filling about 85% of the width, natural home-cooked styling, a little calm space around it.",
}
# Since 20 Dec the camera angle comes from SHOTS (a different shot per variant of the same recipe, so the 3-5 pins of a
# recipe are never near-duplicates); DESIGNS then only sets the scene/backdrop. Variant 1 is always a reveal (inside/macro).
SHOTS = {
    "hero": "Camera: 45-degree view of the whole dish, the serving bowl or plate fully in frame.",
    "inside": "Camera: tight close-up of a fork or spoon lifting one bite toward the camera, showing the inside texture "
              "(creamy, saucy, layered, crumb or molten centre), shallow depth of field. The utensil floats in frame, no hands.",
    "macro": "Camera: eye-level extreme close-up of the most textured part of the dish (crumb, glaze, char, sauce cling, steam), background softly blurred.",
    "overhead": "Camera: straight top-down view of 2-4 servings with scattered garnish and plenty of negative space.",
    "lifestyle": "Camera: wider 3/4 view of the dish on a kitchen counter or table, softly blurred kitchen behind, one simple prop (linen napkin, wooden spoon, small bowl of an ingredient).",
}
SHOT_TAG = {"hero": "H", "inside": "I", "macro": "M", "overhead": "O", "lifestyle": "L"}
# ~half of new photos use the bright look (tag -lB), the rest keep the warm look (-lW); pin_type_report.py compares them
LIGHT = {"B": " Light: bright, airy, high-key daylight from a large window at the side, pale stone, white marble or natural linen surface, "
              "warm whites, calm soft colours, one accent colour coming from the food itself; no dark wood, no bold coloured backdrop.",
         "W": " Light: warm, cozy natural light, rich appetising colour."}
FRESH_DESIGNS = ("band-mid", "band", "overlay", "poster", "cover", "stack", "tall")  # the order matters for regexes (band-mid before band)
COLOUR_NAMES = {"#C2412D": "terracotta red", "#B23A62": "raspberry pink", "#1E6E74": "deep teal", "#4E6B2A": "olive green",
                "#D9822B": "warm saffron orange", "#8C5A2B": "caramel brown", "#2B2620": "charcoal"}
PHOTO_STYLE = (" Photorealistic editorial food photography, appetising, premium cookbook quality. The food is 100% vegan "
               "(no meat, fish, dairy, eggs or honey; any cheese or cream is plant-based). Absolutely no text, letters, numbers, "
               "watermark, logo, hands or people. Vertical 2:3.")


# ---------------------------------------------------------------- helpers
def norm(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", t))


def tkey(t):
    """Same 40-character title key as schedule_sync.key(): two pins with one key can't be told apart on Pinterest's list."""
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower())[:40]


def nonvegan(s):
    """A bare animal word in s (None if fine). 'peanut butter', 'egg-free', 'soy yogurt', 'vegan cream cheese' are fine."""
    s = re.sub(r"\b(peanut|almond|cashew|cookie|apple|cocoa|nut|pecan)[- ]butter\b", "", s or "", flags=re.I)
    s = re.sub(r"\b(soy|coconut|oat|almond|cashew|vegan|plant-based|dairy-free)[- ](greek-style )?(yogurt|butter|cream cheese)\b", "", s, flags=re.I)
    s = re.sub(r"(vegan|plant-based|dairy-free|egg-free|no) \w+( \w+)?", "", s, flags=re.I)
    return NONVEGAN.search(re.sub(r"\b(egg|dairy|butter|honey)[- ]free\b", "", s, flags=re.I))


def safe_title(t):
    """Old recipe titles carry diet words ('(Low-Cal & ...)'): never pass them on to copy or artwork."""
    t = re.sub(r"\s*\([^)]*\)", lambda m: "" if BANNED.search(m.group(0)) else m.group(0), t)
    t = re.sub(r"\s+for weight[- ]?loss\b|\b(low[- ]?cal(orie)?|zero[- ]calorie)\b[ ,&]*", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def planned_titles():
    """Every title already in the plan (local runs only; the files don't exist in the GitHub Action)."""
    out = []
    p = ROOT / "content" / "csv_rows.json"
    if p.exists():
        out += [r.get("Title", "") for r in json.load(open(p, encoding="utf-8"))]
    p = ROOT / "content" / "video_pins.json"
    if p.exists():
        out += [v.get("title", "") for v in json.load(open(p, encoding="utf-8"))["videos"]]
    p = ROOT / "content" / "native_pin_queue.json"
    if p.exists():
        out += [x.get("title", "") for x in json.load(open(p, encoding="utf-8"))]
    for f in sorted((ROOT / "build" / "pins").glob("bulk_upload_*.csv")):
        with open(f, encoding="utf-8", newline="") as fh:
            out += [r.get("Title", "") for r in csv.DictReader(fh)]
    return [x for x in out if x]


PLANNED_KEYS = set()  # tkey() of every planned title, filled by run()


def similar(a, b):
    wa, wb = set(a.split()), set(b.split())
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.8


def emoji_count(s):
    return sum(1 for ch in s if unicodedata.category(ch) == "So" or 0x1F300 <= ord(ch) <= 0x1FAFF)


def load_env():
    vals = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"')
    vals.update({k: v for k, v in os.environ.items() if k.startswith(("GEMINI_", "OPENAI_")) and v})
    return vals


LAST_CODEX_SESSION = [None]  # session id of the last codex exec (its images land in generated_images/<id>/)


def codex_bin():
    return shutil.which("codex") or shutil.which("codex.cmd")


class CodexLimit(Exception):
    """ChatGPT Plus / Codex usage limit reached: stop the batch now (retrying only burns more), next run fills the gap."""


SPARE = {}  # recipe id -> one extra validated copy variant (reused for that recipe's video pin: no extra Codex call)


def codex(prompt, timeout=600, effort="low"):
    """Run Codex CLI (ChatGPT Plus sign-in) non-interactively; returns (last message, start time).
    Low reasoning effort: these are simple writing/image calls, and it uses far less of the Plus limit."""
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "last.txt"
        res = subprocess.run([codex_bin(), "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-c", f'model_reasoning_effort="{effort}"', "-C", tmp, "-o", str(out), "-"],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)  # stdin: codex.cmd cuts argv at newlines
        m = re.search(r"session id:\s*([0-9a-f-]{20,})", (res.stdout or "") + (res.stderr or ""))
        LAST_CODEX_SESSION[0] = m.group(1) if m else None
        err = (res.stdout or "") + (res.stderr or "")
        if re.search(r"usage limit", err, re.I):
            when = re.search(r"try again at ([^.\n]+)", err)
            raise CodexLimit("Codex (ChatGPT Plus) usage limit reached" + (f", resets at {when.group(1)}" if when else ""))
        return (out.read_text(encoding="utf-8") if out.exists() else ""), t0


def post(url, body, headers, timeout=240):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def holiday_off(day):
    return bool(day) and ((day.month == 12 and day.day >= 26) or day.month <= 10)


def reset_slugs(site=None):
    """Dishes a pin may send to /reset-plan/: listed in content/reset_dishes.json AND shown on the page itself (site = live copy)."""
    p = ROOT / "content" / "reset_dishes.json"
    if not p.exists():
        return set()
    ds = json.load(open(p, encoding="utf-8"))["dishes"]
    if site is None:
        return {d["slug"] for d in ds}
    page = Path(site) / "reset-plan" / "index.html"
    doc = page.read_text(encoding="utf-8") if page.exists() else ""
    return {d["slug"] for d in ds if d["slug"] in doc}


def cover_file(r):
    """Cover image of the book / meal plan a paid pin leads to (None for free recipe pins)."""
    if r["kind"] not in ("book", "plan"):
        return None
    name = r.get("book") if r["kind"] == "book" else "reset-plan"
    return next((c for b in ("build/site", "deploy") for c in [ROOT / b / "img" / name / "cover.jpg"] if c.exists()), None)


def apply_image_fixes(site):
    """21 Dec: content/pin_image_fixes/<name>.jpg = corrected artwork for pins that are planned but not on Pinterest yet
    (label "In the cookbook", or recipe artwork after a relink). Same file name, so the pin's Media URL keeps working."""
    n = 0
    for f in sorted((ROOT / "content" / "pin_image_fixes").glob("*.jpg")):
        dst = Path(site) / "cp" / f.name
        if dst.exists() and dst.read_bytes() != f.read_bytes():
            shutil.copy(f, dst); n += 1
    print(f"image fixes applied: {n}", flush=True)


# ---------------------------------------------------------------- catalog (built locally at every site build)
def feed_for(title, category):
    t = (title + " " + (category or "")).lower()
    c = (category or "").lower()
    if re.search(r"\bchia\b|overnight oats|baked oats|\boatmeal\b(?!.*(cookie|bar))", t) and not re.search(r"valentine|dessert", title.lower()):
        return "breakfast"  # 23 Dec: these went to the dessert board
    if c in ("dessert", "desserts") or re.search(r"cake|cookie|brownie|pie\b|crumble|pudding|mousse|cheesecake|fudge|truffle|sorbet|ice cream|bark|latte|cocoa|hot chocolate", t):
        return "desserts"
    if c == "breakfast" or re.search(r"\boat|chia|pancake|muffin|smoothie|parfait|granola|toast|breakfast|waffle", t):
        return "breakfast"
    if re.search(r"dinner|lunch|soup|stew|curr|pasta|chili|lasagna|bowl|skillet|noodle|risotto|casserole|bake|pie", t):
        return "dinners"
    return "everyday"


def build_catalog(site):
    sys.path.insert(0, str(HERE))
    from books import BOOKS
    out = Path(site) / "_creatives"
    out.mkdir(parents=True, exist_ok=True)
    recipes = []
    for slug, meta in BOOKS.items():
        n = 0
        rs = []
        for f in meta["files"]:
            p = ROOT / "content" / "books" / f
            if p.exists():
                rs += json.load(open(p, encoding="utf-8"))["recipes"]
        for r in rs:
            ings = []
            for g in r.get("ingredients") or []:
                ings += g["items"] if isinstance(g, dict) else [g]
            cat = r.get("category") or ""
            feed = "desserts" if slug in ("sweet-treats", "valentines") else ("breakfast" if cat == "Breakfast" else feed_for(r["title"], cat))
            photo = ROOT / "build" / "site" / "img" / slug / f"{r['slug']}.jpg"
            recipes.append({"id": f"book:{slug}:{r['slug']}", "kind": "book", "book": slug, "book_title": meta["title"],
                            "n_recipes": len(rs), "title": r["title"], "sub": r.get("subtitle", ""), "category": cat,
                            "minutes": r.get("total_min"), "protein_g": r.get("protein_g_per_serving"), "serves": r.get("serves"),
                            "keyword": r.get("pinterest_keyword") or "", "ingredients": [i[:70] for i in ings[:10]],
                            "accent": meta["accent"], "soft": meta["accent_soft"], "feed": feed,
                            "link": f"https://{SITE}/{slug}/?utm_source=pinterest&utm_medium=social&utm_campaign={slug}&utm_content={r['slug']}-fresh",
                            "photo_local": str(photo) if photo.exists() else None,
                            "window": list(meta["pin_window"]) if meta.get("pin_window") else None})
    plan_p = ROOT / "content" / "plan.json"
    plan_text = json.dumps(json.load(open(plan_p, encoding="utf-8")), ensure_ascii=False).lower() if plan_p.exists() else ""
    for r in recipes:
        r["in_plan"] = r["title"].lower() in plan_text
    blog = json.load(open(ROOT / "content" / "old_blog.json", encoding="utf-8"))
    nv_p = ROOT / "content" / "nonvegan_old.json"
    nonvegan = set(json.load(open(nv_p))) if nv_p.exists() else set()
    for i, r in enumerate(blog):
        if i in nonvegan:
            continue
        title = re.sub(r"^[^\w]+", "", r["title"]).strip()
        mins = re.findall(r"\d+", str(r.get("total") or ""))
        photo = next(iter(sorted((ROOT / "content" / "old_blog_img").glob(f"{i}.*"))), None)
        recipes.append({"id": f"blog:{i}", "kind": "blog", "title": title, "sub": "", "category": r.get("category") or "",
                        "minutes": mins[0] if mins and "H" not in str(r.get("total")) else None, "prep": r.get("prep"), "protein_g": None, "serves": None,
                        "keyword": ", ".join(r.get("keywords") or [])[:80] if isinstance(r.get("keywords"), list) else str(r.get("keywords") or "")[:80],
                        "ingredients": [str(x)[:70] for x in (r.get("ingredients") or [])[:10]],
                        "feed": feed_for(title, r.get("category")), "accent": None, "soft": None,
                        "link": f"https://{SITE}{r['path']}?utm_source=pinterest&utm_medium=social&utm_campaign=fresh-pins",
                        "photo_local": str(photo) if photo else None})
    # every title that already exists as a pin or post (no duplicates allowed)
    titles = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "title" and isinstance(v, str):
                    titles.add(norm(v))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for p in list((ROOT / "content").glob("pin_copy_*.json")) + [ROOT / "site_src" / "_feeds" / "schedule.json", ROOT / "build" / "pins" / "queue.json"]:
        if p.exists():
            walk(json.load(open(p, encoding="utf-8")))
    st_p = ROOT / "content" / "optimizer_state.json"
    st = json.load(open(st_p, encoding="utf-8")) if st_p.exists() else {}
    knobs = {"creatives_per_day": st.get("creatives_per_day", 3), "creatives_variants": st.get("creatives_variants", 2),
             "creatives_cookbook_share": st.get("creatives_cookbook_share", 0.67), "creatives_monthly_cap": st.get("creatives_monthly_cap", 300),
             "creatives_clicked": st.get("creatives_clicked"), "topic_boost": st.get("topic_boost"),
             "book_weights": st.get("book_weights"), "trend_keywords": st.get("trend_keywords") or [],
             "campaign": st.get("creatives_campaign")}
    cal_p = ROOT / "content" / "calendar.json"
    themes = [{k: ev[k] for k in ("start", "end", "angle", "keywords") if k in ev}
              for ev in (json.load(open(cal_p, encoding="utf-8"))["events"] if cal_p.exists() else []) if ev.get("type") == "pins" and ev.get("angle")]
    knobs["themes"] = themes
    brief = (ROOT / "content" / "PIN_COPY_BRIEF.md").read_text(encoding="utf-8")
    cat = {"built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "knobs": knobs, "brief": brief,
           "titles": sorted(t for t in titles if t),
           "recipes": [{k: v for k, v in r.items() if k != "photo_local"} for r in recipes]}  # local paths never go public
    json.dump(cat, open(out / "catalog.json", "w", encoding="utf-8"), ensure_ascii=False)
    shutil.copy(__file__, out / "daily_creatives.py")
    (out / "fonts").mkdir(exist_ok=True)
    for f in ("Fraunces.ttf", "Fraunces-Italic.ttf", "DMSans.ttf", "OFL-Fraunces.txt"):
        if (ROOT / "assets" / "fonts" / f).exists():
            shutil.copy(ROOT / "assets" / "fonts" / f, out / "fonts" / f)
    print(f"catalog: {len(cat['recipes'])} recipes, {len(cat['titles'])} existing titles -> {out / 'catalog.json'}")
    return recipes


# ---------------------------------------------------------------- selection
# Sweet Treats recipes that also have their own free page (added to the book 21 Dec): never a cookbook pick, so their pins use /recipe/<slug>/
FREE_PAGE_TWINS = {"book:sweet-treats:" + s for s in ("chocolate-dipped-almond-cookies", "chocolate-pecan-turtles", "toffee-carrot-cake",
                                                      "sticky-toffee-pudding", "silky-chocolate-tart", "creamy-vanilla-slice")}


def pick(cat, log_items, day, n_total):
    k = cat["knobs"]
    rng = random.Random(day.isoformat())
    cutoff = (day - dt.timedelta(days=60)).isoformat()
    recent = {x["recipe_id"] for x in log_items if x["date"][:10] >= cutoff}
    count = {}
    for x in log_items:
        count[x["recipe_id"]] = count.get(x["recipe_id"], 0) + 1
    boost_words = [w.lower() for w in (k.get("trend_keywords") or [])]
    season = SEASON.get(day.month, [])

    def weight(r):
        t = (r["title"] + " " + r.get("keyword", "") + " " + r.get("category", "")).lower()
        w = 1.0
        if any(b in t for b in boost_words):
            w *= 3
        if any(s in t for s in season):
            w *= 2
        for rx, m in (k.get("topic_boost") or {}).items():  # 23 Dec: lifetime clicks per pin by topic (first match only)
            if re.search(rx, r["title"], re.I):
                w *= float(m); break
        return w / (1 + count.get(r["id"], 0))

    md = day.strftime("%m-%d")
    in_win = lambda r: not r.get("window") or ((r["window"][0] <= md <= r["window"][1]) if r["window"][0] <= r["window"][1] else (md >= r["window"][0] or md <= r["window"][1]))  # seasonal books (e.g. Valentine's 01-01..02-14)
    slug_of = lambda r: r["link"].split("?")[0].rstrip("/").split("/")[-1]
    clk = k.get("creatives_clicked") or {}
    hold = set(clk.get("hold") or [])
    # a dish whose own name is a diet or health word ("Detox Juice", "Gut Tonic") can't be named on a pin: never pick it
    ok = lambda r: ((r["kind"] == "blog" or not nonvegan(r["title"])) and in_win(r) and slug_of(r) not in hold
                    and not BANNED.search(safe_title(r["title"]).replace("Christmas", "")))
    day_ids = {x["recipe_id"] for x in log_items if (x.get("day") or x["date"][:10]) == day.isoformat()}  # a day being topped up
    chosen = []
    # 21 Dec (funnel diagnosis): slot 1 = a dish people already click, on its own /recipe/ page (least recently used first)
    clicked = {}
    for r in cat["recipes"]:
        if r["kind"] == "blog" and slug_of(r) in (clk.get("slugs") or []):
            clicked[slug_of(r)] = r
    clk_on = clk.get("start", "9999") <= day.isoformat() <= clk.get("end", "0000")
    if clk_on and n_total and not day_ids & {r["id"] for r in clicked.values()}:
        last = {}
        for x in log_items:
            last[x["recipe_id"]] = max(last.get(x["recipe_id"], ""), x.get("day") or x["date"][:10])
        gap = (day - dt.timedelta(days=int(clk.get("min_gap_days", 7)))).isoformat()
        cands = [clicked[s] for s in clk["slugs"] if s in clicked and last.get(clicked[s]["id"], "") <= gap]
        if cands:
            r = min(cands, key=lambda r: last.get(r["id"], ""))  # min() keeps the list order for dishes never used
            t = re.sub(r"\s*\([^)]*\)", lambda m: "" if HOLIDAY.search(m.group(0)) else m.group(0), r["title"]) if holiday_off(day) else r["title"]
            chosen.append(dict(r, title=t))
    pool = [r for r in cat["recipes"] if r["id"] not in recent and r["id"] not in FREE_PAGE_TWINS and r["id"] not in {c["id"] for c in chosen} and ok(r)
            and not (clk_on and slug_of(r) in clicked) and not (holiday_off(day) and HOLIDAY.search(r["title"]))]
    books = sorted({r["book"] for r in pool if r["kind"] == "book"})
    bw = k.get("book_weights") or {}
    # share of recipes that lead to a paid page, spread evenly over days (0.17 x 2 recipes = one every 3rd day)
    per_day = n_total * float(k.get("creatives_cookbook_share", 0.17))
    n_book = int((day.toordinal() + 1) * per_day) - int(day.toordinal() * per_day)
    if any(i.startswith("book:") for i in day_ids):
        n_book = 0
    paid = []
    for _ in range(min(n_book, n_total - len(chosen))):
        if not books:
            break
        seas = {r["book"] for r in pool if r.get("window")}
        b = rng.choices(books, weights=[max(float(bw.get(x, 1)), 0.05) * (3 if x in seas else 1) for x in books])[0]
        if len(books) > 1:
            books.remove(b)  # different book for each cookbook pin of the day
        cands = [r for r in pool if r.get("book") == b and r not in paid]
        if cands:
            paid.append(rng.choices(cands, weights=[weight(r) for r in cands])[0])
    camp = k.get("campaign") or {}
    if camp and camp.get("start", "9999") <= day.isoformat() <= camp.get("end", "0000"):
        # January push: swap cookbook picks for dishes shown on the 31-Day Reset page and link them to the meal plan
        allowed = set(k.get("reset_slugs") or [])
        plan_pool = [r for r in pool if r.get("in_plan") and r["id"].split(":")[-1] in allowed and r not in paid]
        n_plan = round(len(paid) * float(camp.get("share", 0.5)))
        if not n_plan and paid and float(camp.get("share", 0.5)) > 0 and day.toordinal() % 2 == 0:
            n_plan = 1  # few recipes a day (3-5 variants each since 20 Dec): alternate days instead of rounding to 0
        for i in [j for j in range(len(paid)) if not paid[j].get("window")][:n_plan]:  # never swap out seasonal-book picks
            if not plan_pool:
                break
            r = rng.choices(plan_pool, weights=[weight(x) for x in plan_pool])[0]
            plan_pool.remove(r)
            paid[i] = dict(r, kind="plan", accent="#8C5A2B", soft="#F0E2D2", book_title="The 31-Day Plant-Based Reset",
                           link=f"https://{SITE}/reset-plan/?utm_source=pinterest&utm_medium=social&utm_campaign=reset-plan&utm_content={r['id'].split(':')[-1]}-fresh")
    chosen += paid
    blog = [r for r in pool if r["kind"] == "blog"]
    while len(chosen) < n_total and blog:
        r = rng.choices(blog, weights=[weight(r) for r in blog])[0]
        blog.remove(r)
        chosen.append(r)
    return [dict(r, title=safe_title(r["title"])) for r in chosen]


# ---------------------------------------------------------------- copy (LLM, validated) + template fallback
def facts(r):
    f = {}
    m = str(r.get("minutes") or "")  # "485 minutes" (chill time) is no selling point: over 90 min only the prep time is offered
    if m.isdigit() and int(m) <= 90: f["total_minutes"] = m
    elif r.get("prep"): f["prep_minutes"] = str(r["prep"])
    if r.get("protein_g") and str(r["protein_g"]).isdigit() and int(r["protein_g"]) >= 15: f["protein_g_per_serving"] = str(r["protein_g"])
    if r.get("serves"): f["serves"] = str(r["serves"])
    n = re.search(r"\b(\d)[- ]ingredient", r["title"], re.I)
    if n and int(n.group(1)) == len(r.get("ingredients") or []): f["ingredients"] = n.group(1)
    if r["kind"] == "plan":
        f["days_in_meal_plan"] = "31"
    if r["kind"] == "book":
        f["recipes_in_book"] = str(r["n_recipes"]); f["other_recipes_in_book"] = str(int(r["n_recipes"]) - 1)
    return f


_THEMES = []


def season_hint(day):
    act = [t for t in _THEMES if t.get("start", "9999") <= day.isoformat() <= t.get("end", "0000")]
    if act:  # content/calendar.json: what people are searching for 6-8 weeks before each seasonal peak
        return "; ".join(f"{t['angle']} (search phrases: {', '.join(t.get('keywords', [])[:4])})" for t in act) + \
               ". Use a seasonal angle only when it fits the dish naturally."
    m = day.month
    return {12: "mid-December into January: cozy winter, holiday hosting, New Year/January reset, meal prep",
            1: "January: New Year reset, Veganuary, meal prep, high-protein, cozy winter",
            2: "February: Valentine's, cozy late winter"}.get(m, f"month {m}: use seasonal angles that fit the dish")


DESSERT_RX = re.compile(r"cake|cookie|brownie|\bpie\b|tart|crumble|pudding|mousse|cheesecake|fudge|truffle|sorbet|ice cream|bark|bars?\b|slice|turtles|dessert|sweet(?! potato| \+| &)", re.I)
ONEPOT_RX = re.compile(r"one[- ]pot|one[- ]pan|skillet|sheet[- ]pan|soup|stew|chili|curry|dal\b|stroganoff|risotto", re.I)
PROTEIN_RX = re.compile(r"high[- ]protein", re.I)
DRINK_RX = re.compile(r"latte|cocoa|hot chocolate|smoothie|\bchai\b|\btea\b|milkshake|lemonade|coffee|eggnog", re.I)
DRINK_HOT = re.compile(r"latte|cocoa|hot chocolate|chai|tea|coffee", re.I)


def is_savoury(r):
    return r["feed"] in ("dinners", "everyday") and not DESSERT_RX.search(r["title"])


def protein_ok(r):
    """'high-protein' only when the recipe's own data says so (>=15 g/serving) or the recipe is a protein recipe."""
    return "protein_g_per_serving" in facts(r) or r.get("book") == "protein" or bool(PROTEIN_RX.search(r["title"] + " " + (r.get("keyword") or "")))


def search_phrases(r):
    """Head terms people type on Pinterest, only ones that are true for this recipe. Savoury pins aim at the savoury head terms
    (vegan dinner, easy vegan recipes, vegan meal prep, one-pot vegan): the dessert-only competitor doesn't rank there."""
    t = r["title"] + " " + (r.get("sub") or "") + " " + (r.get("keyword") or "")
    if DRINK_RX.search(r["title"]):
        ph = ["vegan drink recipe", "dairy-free latte" if re.search(r"latte|coffee|chai", r["title"], re.I) else "dairy-free drinks",
              "cozy winter drinks" if r.get("feed") != "breakfast" and DRINK_HOT.search(r["title"]) else "easy vegan recipes", "oat milk recipes"]
    elif (r["feed"] == "breakfast" or re.search(r"chia|overnight oats|baked oats|breakfast|pancake|granola", r["title"], re.I)) and not re.search(r"dessert", r["title"], re.I):
        ph = ["vegan breakfast ideas", "easy vegan breakfast", "meal prep breakfast", "dairy-free breakfast"]
    elif r["feed"] == "desserts" or DESSERT_RX.search(r["title"]):
        ph = ["vegan dessert recipe", "easy vegan dessert", "dairy-free dessert", "egg-free baking", "vegan baking"]
    else:
        ph = ["easy vegan dinner", "easy vegan recipes", "vegan meal prep", "vegan dinner recipes", "dairy-free dinner"]
        if ONEPOT_RX.search(t):
            ph.insert(1, "one-pot vegan dinner")
        if re.search(r"lunch|salad|wrap|bowl|sandwich", t, re.I):
            ph.append("vegan lunch ideas")
    if protein_ok(r):
        ph.insert(1, "high-protein vegan")
    return ph


PHRASE_RX = re.compile(r"vegan (dinner|dessert|breakfast|lunch|meal prep|baking|drinks?|recipes?)|oat milk|winter drinks|plant-based (dinner|recipes?|meals?)|dairy-free|egg-free|"
                       r"one-pot|meal prep|high-protein|weeknight dinner|comfort food|easy vegan|breakfast ideas|dessert ideas", re.I)
CTA_RX = re.compile(r"full recipe|get the recipe|find (this|the) recipe|save (this|it)|dream life cooking|31-day|more in |tap for|ingredients and steps", re.I)


def copy_prompt(r, n, day, brief):
    if r["kind"] == "plan":
        cta = ("meal-plan pin (January / Veganuary / New Year reset angle). Work 1-2 of these exact search phrases into the description, never the title, "
               "naturally: 'January meal plan', 'Veganuary recipes', 'healthy New Year recipes', 'vegan meal plan', 'meal prep for the week', "
               "'plant-based reset'. Never mention weight loss, detox, diets or body goals. End with a natural variant of "
               "'This recipe is part of The 31-Day Plant-Based Reset, a month of vegan meals planned for you with weekly shopping lists.'")
    else:
        cta = (f"cookbook pin (the recipe is in one of our cookbooks, not on a free page; say so plainly): end with a natural variant of 'Find this recipe and {int(r['n_recipes']) - 1} more in the cookbook {r['book_title']}.' and use the word cookbook"
               if r["kind"] == "book" else "recipe-page pin: end with one of these, a different one for each variant: 'Get the full recipe on Dream Life Cooking.', 'Full ingredients and steps are on Dream Life Cooking.', 'Tap for the free recipe.'")
    return f"""You write Pinterest pin copy for @dreamlifecooking. Follow this brief exactly:
---
{brief}
---
Season right now: {season_hint(day)}.
Recipe: {r['title']}
About: {r.get('sub') or ''}
Category: {r.get('category') or ''}  Search keyword: {r.get('keyword') or ''}
Key ingredients: {'; '.join(r.get('ingredients') or [])}
Facts you may use (the ONLY numbers allowed anywhere): {json.dumps(facts(r))}
Link type: {cta}
{"This recipe is from our Valentine's dessert cookbook: use Valentine's / Galentine's / date-night angles in the copy. " if r.get("window") else ""}The recipe is 100% vegan. Never mention Christmas.{" The holidays are over when this pin runs: never use the words holiday, festive, gingerbread, peppermint, yule, Thanksgiving or New Year's Eve." if holiday_off(day) else ""}
DESCRIPTION RULES (these replace the description rules in the brief): 250-450 characters, natural sentences, not stuffed, no hashtags.
1) Start with the dish name. 2) Work in 2-3 of these search phrases, reworded naturally so it reads like normal speech; never use two phrases in one sentence: {'; '.join(search_phrases(r))}.
3) Say what makes it good (texture, flavour, key ingredients, time or make-ahead). 4) End with the call to action for the link type above, optionally followed by "Save it for later."
Never claim health effects, weight loss, detox or body results. {"Only say high-protein if it fits (it does for this recipe)." if protein_ok(r) else "Do NOT say high-protein or protein-packed (no protein data for this recipe)."}
Never use bare animal words, even for vegan swaps: write "vegan butter", "soy yogurt" or "vegan cream cheese", not "butter", "yogurt" or "cream cheese".
Write {n} DIFFERENT variants. Each title targets a different SEARCH for the same dish (e.g. "Vegan Chocolate Tart", "Dairy-Free Chocolate Tart", "Chocolate Tart (No-Bake)"), and each description takes a different angle (texture, key ingredient, make-ahead, serving idea).
Each variant also needs on-image text for the pin graphic:
- title: START with the dish name people search, 3-8 words, 25-60 characters, plus at most ONE short plain modifier or meal type. No mood or occasion filler (busy weeknights, snowy nights, January meal plan). Never start with a number (write "Skillet Lasagna (55 Minutes)", not "55-Minute Skillet Lasagna"). No emoji by default; if one really fits, one at the end
- description: add information the title doesn't have (texture, key ingredients, timing, make-ahead), then the soft CTA
- overlay_title: the searchable dish name, short and punchy, max 6 words and 34 characters, no emoji
- overlay_benefit: a second on-image headline for an A/B test: the dish noun plus one plain benefit, max 6 words and 34 characters, no emoji, never a slogan, numbers only from the facts (e.g. "Chocolate Tart, No Oven", "Creamy Dairy-Free Lentil Soup")
- overlay_hook: a 2-4 word benefit line, max 26 characters, no emoji (e.g. "One-Pot · Weeknight Easy", "Ready in 25 Minutes"); never end on a bare number
- overlay_short: the dish name in 2-4 words, max 24 characters, no emoji (for a big-type text band, e.g. "Three Bean Chili", "Chocolate Tart")
- alt: alt text describing the dish photo, max 200 characters
Return JSON only: {{"variants":[{{"title":"...","description":"...","overlay_title":"...","overlay_benefit":"...","overlay_hook":"...","overlay_short":"...","alt":"..."}}]}}"""


def llm(prompt, keys):
    if keys.get("PROVIDER") == "codex":
        txt, _ = codex(prompt + "\nDo not run any commands. Reply with the JSON object only.", 300)
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            raise RuntimeError("codex returned no JSON: " + txt[:120])
        return json.loads(m.group(0))
    if keys.get("GEMINI_API_KEY"):
        model = keys.get("GEMINI_TEXT_MODEL", "gemini-2.5-flash")
        j = post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                 {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0}},
                 {"x-goog-api-key": keys["GEMINI_API_KEY"]}, 120)
        return json.loads(j["candidates"][0]["content"]["parts"][0]["text"])
    model = keys.get("OPENAI_TEXT_MODEL", "gpt-4.1-mini")
    j = post("https://api.openai.com/v1/chat/completions",
             {"model": model, "response_format": {"type": "json_object"}, "messages": [{"role": "user", "content": prompt}]},
             {"Authorization": f"Bearer {keys['OPENAI_API_KEY']}"}, 120)
    return json.loads(j["choices"][0]["message"]["content"])


def angle(t):
    parts = re.split(r"\s[–|-]\s|\(", t, maxsplit=1)
    return norm(parts[1]) if len(parts) > 1 else ""


RECENT_ANGLES = []  # filled by run(): title endings used in the last 14 days


def check(v, r, taken, day=None):
    """Return list of problems with a copy variant (empty = OK)."""
    p = []
    t, d = v.get("title", "").strip(), v.get("description", "").strip()
    ot, oh = v.get("overlay_title", "").strip(), v.get("overlay_hook", "").strip()
    if not (15 <= len(t) <= 65): p.append("title length (15-65)")
    if emoji_count(t) > 1 or (emoji_count(t) == 1 and emoji_count(t[-3:]) == 0): p.append("emoji")
    if not (250 <= len(d) <= 460): p.append("description length (250-450)")
    if "#" in d: p.append("hashtags in description")
    if len(set(m.group(0).lower() for m in PHRASE_RX.finditer(d))) < 2: p.append("description needs 2+ search phrases")
    if not CTA_RX.search(d[-160:]): p.append("description must end with the call to action")
    if r["kind"] == "book" and not re.search(r"cookbook", d, re.I): p.append("description must say the recipe is in the cookbook")
    if r["kind"] == "plan" and not re.search(r"31-day", d, re.I): p.append("description must say it is in the 31-day meal plan")
    if holiday_off(day) and HOLIDAY.search(" ".join(str(v.get(x) or "") for x in ("title", "description", "overlay_title", "overlay_benefit", "overlay_hook", "overlay_short"))): p.append("holiday word after 25 Dec")
    ob = v.get("overlay_benefit", "").strip()
    if PROTEIN_RX.search(" ".join((t, d, ot, oh, ob, str(v.get("overlay_short") or "")))) and not protein_ok(r): p.append("high-protein claim without protein data")
    osh = v.get("overlay_short", "").strip()
    if osh and (len(osh) > 26 or len(osh.split()) > 4 or emoji_count(osh)): p.append("overlay_short too long")
    if not ot or len(ot) > 40 or emoji_count(ot) or len(oh) > 30 or emoji_count(oh): p.append("overlay text")
    if re.search(r"\b[A-Z]{4,}\b", t + " " + ot + " " + oh): p.append("all caps")
    if any(re.search(r"\d\s*$", x) for x in (ot, oh, ob)): p.append("overlay ends on a bare number")
    if len(ot.split()) > 6 or (ob and (len(ob.split()) > 6 or len(ob) > 40 or emoji_count(ob))): p.append("overlay headline too long")
    dish_words = set(norm(r["title"]).split()) - {"vegan", "easy", "the", "a", "and", "with", "for", "of", "in", "cozy", "high", "protein"}
    if dish_words and not dish_words & set(norm(t).split()[:5]): p.append("title not keyword-first")
    if re.match(r"\s*\d", t): p.append("title starts with a number: put the dish first, time at the end (e.g. 'Skillet Lasagna (55 Minutes)')")
    allowed = set(facts(r).values())
    for s in (t, d, ot, oh, ob, osh):
        if BANNED.search(s): p.append("banned claim")
        if nonvegan(s): p.append("non-vegan word (write vegan butter / soy yogurt / vegan cream cheese)")
        for num in re.findall(r"\d+", re.sub(r"#\w+", "", s)):
            if num not in allowed: p.append(f"number {num} not in facts")
    if FILLER.search(t): p.append("filler title ending")
    nt = norm(t)
    if nt in taken or any(similar(nt, x) for x in taken) or tkey(t) in PLANNED_KEYS: p.append("duplicate title")
    return p


def template_copy(r, n, day):
    """Deterministic fallback (no LLM). Uses only real data."""
    dish = re.split(r"\s[(|–-]\s?|\s\(|:", r["title"])[0].strip()
    dish = re.sub(r"^\d+[- ](ingredient|minute)s?\s+", "", dish, flags=re.I)
    mins = r.get("minutes") if str(r.get("minutes") or "").isdigit() and int(r["minutes"]) <= 60 and not re.search(r"\d", dish) else None
    meal = {"desserts": "Dessert", "breakfast": "Breakfast", "dinners": "Dinner"}.get(r["feed"], "Meal")
    plain = lambda i: re.sub(r"^(optional:\s*)?[\d\s./¼½¾⅓⅔⅛–-]*\s*(\([^)]*\)\s*)?((cups?|tbsps?|tsps?|tablespoons?|teaspoons?|oz|ounces?|g|grams?|ml|lbs?|pounds?|cans?|scoops?|cloves?|slices?|blocks?|handfuls?|pinch)\b\.?\s*)?(of\s+)?", "", i.split(",")[0].strip(), flags=re.I)
    ings = ", ".join(x for x in (re.sub(r"\s*\(.*|\d+\S*\s*", "", plain(i)).strip().lower() for i in (r.get("ingredients") or [])) if x and not nonvegan(x) and x != "salt")
    ings = ", ".join(ings.split(", ")[:3])
    cta = {"book": f"Find this recipe and {int(r.get('n_recipes') or 1) - 1} more in the cookbook {r.get('book_title')}.",
           "plan": "It's one of the recipes in The 31-Day Plant-Based Reset meal plan."}.get(r["kind"], "Get the full recipe on Dream Life Cooking.")
    tag = "#" + re.sub(r"[^A-Za-z0-9]", "", dish.title())
    opts = [
        (dish, "Dairy-Free " + meal),
        (f"Dairy-Free {dish}" if re.search(r"vegan", dish, re.I) else f"Vegan {dish}", f"{mins} Minutes" if mins else "Easy & Plant-Based"),
        (f"{dish} (Easy {meal})", "Dairy-Free · Easy"),
        (f"Homemade {dish}", "Easy & Homemade"),
    ]
    ph = search_phrases(r)
    short = " ".join(dish.split()[:4])
    while len(short) > 24 and " " in short:  # drop whole leading words, never cut one
        short = short.split(" ", 1)[1]
    out = []
    for i in range(n):
        t, hook = opts[i % len(opts)]
        p0, p1 = ph[i % len(ph)], ph[(i + 1) % len(ph)]
        d = (f"{dish}, made with {ings}. {(r.get('sub') or '').rstrip('.') + '. ' if r.get('sub') else ''}"
             f"One of our favorite {re.sub(' ideas$', '', p0)} ideas, fully plant-based{f' and ready in {mins} minutes' if mins else ''}, "
             f"made with everyday ingredients. Pin it to your {p1} board for busy weeks. {cta} Save it for later.")
        if len(d) < 250:
            d = d.replace(" Save it for later.", " It keeps well, so leftovers make an easy next-day meal. Save it for later.")
        out.append({"title": t[:100], "overlay_title": dish if len(dish) <= 40 and len(dish.split()) <= 6 else short, "overlay_hook": hook[:30],
                    "overlay_short": short, "description": d[:450],
                    "alt": f"{dish}, vegan, styled food photo"[:200]})
    return out


def make_copy(r, n, day, cat, keys, taken):
    notes = []
    if keys.get("PROVIDER") == "codex" or keys.get("GEMINI_API_KEY") or keys.get("OPENAI_API_KEY"):
        good = []
        for attempt in range(3):
            try:
                vs = llm(copy_prompt(r, n + 1, day, cat["brief"]), keys).get("variants", [])
            except CodexLimit:
                raise
            except Exception as ex:
                notes.append(f"llm error {str(ex)[:120]}")
                time.sleep(4)
                continue
            for v in vs:
                probs = check(v, r, taken | {norm(g["title"]) for g in good}, day)
                if not probs and tkey(v["title"]) in {tkey(g["title"]) for g in good}:
                    probs = ["duplicate title"]
                if probs:
                    notes.append(f"rejected '{v.get('title', '')[:50]}': {', '.join(sorted(set(probs)))}")
                else:
                    good.append(v)
            if len(good) >= n:
                if len(good) > n:
                    SPARE[r["id"]] = good[n]
                return good[:n], "llm", notes
        if good:
            return good, "llm", notes
    vs = []
    for v in template_copy(r, n, day):
        probs = check(v, r, taken, day)
        if not probs and tkey(v["title"]) in {tkey(g["title"]) for g in vs}:
            probs = ["duplicate title"]
        if probs:
            notes.append(f"template rejected '{v['title'][:50]}': {', '.join(sorted(set(probs)))}")
        else:
            vs.append(v)
    return vs, "template", notes


# ---------------------------------------------------------------- photos
VISIBLE = ("blueberr", "strawberr", "raspberr", "cranberr", "banana", "mango", "lemon", "lime", "orange", "apple", "cherr", "peach", "pecan", "walnut", "pistachio",
           "chocolate chip", "spinach", "kale", "broccoli", "mushroom", "avocado", "cucumber", "tomato", "chickpea", "lentil", "edamame", "tofu", "corn", "carrot", "sweet potato", "basil")


def must_show(r, text):
    """Recipe ingredients the pin's own words promise ('Blueberry Oatmeal Cookies'): the photo has to show them."""
    ings = " ".join(r.get("ingredients") or []).lower()
    return [i.split(",")[0].strip() for i in (r.get("ingredients") or []) if any(w in i.lower() and w in text.lower() for w in VISIBLE)] if ings else []


def photo_prompt(r, design, colour, shot="hero", light="W", text=""):
    dish = r["title"]
    ings = ", ".join(i.split(",")[0] for i in (r.get("ingredients") or [])[:10])
    show = must_show(r, text)
    scene = DESIGNS[design].format(colour_name=COLOUR_NAMES.get(colour, "warm terracotta"), tone="soft pale" if light == "B" else "bold")
    return (f"{dish}. {r.get('sub') or ''} Made with: {ings}. {SHOTS.get(shot, SHOTS['hero'])} Scene: " + scene +
            LIGHT.get(light, LIGHT["W"]) + (f" These ingredients must be clearly visible: {', '.join(show)}." if show else "") + PHOTO_STYLE)


def gen_photo(r, design, colour, keys, shot="hero", light="W", text=""):
    prompt = photo_prompt(r, design, colour, shot, light, text)
    errs = []
    if keys.get("PROVIDER") == "codex":
        gen = Path.home() / ".codex" / "generated_images"
        for attempt in range(2):
            txt, t0 = codex("$imagegen Generate exactly one image (portrait 1024x1536). Do not run any shell commands and do not copy files; "
                            "just generate it and reply DONE.\n\nImage: " + prompt, 900)
            sid = LAST_CODEX_SESSION[0]
            pool = (gen / sid).glob("*.png") if sid and (gen / sid).is_dir() else gen.rglob("*.png")  # own session folder first (other jobs may run Codex too)
            new = sorted((f for f in pool if f.stat().st_mtime >= t0 - 1), key=lambda f: f.stat().st_mtime)
            if new:
                return new[-1].read_bytes(), "codex-gpt-image-2"
            errs.append(f"codex: no image ({txt[:100]})")
        raise RuntimeError("; ".join(errs))
    if keys.get("GEMINI_API_KEY"):
        models = [keys["GEMINI_IMAGE_MODEL"]] if keys.get("GEMINI_IMAGE_MODEL") else ["gemini-3.1-flash-image", "gemini-3.1-flash-image-preview", "gemini-2.5-flash-image"]
        for m in models:
            for attempt in range(2):
                try:
                    j = post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                             {"contents": [{"parts": [{"text": prompt}]}],
                              "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "2:3"}}},
                             {"x-goog-api-key": keys["GEMINI_API_KEY"]})
                    for c in j.get("candidates", []):
                        for part in c.get("content", {}).get("parts", []):
                            d = part.get("inlineData") or part.get("inline_data")
                            if d:
                                return base64.b64decode(d["data"]), m
                    errs.append(f"{m}: no image")
                except urllib.error.HTTPError as ex:
                    errs.append(f"{m}: HTTP {ex.code}")
                    if ex.code in (400, 403, 404):
                        break
                    time.sleep(6)
                except Exception as ex:
                    errs.append(f"{m}: {str(ex)[:80]}")
                    time.sleep(6)
    if keys.get("OPENAI_API_KEY"):
        m = keys.get("OPENAI_IMAGE_MODEL", "gpt-image-1")
        try:
            j = post("https://api.openai.com/v1/images/generations",
                     {"model": m, "prompt": prompt, "size": "1024x1536", "quality": keys.get("OPENAI_IMAGE_QUALITY", "medium"), "n": 1},
                     {"Authorization": f"Bearer {keys['OPENAI_API_KEY']}"})
            return base64.b64decode(j["data"][0]["b64_json"]), m
        except Exception as ex:
            errs.append(f"{m}: {str(ex)[:80]}")
    raise RuntimeError("; ".join(errs) or "no image key")


# ---------------------------------------------------------------- compose (Chrome headless, brand fonts)
def fonts_dir():
    for d in (HERE / "fonts", ROOT / "assets" / "fonts"):
        if (d / "Fraunces.ttf").exists():
            return d
    raise SystemExit("brand fonts not found")


def chrome():
    for c in (os.environ.get("CHROME"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and Path(c).exists():
            return c
    raise SystemExit("Chrome not found")


def fit(text, sizes):
    n = len(text)
    for limit, px in sizes:
        if n <= limit:
            return px
    return sizes[-1][1]


def mid_kicker(r):
    """Small caps line above the dish name on band-mid pins; numbers only from the recipe's own data."""
    f = facts(r)
    if DRINK_RX.search(r["title"]):
        m = f.get("total_minutes", "")
        return f"Vegan · Dairy-free · {m} min" if m.isdigit() and int(m) <= 30 else "Vegan · Dairy-free"
    if r["feed"] == "desserts" or DESSERT_RX.search(r["title"]):
        return "Vegan · No eggs · No dairy"
    if "protein_g_per_serving" in f:
        return f"Vegan · {f['protein_g_per_serving']}g protein"
    if f.get("total_minutes", "").isdigit() and int(f["total_minutes"]) <= 45:
        return f"Vegan · {f['total_minutes']} minutes"
    if ONEPOT_RX.search(r["title"]):
        return "Vegan · One pot · No dairy"
    return "Vegan · Dairy-free · Easy"


def paid_tag(r, pos):
    """Label on every pin that leads to a paid page: small cover + "In the cookbook" (21 Dec: the pin says what the tap opens)."""
    if r["kind"] not in ("book", "plan"):
        return "", ""
    cov = cover_file(r)
    top, name = ("In the cookbook", r.get("book_title", "")) if r["kind"] == "book" else ("In the meal plan", "31-Day Plant-Based Reset")
    css = (f".bt{{position:absolute;{pos};z-index:3;display:flex;align-items:center;gap:20px;background:#FBF7F1;color:#2B2620;border-radius:16px;padding:14px 28px 14px 14px;box-shadow:0 14px 36px -12px rgba(0,0,0,.55);text-align:left;white-space:nowrap}}"
           ".bt img{width:84px;height:109px;object-fit:cover;border-radius:5px;box-shadow:0 6px 14px -6px rgba(0,0,0,.5)}.bt b{display:block;font:800 32px/1.15 D}.bt span{display:block;margin-top:5px;font:600 22px/1.2 D;color:#5F564C}")
    img = f"<img src='{cov.as_uri()}'>" if cov else ""
    return css, f"<div class='bt'>{img}<div><b>{top}</b><span>{e(name)}</span></div></div>"


def stack_lines(name, maxw=800, maxh=430, lh=.94, ls=-.02, cap=170):
    """Biggest size at which the dish name fits in 1-4 lines (real font widths, never cuts a word). -> (px, lines)"""
    import itertools
    from PIL import ImageFont
    f = ImageFont.truetype(str(fonts_dir() / "DMSans.ttf"), 200)
    f.set_variation_by_axes([40, 900])  # axes: optical size, weight
    ws = name.upper().split()
    best = (0, [name.upper()])
    for k in range(1, min(4, len(ws)) + 1):
        for cut in itertools.combinations(range(1, len(ws)), k - 1):
            c = (0,) + cut + (len(ws),)
            lines = [" ".join(ws[c[i]:c[i + 1]]) for i in range(k)]
            wide = max(f.getlength(x) + len(x) * ls * 200 for x in lines)
            px = min(cap, int(maxw / wide * 200), int(maxh / (k * lh)))
            if px > best[0]:
                best = (px, lines)
    return best


def fraunces_em(text):
    """Width of a headline in em (brand serif, weight 650, the h1 letter-spacing)."""
    from PIL import ImageFont
    f = ImageFont.truetype(str(fonts_dir() / "Fraunces.ttf"), 200)
    ax = f.get_variation_axes()
    name = lambda a: (a["name"].decode() if isinstance(a["name"], bytes) else str(a["name"])).lower()
    f.set_variation_by_axes([144 if "optical" in name(a) else 650 if "weight" in name(a) else 100 if "soft" in name(a) else a["default"] for a in ax])
    return f.getlength(text) / 200 - .025 * len(text)


def pin_html(design, photo_uri, v, r, acc, soft, photo2_uri=None):
    fd = fonts_dir().as_uri()
    ot, oh = e(v["overlay_title"]), e(v["overlay_hook"])
    mins = r.get("minutes")
    base = (f"@font-face{{font-family:F;src:url('{fd}/Fraunces.ttf');font-weight:100 900}}"
            f"@font-face{{font-family:F;src:url('{fd}/Fraunces-Italic.ttf');font-weight:100 900;font-style:italic}}"
            f"@font-face{{font-family:D;src:url('{fd}/DMSans.ttf');font-weight:100 1000}}"
            "*{margin:0;padding:0;box-sizing:border-box}body{width:1000px;height:1500px;overflow:hidden;font-family:D;color:#2B2620;background:#FBF7F1;position:relative}"
            "h1{text-wrap:balance;font-family:F;font-weight:650;letter-spacing:-.025em;font-variation-settings:'SOFT' 100,'opsz' 144}"
            ".url{position:absolute;bottom:24px;left:0;right:0;text-align:center;font:700 21px D;letter-spacing:.22em;text-transform:uppercase}")
    sticker = (f"<div class='st'><b>{e(mins)}</b><span>minutes</span></div>" if mins and str(mins).isdigit() and int(mins) <= 60 else "")
    # click cue on recipe-page pins (MOVE 4c): tells people the full recipe is one tap away
    cue = (f"<div class='cue'>Full recipe →</div>" if r["kind"] == "blog" else "")
    base += (f".cue{{position:absolute;right:40px;top:40px;background:#2B2620;color:#fff;font:800 30px D;padding:18px 30px;border-radius:99px;box-shadow:0 12px 30px -10px rgba(0,0,0,.45);z-index:3}}")
    if design == "cover":  # cookbook / meal-plan pins: photo + the book cover mockup (MOVE 4c)
        ts = fit(v["overlay_title"], [(14, 112), (20, 100), (26, 88), (32, 78), (40, 68)])
        cov = cover_file(r)
        covimg = f"<img class='bk' src='{cov.as_uri()}'>" if cov else ""
        css = (f".ph{{position:absolute;left:0;right:0;top:0;height:960px;background:url('{photo_uri}') center/cover}}"
               f".band{{position:absolute;left:0;right:0;bottom:0;height:540px;background:{soft};padding:70px 400px 90px 60px;display:flex;flex-direction:column;justify-content:center}}"
               f".hook{{font:800 24px D;letter-spacing:.18em;text-transform:uppercase;color:{acc};margin-bottom:18px}}"
               f"h1{{font-size:{min(ts, 92)}px;line-height:.98;color:#2B2620}}"
               f".from{{margin-top:24px;font:700 26px D;color:{acc}}}"
               ".bk{position:absolute;right:46px;bottom:120px;width:330px;transform:rotate(4deg);border-radius:8px;box-shadow:0 34px 70px -24px rgba(0,0,0,.55)}"
               f".url{{color:{acc};opacity:.85}}")
        frm = f"{'In the cookbook' if r['kind'] == 'book' else 'In the meal plan'}: {e(r.get('book_title', ''))}" if r.get("book_title") else ""
        body = f"<div class='ph'></div><div class='band'><div class='hook'>{oh}</div><h1>{ot}</h1><div class='from'>{frm}</div></div>{covimg}<div class='url'>{SITE}</div>"
    elif design == "band-mid":  # 20 Dec: photo / centred text band / photo (adapted from the competitor's best savers, our own styling)
        osh = (v.get("overlay_short") or v["overlay_title"]).strip()
        ts = min(120, int(max(1, 880 / max(.1, fraunces_em(osh)))))  # one line only: two lines ran into the band's rules
        p2 = photo2_uri or photo_uri
        if acc in ("#2B2620", "#D9822B"):  # charcoal rules read heavy, saffron clashes: use the brand terracotta on this design
            acc = "#B5653F"
        css = (f".p1{{position:absolute;left:0;right:0;top:0;height:600px;background:url('{photo_uri}') center 42%/cover}}"
               f".p2{{position:absolute;left:0;right:0;bottom:0;height:600px;background:url('{p2}') center {'50%' if photo2_uri else '88%'}/cover}}"
               ".mid{position:absolute;left:0;right:0;top:600px;height:300px;background:#FBF7F1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:0 60px}"
               f".mid:before,.mid:after{{content:'';position:absolute;left:40px;right:40px;height:2px;background:{acc}}}.mid:before{{top:22px}}.mid:after{{bottom:22px}}"
               f".kick{{font:800 24px D;letter-spacing:.2em;text-transform:uppercase;color:{acc};margin-bottom:16px}}"
               f"h1{{font-size:{ts}px;line-height:1;color:#2B2620;white-space:nowrap}}"
               f".mu{{margin-top:18px;font:700 19px D;letter-spacing:.24em;text-transform:uppercase;color:#6E655B}}"
               ".cue{top:auto;bottom:40px}")
        tcss, tag = paid_tag(r, "right:40px;bottom:40px")
        css += tcss
        body = (f"<div class='p1'></div><div class='p2'></div><div class='mid'><div class='kick'>{e(mid_kicker(r))}</div>"
                f"<h1>{e(osh)}</h1><div class='mu'>{SITE}</div></div>{cue}{tag}")
    elif design == "stack":  # 23 Dec: two photos (or two crops), huge dish name on a clean card, small foot line; always the dish name
        px, lines = stack_lines((v.get("overlay_title") or v.get("overlay_short")).strip())
        foot_c = acc if acc not in ("#2B2620", "#D9822B") else "#C2412D"
        # the card hides the middle 1/3: push each crop so the dish sits in the part that stays visible
        low = f"background:url('{photo2_uri}') center 44%/cover" if photo2_uri else f"background:url('{photo_uri}') center 34%/118% auto;transform:scaleX(-1)"
        css = (f".p1{{position:absolute;left:0;right:0;top:0;height:750px;background:url('{photo_uri}') center 82%/cover}}"
               f".p2{{position:absolute;left:0;right:0;top:750px;height:750px;{low}}}"
               ".card{position:absolute;left:50%;top:750px;transform:translate(-50%,-50%);background:#fff;border-radius:30px;padding:34px 56px 38px;text-align:center;z-index:2}"
               f".card h1{{font:900 {px}px/.94 D;font-variation-settings:'opsz' 40;letter-spacing:-.02em;color:#1F1B17;white-space:nowrap}}"
               f".foot{{position:absolute;left:50%;bottom:44px;transform:translateX(-50%);z-index:2;background:{foot_c};color:#fff;font:800 34px/1 D;padding:19px 36px;border-radius:99px;white-space:nowrap}}")
        tcss, tag = paid_tag(r, "left:50%;bottom:44px;transform:translateX(-50%)")
        css += tcss
        foot = tag or f"<div class='foot'>Full free recipe at {SITE}</div>"  # paid pins never say "free"
        body = f"<div class='p1'></div><div class='p2'></div><div class='card'><h1>{'<br>'.join(e(x) for x in lines)}</h1></div>{foot}"
    elif design == "tall":  # 23 Dec: 1:2 pin, a full photo above and below, huge dish name on a card in the middle
        px, lines = stack_lines((v.get("overlay_title") or v.get("overlay_short")).strip(), maxw=840, maxh=440, cap=190)
        foot_c = acc if acc not in ("#2B2620", "#D9822B") else "#C2412D"
        low = f"background:url('{photo2_uri}') center 40%/cover" if photo2_uri else f"background:url('{photo_uri}') center 34%/118% auto;transform:scaleX(-1)"
        css = ("body{height:2000px}"
               f".p1{{position:absolute;left:0;right:0;top:0;height:1000px;background:url('{photo_uri}') center 70%/cover}}"
               f".p2{{position:absolute;left:0;right:0;top:1000px;height:1000px;{low}}}"
               ".card{position:absolute;left:50%;top:1000px;transform:translate(-50%,-50%);background:#fff;border-radius:32px;padding:36px 56px 42px;text-align:center;z-index:2}"
               f".card h1{{font:900 {px}px/.94 D;font-variation-settings:'opsz' 40;letter-spacing:-.02em;color:#1F1B17;white-space:nowrap}}"
               f".foot{{position:absolute;left:50%;bottom:54px;transform:translateX(-50%);z-index:2;background:{foot_c};color:#fff;font:800 36px/1 D;padding:21px 38px;border-radius:99px;white-space:nowrap}}")
        tcss, tag = paid_tag(r, "left:50%;bottom:54px;transform:translateX(-50%)")
        css += tcss
        foot = tag or f"<div class='foot'>Full free recipe at {SITE}</div>"
        body = f"<div class='p1'></div><div class='p2'></div><div class='card'><h1>{'<br>'.join(e(x) for x in lines)}</h1></div>{foot}"
    elif design == "band":
        ts = fit(v["overlay_title"], [(14, 118), (20, 104), (26, 92), (32, 80), (40, 70)])
        css = (f".ph{{position:absolute;left:0;right:0;top:0;height:1010px;background:url('{photo_uri}') center/cover}}"
               f".band{{position:absolute;left:0;right:0;bottom:0;height:490px;background:{acc};color:#fff;padding:70px 64px 80px;text-align:center;display:flex;flex-direction:column;justify-content:center;align-items:center}}"
               f".hook{{display:inline-block;background:#FBF7F1;color:{acc};font:800 25px D;letter-spacing:.16em;text-transform:uppercase;padding:14px 28px;border-radius:99px;margin-top:-118px;margin-bottom:34px;box-shadow:0 10px 30px -10px rgba(0,0,0,.35)}}"
               f"h1{{font-size:{ts}px;line-height:.98;color:#fff}}.url{{color:rgba(255,255,255,.78)}}"
               f".st{{position:absolute;top:46px;right:46px;width:150px;height:150px;border-radius:50%;background:#FBF7F1;color:{acc};display:flex;flex-direction:column;align-items:center;justify-content:center;transform:rotate(8deg);box-shadow:0 12px 30px -10px rgba(0,0,0,.4)}}"
               ".st b{font:700 58px/1 F}.st span{font:800 17px D;letter-spacing:.14em;text-transform:uppercase}")
        tcss, tag = paid_tag(r, "left:40px;top:40px")
        css += tcss
        body = f"<div class='ph'></div>{sticker if not cue else ''}{cue}{tag}<div class='band'><div class='hook'>{oh}</div><h1>{ot}</h1></div><div class='url'>{SITE}</div>"
    elif design == "overlay":
        ts = fit(v["overlay_title"], [(14, 128), (20, 112), (26, 98), (32, 86), (40, 74)])
        css = (f".ph{{position:absolute;inset:0;background:url('{photo_uri}') center/cover}}"
               ".sh{position:absolute;left:0;right:0;top:0;height:720px;background:linear-gradient(rgba(20,16,12,.72),rgba(20,16,12,.35) 60%,rgba(20,16,12,0))}"
               ".top{position:absolute;left:64px;right:64px;top:84px;text-align:center;color:#fff}"
               f".hook{{display:inline-block;background:{acc};color:#fff;font:800 25px D;letter-spacing:.16em;text-transform:uppercase;padding:13px 26px;border-radius:8px;margin-bottom:28px}}"
               f"h1{{font-size:{ts}px;line-height:.97;text-shadow:0 4px 30px rgba(0,0,0,.35)}}"
               f".cta{{position:absolute;left:50%;bottom:74px;transform:translateX(-50%);background:#FBF7F1;color:{acc};font:800 30px D;padding:24px 46px;border-radius:99px;white-space:nowrap;box-shadow:0 16px 40px -12px rgba(0,0,0,.5)}}"
               ".url{color:rgba(255,255,255,.9);bottom:28px;text-shadow:0 2px 10px rgba(0,0,0,.6)}")
        tcss, tag = paid_tag(r, "left:50%;bottom:74px;transform:translateX(-50%)")  # paid pins: the label replaces the button
        css += tcss
        cta = tag or "<div class='cta'>Get the full recipe →</div>"
        body = f"<div class='ph'></div><div class='sh'></div><div class='top'><div class='hook'>{oh}</div><h1>{ot}</h1></div>{cta}<div class='url'>{SITE}</div>"
    else:  # poster
        ts = fit(v["overlay_title"], [(14, 124), (20, 110), (26, 98), (32, 88), (40, 78)])
        css = (f"body{{background:{soft}}}.top{{position:absolute;left:60px;right:60px;top:0;height:400px;padding-top:10px;text-align:center;display:flex;flex-direction:column;justify-content:center}}"
               f".hook{{font:800 25px D;letter-spacing:.2em;text-transform:uppercase;color:{acc};margin-bottom:20px}}"
               f"h1{{font-size:{ts}px;line-height:.98;color:{acc}}}"
               f".ph{{position:absolute;left:70px;right:70px;bottom:90px;height:1010px;border-radius:34px;background:url('{photo_uri}') center/cover;box-shadow:0 40px 80px -30px rgba(0,0,0,.45)}}"
               f".st{{position:absolute;left:34px;bottom:960px;width:160px;height:160px;border-radius:50%;background:{acc};color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;transform:rotate(-9deg);box-shadow:0 12px 30px -10px rgba(0,0,0,.4);z-index:2}}"
               ".st b{font:700 62px/1 F}.st span{font:800 17px D;letter-spacing:.14em;text-transform:uppercase}"
               f".url{{color:{acc};opacity:.8}}.cue{{top:auto;bottom:130px;right:96px}}")
        tcss, tag = paid_tag(r, "right:96px;bottom:130px")
        css += tcss
        body = f"<div class='top'><div class='hook'>{oh}</div><h1>{ot}</h1></div><div class='ph'></div>{sticker}{cue}{tag}<div class='url'>{SITE}</div>"
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{base}{css}</style></head><body>{body}</body></html>"


def shot(doc, out_jpg, tmp, height=1500):
    from PIL import Image
    hp = Path(tmp) / (out_jpg.stem + ".html")
    hp.write_text(doc, encoding="utf-8")
    png = Path(tmp) / (out_jpg.stem + ".png")
    subprocess.run([chrome(), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--allow-file-access-from-files",
                    "--force-device-scale-factor=1", f"--window-size=1000,{height}", "--virtual-time-budget=8000",
                    f"--screenshot={png}", hp.as_uri()], check=True, capture_output=True, timeout=120)
    Image.open(png).convert("RGB").crop((0, 0, 1000, height)).save(out_jpg, "JPEG", quality=86, optimize=True, progressive=True)


def prep_photo(data_or_path, dst, min_side=500):
    from PIL import Image, ImageOps
    import io
    im = Image.open(io.BytesIO(data_or_path) if isinstance(data_or_path, bytes) else data_or_path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    if im.width < min_side or im.height < min_side:
        raise RuntimeError(f"photo too small {im.size}")
    im.thumbnail((1400, 2100))
    im.save(dst, "JPEG", quality=92)
    return Path(dst).as_uri()


# ---------------------------------------------------------------- gallery + run
def gallery(site, items):
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    rows = [x for x in items if x["date"][:10] >= cut][::-1]
    by = {}
    for x in rows:
        by.setdefault(x["date"][:10], []).append(x)
    body = ""
    for d, xs in by.items():
        cards = "".join(f"<div class='c'><a href='{e(x['image'])}'><img src='{e(x['image'])}' loading='lazy'></a><div><small>{e(x['board'])} · {e(x['design'])} · {e(x.get('copy_source'))}</small>"
                        f"<b>{e(x['title'])}</b><p>{e(x['description'])}</p><a href='{e(x['link'])}'>{e(x['link'][:60])}…</a></div></div>" for x in xs)
        body += f"<h2>{d} <span>{len(xs)} fresh pins</span></h2><div class='g'>{cards}</div>"
    doc = ("<!doctype html><html><head><meta charset='utf-8'><meta name='robots' content='noindex,nofollow'><meta name='viewport' content='width=device-width,initial-scale=1'>"
           "<title>Fresh AI pins</title><style>body{font:15px/1.5 system-ui;background:#FBF7F1;color:#2B2620;max-width:1200px;margin:0 auto;padding:24px}h1{font-family:Georgia}"
           "h2{margin-top:32px;border-bottom:1px solid #e6ddd0}h2 span{font-size:13px;color:#6E655B;font-weight:400}.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:16px}"
           ".c{display:flex;gap:12px;background:#fff;border:1px solid #e6ddd0;border-radius:10px;padding:10px}.c img{width:140px;height:210px;object-fit:cover;border-radius:6px}"
           ".c b{display:block;margin:4px 0}.c p{font-size:12.5px;color:#6E655B;margin:0 0 4px}.c small{color:#B5653F;font-size:11px}.c a{font-size:11px;color:#56603F;word-break:break-all}</style></head>"
           f"<body><h1>Fresh AI pins (last 30 days)</h1><p>{len(rows)} pins, made daily by the GitHub Action and posted through the RSS feeds. "
           f"<a href='/pins-calendar/'>Full pin calendar</a></p>{body or '<p>No fresh pins yet.</p>'}</body></html>")
    (site / "cp" / "index.html").write_text(doc, encoding="utf-8")


# fresh pins go live spread over the day (UTC) = 7:00, 9:30, 12:00, 14:30, 17:30, 19:00, 20:30, 21:30 Eastern:
# breakfast scroll, lunch, after-school and the evening dinner/dessert peak. The GitHub Action releases them every 2 h.
PIN_SLOTS_UTC = ["12:00", "14:30", "17:00", "19:30", "22:30", "00:00+", "01:30+", "02:30+"]


def pin_slot(day, num, now):
    hh, mm = PIN_SLOTS_UTC[(num - 1) % len(PIN_SLOTS_UTC)].rstrip("+").split(":")
    t = dt.datetime(day.year, day.month, day.day, int(hh), int(mm), tzinfo=dt.timezone.utc)
    if PIN_SLOTS_UTC[(num - 1) % len(PIN_SLOTS_UTC)].endswith("+"):
        t += dt.timedelta(days=1)  # after midnight UTC = same evening in North America
    return max(t, now).strftime("%Y-%m-%dT%H:%M:%SZ")


GENERIC_WORDS = set("vegan easy the a and with for of in cozy high protein creamy soft chewy rich hot meal prep friendly breakfast dinner homemade classic hearty".split())


def names_dish(line, r):
    return bool(set(norm(line).split()) & (set(norm(r["title"]).split()) - GENERIC_WORDS))


NO_SRC = [False]  # --no-src: scratch/dry runs don't write content/creatives_src (the video pins read real runs from there)


def variant_plan(r, n, day, ri):
    """(design, shot, light, headline) for each of a recipe's n variants (20 Dec, competitor teardown).
    - shots are all different; variant 1 (2nd pin) is always the reveal: inside bite or macro
    - band-mid is in every recipe's set from 3 variants up (3rd A/B arm, headline C), never on variant 1
    - recipe pages with 4+ variants (23 Dec, top-pin study): the 2nd is "tall" (1:2) and the 4th "stack" (2:3), both dish name only, so
      3 of 4 fresh recipe pins use the two-photo look of the top-ranking pins and the two sizes are compared on the same recipe
    - light alternates bright/warm so ~half of new photos are bright (-lB)."""
    rng = random.Random(day.toordinal() * 31 + ri)
    first = rng.choice(["hero", "overhead"])
    reveal = rng.choice(["inside", "macro"])
    rest = [x for x in ("overhead" if first == "hero" else "hero", "lifestyle", "macro" if reveal == "inside" else "inside")]
    shots = ([first, reveal] + rest)[:n] if n <= 5 else [first, reveal] + rest + rng.sample(list(SHOTS), n - 5)
    pool = ["band", "overlay", "cover"] if r["kind"] in ("book", "plan") else ["band", "overlay", "poster"]
    rng.shuffle(pool)
    designs = []
    for vi in range(n):
        if r["kind"] == "blog" and n >= 4 and vi in (1, 3):
            designs.append("tall" if vi == 1 else "stack")
        elif vi == 2 or (n == 2 and vi == 0 and (day.toordinal() + ri) % 3 == 0):
            designs.append("band-mid")
        else:
            designs.append(pool[len([d for d in designs if d not in ("band-mid", "stack", "tall")]) % len(pool)])
    heads = ["C" if d == "band-mid" else "A" if d in ("stack", "tall") else None for d in designs]
    ab = (day.toordinal() + ri) % 2  # alternate who starts, so A and B get the same share over time
    k = 0
    for vi in range(n):
        if heads[vi] is None:  # A, B, then alternating from a day-dependent start
            heads[vi] = "AB"[k] if k < 2 else "AB"[(k + ab) % 2]
            k += 1
    lights = ["B" if (vi + day.toordinal() + ri) % 2 == 0 else "W" for vi in range(n)]
    return list(zip(designs, shots, lights, heads))


def run(site, day, force=False, dry=False, provider=None):
    keys = load_env()
    if provider == "codex":
        if not codex_bin():
            raise SystemExit("codex CLI not found (npm i -g @openai/codex, then codex login)")
        keys["PROVIDER"] = "codex"
    cat = json.load(open(site / "_creatives" / "catalog.json", encoding="utf-8"))
    log_p = site / "_feeds" / "creatives.json"
    log = json.load(open(log_p, encoding="utf-8")) if log_p.exists() else {"items": []}
    items = log["items"]
    (site / "cp").mkdir(exist_ok=True)
    runs_p = site / "cp" / "runs.json"
    runs = json.load(open(runs_p, encoding="utf-8")) if runs_p.exists() else []
    k = dict(cat["knobs"])
    st_p = ROOT / "content" / "optimizer_state.json"  # local knobs win over the (possibly older) deployed catalog
    if st_p.exists():
        st = json.load(open(st_p, encoding="utf-8"))
        k.update({x: st[x] for x in ("creatives_per_day", "creatives_variants", "creatives_cookbook_share", "creatives_monthly_cap", "creatives_clicked", "topic_boost") if x in st})
        cat = dict(cat, knobs=k)
    k["reset_slugs"] = sorted(reset_slugs(site))  # dishes the live /reset-plan/ page really shows
    cat = dict(cat, knobs=k)
    brief_p = ROOT / "content" / "PIN_COPY_BRIEF.md"  # same for the copy brief
    if brief_p.exists():
        cat = dict(cat, brief=brief_p.read_text(encoding="utf-8"))
    global _THEMES
    _THEMES = k.get("themes") or []
    month = day.strftime("%Y-%m")
    dkey = lambda x: x.get("day") or x["date"][:10]
    have = sum(1 for x in items if dkey(x) == day.isoformat())
    target = int(k.get("creatives_per_day", 3)) * max(1, min(5, int(k.get("creatives_variants", 2))))
    if not force and have >= target - 1:  # day is full (a day cut short by the Codex limit gets topped up next run)
        print(f"{day}: already has {have} fresh pins"); return
    used_month = sum(1 for x in items if x["date"][:7] == month)
    budget = int(k.get("creatives_monthly_cap", 300)) - used_month
    n_rec, n_var = int(k.get("creatives_per_day", 3)), max(1, min(5, int(k.get("creatives_variants", 2))))
    if budget < n_var:
        print(f"monthly cap reached ({used_month} images in {month})"); return
    n_rec = min(n_rec, budget // n_var)
    if have and not force:
        n_rec = min(n_rec, max(1, (target - have) // n_var))
    if not (keys.get("PROVIDER") or keys.get("GEMINI_API_KEY") or keys.get("OPENAI_API_KEY")) and not dry:
        print("No GEMINI_API_KEY / OPENAI_API_KEY: nothing generated"); return
    planned = planned_titles()
    PLANNED_KEYS.update(tkey(x) for x in planned)
    # the plain dish name is allowed (a recipe page title is not a pin title); older catalogs still list the page titles
    taken = (set(cat["titles"]) - {norm(r["title"]) for r in cat["recipes"]}) | {norm(x["title"]) for x in items} | {norm(x) for x in planned}
    cut14 = (day - dt.timedelta(days=14)).isoformat()
    RECENT_ANGLES[:] = [angle(x["title"]) for x in items if (x.get("day") or x["date"][:10]) >= cut14]
    chosen = pick(cat, items, day, n_rec)
    start_n = 1 + sum(1 for x in items if dkey(x) == day.isoformat())
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    # pins go live on their own day at 10:00 UTC (the 10:15 UTC Action releases them); today's batch goes live now
    slot = max(now, dt.datetime(day.year, day.month, day.day, 10, tzinfo=dt.timezone.utc))  # run-level default
    summary = {"date": slot.strftime("%Y-%m-%dT%H:%M:%SZ"), "made_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "made": 0, "failed": [], "models": [], "copy": [], "notes": []}
    designs = list(DESIGNS)
    rng = random.Random(day.toordinal())
    with tempfile.TemporaryDirectory() as tmp:
        for ri, r in enumerate(chosen):
            if dry:
                print("would make", n_var, r["kind"], "pins for", r["id"], r["title"], r["link"][:60]); continue
            if r["kind"] == "blog" and "/recipe/" not in r["link"]:  # recipe pins always land on their own recipe page
                summary["failed"].append(f"{r['id']}: not a /recipe/ link ({r['link'][:60]})"); continue
            vs, src, notes = make_copy(r, n_var, day, cat, keys, taken)
            summary["notes"] += [f"{r['id']}: {n}" for n in notes[:6]]
            plan_v = variant_plan(r, len(vs), day, ri)
            photos = {}  # vi -> prepared photo uri (band-mid reuses the reveal shot of the same recipe for its lower half)
            for vi, (v, (design, shot_k, light, hl)) in enumerate(zip(vs, plan_v)):
                # headline arms: A = dish name, B = benefit/curiosity line, C = band-mid text band (short dish name, big serif)
                if hl == "B":  # the pin must still name the dish: the benefit line shares a dish word, and the small line is the dish name
                    if v.get("overlay_benefit") and names_dish(v["overlay_benefit"], r):
                        v = dict(v, overlay_title=v["overlay_benefit"], overlay_hook=(v.get("overlay_short") or v["overlay_title"]).strip()[:30])
                    else:
                        hl = "A"
                acc, soft = (r["accent"], r["soft"]) if (r.get("accent") and vi == 0) else PALETTE[(day.toordinal() + ri * 3 + vi) % len(PALETTE)]
                num = start_n + summary["made"]
                name = f"{day.isoformat()}-{num}"
                tag = f"h{hl}-l{light}-s{SHOT_TAG[shot_k]}"
                try:
                    data, model = gen_photo(r, design, acc, keys, shot_k, light, " ".join(str(v.get(x) or "") for x in ("title", "overlay_title", "overlay_hook")))
                    uri = prep_photo(data, Path(tmp) / f"{name}-photo.jpg")
                    photos[vi] = uri
                    if (ROOT / "content").is_dir() and not NO_SRC[0]:  # local runs keep the raw photo for video pins (tools/video_pins.py)
                        (ROOT / "content" / "creatives_src").mkdir(exist_ok=True)
                        shutil.copy(Path(tmp) / f"{name}-photo.jpg", ROOT / "content" / "creatives_src" / f"{name}.jpg")
                    p2 = photos.get({1: 0, 2: 1, 3: 2}.get(vi, 1), photos.get(0) if vi else None) if design in ("band-mid", "stack", "tall") and vi else None
                    shot(pin_html(design, uri, v, r, acc, soft, p2), site / "cp" / f"{name}.jpg", tmp, 2000 if design == "tall" else 1500)
                except CodexLimit:
                    raise
                except Exception as ex:
                    summary["failed"].append(f"{r['id']} {design}: {str(ex)[:160]}")
                    continue
                taken.add(norm(v["title"])); PLANNED_KEYS.add(tkey(v["title"]))
                RECENT_ANGLES.append(angle(v["title"]))
                items.append({"i": f"cp-{name}", "feed": r["feed"], "board": FEED_BOARDS[r["feed"]], "title": v["title"].strip(),
                              "description": v["description"].strip(), "alt": v.get("alt", "")[:200],
                              "link": r["link"].replace("-fresh", f"-fresh-{design}-{tag}") if r["kind"] in ("book", "plan") else r["link"] + f"&utm_content=fresh-{design}-{tag}-{name}",
                              "headline": hl, "shot": shot_k, "light": light, "variant": vi + 1,
                              "image": f"https://{SITE}/cp/{name}.jpg", "date": pin_slot(day, num, now), "day": day.isoformat(), "recipe_id": r["id"],
                              "design": design, "model": model, "copy_source": src,
                              **({"spare_copy": SPARE.pop(r["id"])} if vi == 0 and r["id"] in SPARE else {})})
                summary["made"] += 1
                summary["models"].append(model)
                summary["copy"].append(src)
                json.dump(log, open(log_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)  # save as we go
    summary["models"] = sorted(set(summary["models"]))
    summary["copy"] = sorted(set(summary["copy"]))
    if not dry:
        runs.append(summary)
        json.dump(runs[-120:], open(runs_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(log, open(log_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        gallery(site, items)
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    return summary["made"]


def offline(out, n, day):
    """Local preview with existing photos + template copy (no API calls, nothing scheduled)."""
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    recipes = build_catalog(Path(tempfile.mkdtemp()))
    cat = {"knobs": {"creatives_cookbook_share": 0.67}, "recipes": [r for r in recipes if r.get("photo_local")]}
    chosen = pick(cat, [], day, n)
    designs = list(DESIGNS)
    with tempfile.TemporaryDirectory() as tmp:
        for ri, r in enumerate(chosen):
            vs = template_copy(r, 3, day)
            for vi, (v, design) in enumerate(zip(vs, designs)):
                acc, soft = (r["accent"], r["soft"]) if (r.get("accent") and vi == 0) else PALETTE[(ri * 3 + vi) % len(PALETTE)]
                uri = prep_photo(r["photo_local"], Path(tmp) / f"p{ri}{vi}.jpg", 300)
                dst = out / f"sample-{ri + 1}-{design}.jpg"
                shot(pin_html(design, uri, v, r, acc, soft), dst, tmp)
                print(dst.name, "|", v["title"])


if __name__ == "__main__":
    a = sys.argv[1:]
    val = lambda f, d=None: a[a.index(f) + 1] if f in a else d
    day = dt.date.fromisoformat(val("--date")) if "--date" in a else dt.datetime.now(dt.timezone.utc).date()
    if "--selftest" in a:  # CI check: compose all 3 designs from a plain test image (no API, nothing published)
        from PIL import Image
        site = Path(val("--site", ".")).resolve(); cat = json.load(open(site / "_creatives" / "catalog.json", encoding="utf-8"))
        r = next(x for x in cat["recipes"] if x["kind"] == "book" and x.get("minutes"))
        out = Path(val("--out", "selftest")); out.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            Image.new("RGB", (1024, 1536), "#C9A27A").save(Path(tmp) / "t.jpg")
            for d, v in zip(DESIGNS, template_copy(r, len(DESIGNS), day)):
                shot(pin_html(d, (Path(tmp) / "t.jpg").as_uri(), v, r, r["accent"], r["soft"]), out / f"{d}.jpg", tmp)
                print("rendered", out / f"{d}.jpg", (out / f"{d}.jpg").stat().st_size)
    elif "--catalog" in a:
        build_catalog(Path(val("--catalog")))
    elif "--offline" in a:
        offline(val("--out", str(ROOT / "build" / "creatives_samples")), int(val("--n", 3)), day)
    else:
        site = Path(val("--site", ".")).resolve()
        NO_SRC[0] = "--no-src" in a
        made = 0
        if "--dry" not in a:
            apply_image_fixes(site)
        try:
            for i in range(int(val("--days", 1))):  # --days 7 = make the next 7 days ahead (weekly batch); skips days already done
                made += run(site, day + dt.timedelta(days=i), force="--force" in a, dry="--dry" in a, provider=val("--provider")) or 0
        except CodexLimit as ex:
            print(f"STOPPED: {ex}. Pins made so far are kept; the next run fills the rest.", flush=True)
            sys.exit(0)
        if made == 0 and "--dry" not in a and "--allow-empty" not in a:
            sys.exit(1)
