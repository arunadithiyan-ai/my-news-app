import json
import os
import re
import time
import feedparser
import trafilatura
import requests
from datetime import datetime, timedelta

GOLD_URL = "https://www.goodreturns.in/gold-rates/karur.html"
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
MAX_CARDS = 25
CUTOFF = datetime.now() - timedelta(hours=72)

FEEDS = {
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
}

MIN_SCORE = {
    "Karur News": 4,
    "Tamil Nadu Business": 5,
    "Tamil Nadu Politics": 5,
    "India Business": 6,
    "World Business": 6,
    "Indian Politics": 5,
    "Premier League": 5,
}

def load_seen():
    if os.path.exists(SEEN_FILE):
        try:
            with open(SEEN_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return []
    return []

def save_seen(seen_list):
    with open(SEEN_FILE, "w") as f:
        json.dump(seen_list[-MAX_SEEN:], f, indent=2)

def load_previous_cards():
    """Load non-gold cards from the previous news.json so categories stay populated."""
    if not os.path.exists(NEWS_FILE):
        return []
    try:
        with open(NEWS_FILE, "r") as f:
            data = json.load(f)
        prev = []
        for c in data.get("cards", []):
            if c.get("category") == "Gold Price Karur":
                continue
            saved_at = c.get("saved_at")
            if saved_at:
                try:
                    dt = datetime.fromisoformat(saved_at)
                    if dt < CUTOFF:
                        continue
                except Exception:
                    pass
            prev.append(c)
        return prev
    except Exception:
        return []

def ask_ollama(prompt):
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={api_key}"
        res = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=60,
        )
        res.raise_for_status()
        text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)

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

def fetch_gold_card():
    print("\nFetching Gold Price Karur (direct from Goodreturns)...")
    r = requests.get(GOLD_URL, headers=BROWSER_HEADERS, timeout=15)
    if r.status_code != 200:
        print(f"  -> Failed with HTTP {r.status_code}")
        return None

    text = trafilatura.extract(r.text, include_tables=True) or ""
    if not text:
        print("  -> Could not extract text from Goodreturns.")
        return None

    prompt = f"""Extract today's 1-gram gold prices in Karur AND whether each increased, decreased, or stayed unchanged compared to the previous day using the (+/-) numbers in the "Today Gold Price Per Gram in Karur" table.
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
    print("  -> KEPT")
    return {
        "category": "Gold Price Karur",
        "title": "Gold Rate Today in Karur (1g)",
        "link": GOLD_URL,
        "score": 10,
        "bullets": ai.get("bullets", [])[:3],
    }

def score_and_summarize(category, title, text):
    prompt = f"""You are a strict Chief Editor for a personalized, zero-gossip news app.
Score this article's importance from 1 to 10:
- 9-10: Major breaking event, market crash, major policy/law, election result, RBI/Fed decision.
- 7-8: Significant business/economic/local Karur impact, major investment, big Premier League result/transfer.
- 4-6: Routine update, opinion piece, minor news.
- 1-3: Fluff, clickbait, gossip, horoscope, ads.

Category: {category}
Write 3 short, factual bullet points ONLY if score >= 4.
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

# --- Anti-Hallucination Layer 1: Deterministic Number Check ---
def verify_numbers(bullets, source_text):
    """Return any numbers in the bullets that do NOT appear in source_text."""
    normalized_source = source_text.replace(",", "")
    missing = []
    for bullet in bullets:
        for num in re.findall(r"\d+(?:\.\d+)?", bullet.replace(",", "")):
            if num not in normalized_source:
                missing.append(num)
    return missing

# --- Anti-Hallucination Layer 2: LLM-as-a-Judge ---
def verify_facts_with_ai(title, source_text, bullets):
    """Check if every claim, name, and number in the bullets is supported by the source."""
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
    items = [{"id": i, "category": c["category"], "title": c["title"]} for i, c in enumerate(cards)]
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
mode = f"Gemini API ({GEMINI_MODEL})" if os.environ.get("GEMINI_API_KEY") else "Ollama (local qwen3:8b)"
print(f"Running with: {mode}")

gold_card = None
try:
    gold_card = fetch_gold_card()
except Exception as e:
    print(f"  -> Error: {e}")

seen_list = load_seen()
seen_links = set(seen_list)
previous_cards = load_previous_cards()
raw_cards = []
stats = {"kept": 0, "skipped_score": 0, "rejected_nums": 0, "rejected_ai": 0}
now_iso = datetime.now().isoformat()

for category, urls in FEEDS.items():
    print(f"\nFetching {category} from {len(urls)} source(s)...")
    threshold = MIN_SCORE.get(category, 5)

    for url in urls:
        feed = feedparser.parse(url)
        for entry in feed.entries[:10]:
            # 1. 72-hour freshness filter
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                pub_date = datetime.fromtimestamp(time.mktime(entry.published_parsed))
                if pub_date < CUTOFF:
                    continue

            # 2. Skip already-seen links
            if entry.link in seen_links:
                continue

            seen_links.add(entry.link)
            seen_list.append(entry.link)

            downloaded = trafilatura.fetch_url(entry.link)
            text = trafilatura.extract(downloaded, include_tables=True) if downloaded else ""
            if not text:
                text = entry.get("summary", entry.title)

            try:
                ai = score_and_summarize(category, entry.title, text)
                score = int(ai.get("score", 0))
                if score < threshold:
                    stats["skipped_score"] += 1
                    print(f"  -> SKIP ({score}/10): {entry.title[:50]}")
                    continue

                bullets = ai.get("bullets", [])[:3]
                source_combined = f"{entry.title}\n{text}"

                # Layer 1: Deterministic number check
                bad_nums = verify_numbers(bullets, source_combined)
                if bad_nums:
                    stats["rejected_nums"] += 1
                    print(f"  -> REJECTED [nums {bad_nums}]: {entry.title[:45]}")
                    continue

                # Layer 2: LLM-as-a-Judge fact check
                check = verify_facts_with_ai(entry.title, text, bullets)
                if not check.get("supported", True):
                    stats["rejected_ai"] += 1
                    print(f"  -> REJECTED [fact-check: {check.get('reason', '')}]: {entry.title[:45]}")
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
                print(f"  -> Error: {e}")

save_seen(seen_list)

# Merge new cards with recent previous cards (avoid duplicate links)
merged_by_link = {}
for c in raw_cards + previous_cards:
    link = c.get("link")
    if link and link not in merged_by_link:
        merged_by_link[link] = c

merged_cards = list(merged_by_link.values())
unique_cards = deduplicate_cards(merged_cards)
unique_cards.sort(key=lambda c: (c.get("score", 0), c.get("saved_at", "")), reverse=True)
unique_cards = unique_cards[:MAX_CARDS]

final_cards = ([gold_card] if gold_card else []) + unique_cards

output = {
    "updated_at": datetime.now().strftime("%b %d, %Y at %I:%M %p"),
    "cards": final_cards,
}

with open(NEWS_FILE, "w") as f:
    json.dump(output, f, indent=2)

print("\n--- Run Summary ---")
print(f"New verified & kept:    {stats['kept']}")
print(f"Carried from previous:  {len(previous_cards)}")
print(f"Skipped (low score):    {stats['skipped_score']}")
print(f"Rejected (bad numbers): {stats['rejected_nums']}")
print(f"Rejected (fact-check):  {stats['rejected_ai']}")
print(f"Final unique cards:     {len(final_cards)}")
