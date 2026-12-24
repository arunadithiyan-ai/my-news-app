import calendar
import json
import os
import re
import time
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import feedparser
import requests
import trafilatura

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.now(IST)

GOLD_CITIES = {
    "Karur": "https://www.goodreturns.in/gold-rates/karur.html",
    "Chennai": "https://www.goodreturns.in/gold-rates/chennai.html",
    "Coimbatore": "https://www.goodreturns.in/gold-rates/coimbatore.html",
    "Bengaluru": "https://www.goodreturns.in/gold-rates/bangalore.html",
    "Coorg (Madikeri)": "https://www.goodreturns.in/gold-rates/madikeri.html",
    "Mysuru": "https://www.goodreturns.in/gold-rates/mysore.html",
    "Mumbai": "https://www.goodreturns.in/gold-rates/mumbai.html",
}

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
}

GEMINI_MODEL = "gemini-3.5-flash-lite"
SEEN_FILE = "seen.json"
NEWS_FILE = "news.json"
MAX_SEEN = 500
MAX_PER_CATEGORY = 5
BREAKING_SCORE = 9
CUTOFF = NOW - timedelta(hours=14)
API_DELAY_SECONDS = 2.0
RSS_TIMEOUT = 12
SIMILARITY_THRESHOLD = 0.65

FEEDS = {
    "Wars & Conflicts": [
        "https://news.google.com/rss/search?q=Russia+Ukraine+war&hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss/search?q=Iran+Middle+East+war+conflict&hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss/search?q=Dubai+UAE+conflict+war+tension&hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss/search?q=world+war+conflict+news&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Karur News": [
        "https://news.google.com/rss/search?q=Karur+Tamil+Nadu&hl=en-IN&gl=IN&ceid=IN:en",
        "https://news.google.com/rss/search?q=Karur+news&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Tamil Nadu Business": [
        "https://news.google.com/rss/search?q=Tamil+Nadu+business+economy&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Tamil Nadu Politics": [
        "https://news.google.com/rss/search?q=Tamil+Nadu+politics&hl=en-IN&gl=IN&ceid=IN:en",
        "https://www.thehindu.com/news/national/tamil-nadu/feeder/default.rss",
    ],
    "India Business": [
        "https://economictimes.indiatimes.com/rssfeedsdefault.cms",
        "https://www.livemint.com/rss/markets",
        "https://www.thehindubusinessline.com/news/feeder/default.rss",
    ],
    "World Business": [
        "https://feeds.bbci.co.uk/news/business/rss.xml",
        "https://www.livemint.com/rss/global",
    ],
    "Indian Politics": [
        "https://news.google.com/rss/search?q=India+politics&hl=en-IN&gl=IN&ceid=IN:en",
        "https://www.thehindu.com/news/national/feeder/default.rss",
    ],
    "Premier League": [
        "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml",
        "https://news.google.com/rss/search?q=Premier+League&hl=en-GB&gl=GB&ceid=GB:en",
    ],
    # Optional topics friends can enable in Customize
    "Karnataka News": [
        "https://news.google.com/rss/search?q=Karnataka+Coorg+Kodagu+Bengaluru&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Mysuru News": [
        "https://news.google.com/rss/search?q=Mysuru+Mysore+news&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Coorg News": [
        "https://news.google.com/rss/search?q=Coorg+Kodagu+Madikeri+news&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Tech & AI": [
        "https://feeds.bbci.co.uk/news/technology/rss.xml",
        "https://news.google.com/rss/search?q=Artificial+Intelligence+technology&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Startups": [
        "https://news.google.com/rss/search?q=India+startup+funding&hl=en-IN&gl=IN&ceid=IN:en",
    ],
    "Cricket": [
        "https://news.google.com/rss/search?q=Indian+cricket+team&hl=en-IN&gl=IN&ceid=IN:en",
    ],
}

MIN_SCORE = {
    "Wars & Conflicts": 5,
    "Karur News": 4,
    "Tamil Nadu Business": 5,
    "Tamil Nadu Politics": 5,
    "India Business": 6,
    "World Business": 6,
    "Indian Politics": 5,
    "Premier League": 5,
    "Karnataka News": 5,
    "Mysuru News": 4,
    "Coorg News": 4,
    "Tech & AI": 6,
    "Startups": 6,
    "Cricket": 5,
}


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_seen(seen_list):
    with open(SEEN_FILE, "w") as f:
        json.dump(seen_list[-MAX_SEEN:], f, indent=2)


def is_similar_title(new_title, seen_titles, threshold=SIMILARITY_THRESHOLD):
    clean_new = new_title.lower().strip()
    for t in seen_titles:
        if SequenceMatcher(None, clean_new, t.lower().strip()).ratio() >= threshold:
            return True
    return False


def fetch_rss(url):
    try:
        res = requests.get(url, headers=BROWSER_HEADERS, timeout=RSS_TIMEOUT)
        res.raise_for_status()
        return feedparser.parse(res.content)
    except Exception as e:
        print(f"  -> RSS fetch failed ({url[:55]}...): {e}")
        return None


def ask_ollama(prompt, max_retries=3):
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={api_key}"
        )
        for attempt in range(max_retries):
            res = requests.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.2,
                    },
                },
                timeout=60,
            )
            if res.status_code in (429, 503):
                wait = 8 * (2 ** attempt)
                print(
                    f"    [rate/server {res.status_code}] waiting {wait}s "
                    f"before retry {attempt + 1}/{max_retries}..."
                )
                time.sleep(wait)
                continue
            res.raise_for_status()
            text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
            time.sleep(API_DELAY_SECONDS)
            return json.loads(text)
        res.raise_for_status()

    res = requests.post(
        "http://localhost:11434/api/generate",
        json={
            "model": "qwen3:8b",
            "prompt": prompt,
            "format": "json",
            "stream": False,
        },
        timeout=90,
    )
    return json.loads(res.json()["response"])


def fetch_gold_by_city():
    prev_news = load_json(NEWS_FILE, {})
    prev_gold = prev_news.get("gold_by_city", {})
    results = {}

    for city, url in GOLD_CITIES.items():
        print(f"\nFetching Gold Price for {city}...")
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=15)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")

            text = trafilatura.extract(r.text, include_tables=True) or ""
            if not text:
                raise RuntimeError("No text extracted")

            prompt = f"""Extract today's 1-gram gold prices in {city} AND whether each increased, decreased, or stayed unchanged compared to the previous day using the (+/-) numbers in the "Today Gold Price Per Gram" table.
Do NOT add fluff, history, or advice.
Reply ONLY with valid JSON:
{{
  "bullets": [
    "24K: ₹X,XXX/g (increased/decreased by ₹XX vs yesterday)",
    "22K: ₹X,XXX/g (increased/decreased by ₹XX vs yesterday)",
    "18K: ₹X,XXX/g (increased/decreased by ₹XX vs yesterday)"
  ]
}}

Text:
{text[:6000]}
"""
            ai = ask_ollama(prompt)
            bullets = ai.get("bullets", [])[:3]
            if bullets:
                results[city] = {
                    "title": f"Gold Rate Today — {city} (1g)",
                    "link": url,
                    "bullets": bullets,
                }
                print(f"  -> KEPT ({city})")
            else:
                raise RuntimeError("Empty bullets")
        except Exception as e:
            print(f"  -> Failed for {city} ({e})")
            if city in prev_gold:
                results[city] = prev_gold[city]
                print(f"  -> Reused previous cached rate for {city}.")

    return results


def score_and_summarize(category, title, text):
    prompt = f"""You are a strict Chief Editor for a personalized, zero-gossip news app.
Score this article's importance from 1 to 10:
- 9-10: Major breaking event, major war escalation/ceasefire, market crash, major policy/law, election result, RBI/Fed decision.
- 7-8: Significant conflict update, business/economic/local impact, major investment, big Premier League/Cricket result.
- 4-6: Routine update, opinion piece, minor news.
- 1-3: Fluff, clickbait, gossip, horoscope, ads.

Category: {category}
Write 3 short, factual bullet points (max 18 words each) ONLY if score >= 4.
CRITICAL: NEVER invent names, numbers, or facts not explicitly stated in the title or text.

Reply ONLY with valid JSON:
{{
  "score": 8,
  "bullets": ["Point 1", "Point 2", "Point 3"]
}}

Title: {title}
Article:
{text[:5000]}
"""
    return ask_ollama(prompt)


def verify_numbers(bullets, source_text):
    normalized_source = source_text.replace(",", "")
    missing = []
    for bullet in bullets:
        for num in re.findall(r"\d+(?:\.\d+)?", bullet.replace(",", "")):
            if num not in normalized_source:
                missing.append(num)
    return missing


def verify_facts_with_ai(title, source_text, bullets):
    prompt = f"""You are a strict fact-checker. Compare the bullets against the source title and article text.
Check whether EVERY claim, name, and number in the bullets is explicitly supported by the source.
If ANY bullet invents a name, swaps a person (e.g. wrong CM/minister), or adds outside facts not in the source, mark "supported" as false.

Reply ONLY with valid JSON:
{{
  "supported": true,
  "reason": "Brief explanation"
}}

Source Title: {title}
Source Text:
{source_text[:5000]}

Bullets to verify:
{json.dumps(bullets, indent=2)}
"""
    return ask_ollama(prompt)


def deduplicate_cards(cards):
    if len(cards) <= 1:
        return cards
    print("\nDeduplicating repeat stories across websites...")
    items = [
        {"id": i, "category": c["category"], "title": c["title"]}
        for i, c in enumerate(cards)
    ]
    prompt = f"""Look at this list of news headlines. Some articles from different websites cover the EXACT SAME event.
Group them by event and return ONLY the IDs to KEEP (pick the single best/clearest headline per event).
Reply ONLY with valid JSON:
{{
  "keep_ids": [0, 1, 3]
}}

Headlines:
{json.dumps(items, indent=2)}
"""
    try:
        res = ask_ollama(prompt)
        keep_ids = set(res.get("keep_ids", list(range(len(cards)))))
        deduped = [c for i, c in enumerate(cards) if i in keep_ids]
        print(f"  -> Removed {len(cards) - len(deduped)} duplicate story/stories.")
        return deduped
    except Exception as e:
        print(f"  -> Dedup skipped ({e})")
        return cards


# --- Main pipeline ---
mode = (
    f"Gemini API ({GEMINI_MODEL})"
    if os.environ.get("GEMINI_API_KEY")
    else "Ollama (local qwen3:8b)"
)
print(f"Running with: {mode} | IST: {NOW.strftime('%b %d, %Y %I:%M %p')}")

gold_by_city = fetch_gold_by_city()

seen_list = load_json(SEEN_FILE, [])
seen_links = set(seen_list)
seen_titles_run = []
raw_cards = []
stats = {
    "kept": 0,
    "skipped_score": 0,
    "skipped_dup": 0,
    "rejected_nums": 0,
    "rejected_ai": 0,
    "errors": 0,
}
now_iso = NOW.isoformat()

for category, urls in FEEDS.items():
    print(f"\nFetching {category} from {len(urls)} source(s)...")
    threshold = MIN_SCORE.get(category, 5)

    for url in urls:
        feed = fetch_rss(url)
        if not feed:
            continue

        for entry in feed.entries[:6]:
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                pub_date = datetime.fromtimestamp(
                    calendar.timegm(entry.published_parsed), tz=ZoneInfo("UTC")
                ).astimezone(IST)
                if pub_date < CUTOFF:
                    continue

            if entry.link in seen_links:
                continue

            if is_similar_title(entry.title, seen_titles_run):
                stats["skipped_dup"] += 1
                print(f"  -> SKIP [pre-dedup]: {entry.title[:50]}")
                continue

            seen_titles_run.append(entry.title)

            downloaded = trafilatura.fetch_url(entry.link)
            text = (
                trafilatura.extract(downloaded, include_tables=True)
                if downloaded
                else ""
            )
            if not text:
                text = entry.get("summary", entry.title)

            try:
                ai = score_and_summarize(category, entry.title, text)
                score = int(ai.get("score", 0))

                seen_links.add(entry.link)
                seen_list.append(entry.link)

                if score < threshold:
                    stats["skipped_score"] += 1
                    print(f"  -> SKIP ({score}/10): {entry.title[:50]}")
                    continue

                bullets = ai.get("bullets", [])[:3]
                source_combined = f"{entry.title}\n{text}"

                bad_nums = verify_numbers(bullets, source_combined)
                if bad_nums:
                    stats["rejected_nums"] += 1
                    print(f"  -> REJECTED [nums {bad_nums}]: {entry.title[:45]}")
                    continue

                check = verify_facts_with_ai(entry.title, text, bullets)
                if not check.get("supported", True):
                    stats["rejected_ai"] += 1
                    print(
                        f"  -> REJECTED [fact-check: {check.get('reason', '')}]: "
                        f"{entry.title[:45]}"
                    )
                    continue

                stats["kept"] += 1
                raw_cards.append({
                    "category": category,
                    "title": entry.title,
                    "link": entry.link,
                    "score": score,
                    "bullets": bullets,
                    "saved_at": now_iso,
                })
                print(f"  -> KEPT & VERIFIED ({score}/10): {entry.title[:45]}")
            except Exception as e:
                stats["errors"] += 1
                print(f"  -> Error: {e}")

save_seen(seen_list)

unique_cards = deduplicate_cards(raw_cards)

by_cat = {}
for c in unique_cards:
    by_cat.setdefault(c["category"], []).append(c)

balanced_cards = []
cat_counts = {}
for cat, items in by_cat.items():
    items.sort(key=lambda c: (c.get("score", 0), c.get("saved_at", "")), reverse=True)
    kept = [
        item for i, item in enumerate(items)
        if i < MAX_PER_CATEGORY or item.get("score", 0) >= BREAKING_SCORE
    ]
    cat_counts[cat] = len(kept)
    balanced_cards.extend(kept)

balanced_cards.sort(
    key=lambda c: (c.get("score", 0), c.get("saved_at", "")), reverse=True
)

output = {
    "updated_at": NOW.strftime("%b %d, %Y at %I:%M %p IST"),
    "gold_by_city": gold_by_city,
    "available_categories": list(FEEDS.keys()),
    "cards": balanced_cards,
}

with open(NEWS_FILE, "w") as f:
    json.dump(output, f, indent=2)

print("\n--- Run Summary ---")
print(f"Gold cities saved:      {list(gold_by_city.keys())}")
print(f"New verified & kept:    {stats['kept']}")
print(f"Skipped (pre-dedup):    {stats['skipped_dup']}")
print(f"Skipped (low score):    {stats['skipped_score']}")
print(f"Rejected (bad numbers): {stats['rejected_nums']}")
print(f"Rejected (fact-check):  {stats['rejected_ai']}")
print(f"API errors:             {stats['errors']}")
print(f"Per-category kept:      {cat_counts}")
print(f"Final unique cards:     {len(balanced_cards)}")
