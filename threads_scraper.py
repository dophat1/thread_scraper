#!/usr/bin/env python3
"""
threads_scraper.py — search Threads (threads.net) for a keyword and save the
top-N posts (ranked by engagement) to a CSV file.

WHY THIS RUNS ON YOUR OWN MACHINE, NOT IN A CHAT TOOL
------------------------------------------------------
Threads has no public search API. Getting search results requires a real,
logged-in browser session. This script drives an actual Chromium browser
via Playwright, using a persistent profile so you only log in once.

SETUP (run these once)
-----------------------
    pip install playwright --break-system-packages   # or: pip install playwright
    playwright install chromium

FIRST RUN (interactive login)
------------------------------
    python threads_scraper.py --keyword "example" --limit 20 --login

This opens a visible browser window. Log into Threads manually (this is
YOUR account/password — the script never sees or handles your credentials).
Your session is saved in the "threads_profile" folder next to this script,
so subsequent runs won't require logging in again.

NORMAL USE (after you've logged in once)
------------------------------------------
    python threads_scraper.py --keyword "ai agents" --limit 25 --output results.csv

ARGUMENTS
---------
    --keyword     Search term (required)
    --limit       Number of top-engagement posts to keep (default 20)
    --output      CSV output path (default: threads_<keyword>_<timestamp>.csv)
    --scan        How many posts to scroll/load before ranking (default 80).
                  Must be >= --limit. Higher = more thorough but slower.
    --headless    Run without a visible window (only works after you've
                  already logged in once with --login)
    --login       Force a visible window so you can log in / re-login
    --debug-dump  Save the raw HTML of the first few post containers to
                  debug_post_0.html etc. Use this if extraction breaks
                  (Threads changes its markup periodically). If engagement
                  numbers (likes/replies/reposts) come back as 0, open one
                  of these dump files, find the row of icon buttons under
                  the post text, and send me that snippet of HTML so I can
                  target it precisely — the action-row markup for counts
                  isn't something I could verify from a caption screenshot
                  alone, so this script's count-extraction is a best-effort
                  heuristic and may need a tweak once you have a real dump.

IMPORTANT CAVEATS
------------------
- Threads' HTML uses obfuscated, frequently-changing class names. This
  script extracts posts using structural attributes (data-pressable-container,
  href patterns, dir="auto") rather than class names, but Meta can still
  change things and break extraction.
- Scraping Threads may be against Meta's Terms of Service. This script is
  provided for personal, light-weight, read-only use. Don't hammer the
  site with rapid/parallel requests — that risks your account being
  flagged or rate-limited. Use reasonable --scan values and don't run it
  in a tight loop.
- This script never stores or transmits your password. You log in
  yourself, in your own browser window.
"""

import argparse
import csv
import re
import sys
import time
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROFILE_DIR = SCRIPT_DIR / "threads_profile"

SEARCH_URL_TMPL = "https://www.threads.net/search?q={query}&serp_type=default"


def parse_args():
    p = argparse.ArgumentParser(description="Scrape Threads posts for a keyword, ranked by engagement.")
    p.add_argument("--keyword", required=True, help="Search keyword/phrase")
    p.add_argument("--limit", type=int, default=20, help="Number of top posts to keep (default 20)")
    p.add_argument("--scan", type=int, default=80, help="Number of posts to load before ranking (default 80)")
    p.add_argument("--output", default=None, help="CSV output path")
    p.add_argument("--headless", action="store_true", help="Run without a visible browser window")
    p.add_argument("--login", action="store_true", help="Force a visible window to log in")
    p.add_argument("--debug-dump", action="store_true", help="Dump raw HTML of first few posts for debugging")
    p.add_argument("--keep-open", action="store_true", help="Don't close the browser window after scraping")
    return p.parse_args()


def parse_count(text):
    """Turn '1.2K', '3,400', '900' into an int. Returns 0 if unparseable."""
    if not text:
        return 0
    text = text.strip().replace(",", "")
    m = re.match(r"^([\d.]+)\s*([KkMm]?)$", text)
    if not m:
        digits = re.sub(r"[^\d]", "", text)
        return int(digits) if digits else 0
    num, suffix = m.groups()
    try:
        val = float(num)
    except ValueError:
        return 0
    if suffix.lower() == "k":
        val *= 1_000
    elif suffix.lower() == "m":
        val *= 1_000_000
    return int(val)


def extract_permalink(container):
    """Unique key for a post: its permalink, e.g. /@user/post/ID. Threads
    unmounts posts from the DOM once they scroll out of view (virtualized
    list), so we need a stable key to dedupe posts collected across
    multiple scroll passes instead of relying on DOM position/index."""
    try:
        link = container.locator("a[href*='/post/']").first
        if link.count() > 0:
            href = link.get_attribute("href") or ""
            if href:
                return href
    except Exception:
        pass
    return ""


def extract_author(container):
    """Threads profile links look like <a href="/@username">. Use that
    instead of "first link found" so we don't grab a hashtag/mention link
    from inside the post body by accident."""
    try:
        link = container.locator("a[href^='/@']").first
        href = link.get_attribute("href") or ""
        handle = href.lstrip("/").lstrip("@")
        name = link.inner_text(timeout=800).strip()
        return name or handle
    except Exception:
        return ""


def extract_body_text(container, author):
    """The post body is one specific span[dir='auto'] block, but the same
    selector also matches the author name, relative timestamp ("2h"), and
    stray "&nbsp;" text nodes. Collect all distinct candidates and treat the
    LONGEST one as the caption body — captions are almost always longer
    than a username or a timestamp."""
    try:
        spans = container.locator("span[dir='auto']")
        seen = []
        for i in range(min(spans.count(), 20)):
            try:
                t = spans.nth(i).inner_text(timeout=400).strip()
            except Exception:
                continue
            if not t or t == author or t.lower() == "nbsp" or t == " ":
                continue
            # skip obvious timestamps like "2h", "3d", "1w"
            if re.fullmatch(r"\d+[smhdw]", t):
                continue
            if t not in seen:
                seen.append(t)
        return max(seen, key=len) if seen else ""
    except Exception:
        return ""


def extract_engagement(container):
    """Best-effort: Threads' like/reply/repost counts sit near icon buttons,
    commonly exposed with an aria-label ("Like", "Reply"/"Comment", "Repost").
    We look for those labels and pull the nearest number. If Threads' actual
    markup differs, this will return zeros — run with --debug-dump and share
    a dump file so the selectors below can be corrected precisely."""
    likes = replies = reposts = 0
    label_map = {
        "likes": ["Like", "Likes"],
        "replies": ["Reply", "Comment", "Replies", "Comments"],
        "reposts": ["Repost", "Reposts"],
    }
    for key, labels in label_map.items():
        for label in labels:
            try:
                btn = container.locator(f"[aria-label='{label}']").first
                if btn.count() == 0:
                    continue
                row = btn.locator("xpath=ancestor::div[1]")
                row_text = row.inner_text(timeout=400)
                m = re.search(r"([\d.,]+[KkMm]?)", row_text)
                if m:
                    val = parse_count(m.group(1))
                    if key == "likes":
                        likes = val
                    elif key == "replies":
                        replies = val
                    elif key == "reposts":
                        reposts = val
                    break
            except Exception:
                continue

    # Fallback: scan the whole container's text for "<num> Likes" style
    # phrasing, in case aria-labels aren't present.
    if likes == replies == reposts == 0:
        try:
            full_text = container.inner_text(timeout=800)
            for pattern, key in [
                (r"([\d.,]+[KkMm]?)\s*Likes?\b", "likes"),
                (r"([\d.,]+[KkMm]?)\s*(?:Repl(?:y|ies))\b", "replies"),
                (r"([\d.,]+[KkMm]?)\s*Reposts?\b", "reposts"),
            ]:
                m = re.search(pattern, full_text)
                if m:
                    val = parse_count(m.group(1))
                    if key == "likes":
                        likes = val
                    elif key == "replies":
                        replies = val
                    elif key == "reposts":
                        reposts = val
        except Exception:
            pass

    return likes, replies, reposts


def extract_post(container, index, debug_dump):
    """Pull author, body text, and engagement counts out of one post
    container, keeping each in its own field."""
    if debug_dump and index < 5:
        try:
            html = container.inner_html()
            (SCRIPT_DIR / f"debug_post_{index}.html").write_text(html, encoding="utf-8")
        except Exception:
            pass

    author = extract_author(container)
    text = extract_body_text(container, author)
    likes, replies, reposts = extract_engagement(container)

    return {
        "author": author,
        "text": text,
        "likes": likes,
        "replies": replies,
        "reposts": reposts,
        "engagement": likes + replies + reposts,
    }


def main():
    args = parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright isn't installed. Run:\n"
              "  pip install playwright --break-system-packages\n"
              "  playwright install chromium", file=sys.stderr)
        sys.exit(1)

    if args.scan < args.limit:
        args.scan = args.limit

    headless = args.headless and not args.login and not args.keep_open
    query = args.keyword.strip()
    encoded_query = query.replace(" ", "%20")

    PROFILE_DIR.mkdir(exist_ok=True)

    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=headless,
            viewport={"width": 1280, "height": 900},
        )
        page = context.pages[0] if context.pages else context.new_page()

        if args.login:
            # Go to the homepage (not the search page) so any login
            # prompt/overlay Threads shows has a normal place to render.
            page.goto("https://www.threads.net/", wait_until="domcontentloaded")
            print()
            print("A browser window is open. If you're not already logged in,")
            print("log into Threads there now (username/password, 2FA, etc.).")
            print("This script never sees your credentials — you type them")
            print("directly into the real browser window.")
            input("Once you're logged in, come back here and press Enter to continue... ")

        page.goto(SEARCH_URL_TMPL.format(query=encoded_query), wait_until="domcontentloaded")
        time.sleep(2)

        # Scroll AND extract in the same loop. Threads virtualizes the feed —
        # posts that scroll out of view get removed from the DOM, not just
        # hidden — so waiting until the end to "collect everything" only
        # sees whatever's still mounted (usually just the last screenful).
        # Instead, grab each post's data as soon as it's on screen and dedupe
        # by permalink so repeated passes over the same post don't double it.
        collected = {}  # permalink-or-fallback-key -> post dict
        stagnant_rounds = 0
        max_rounds = 60
        dump_count = 0
        for _ in range(max_rounds):
            containers = page.locator("div[data-pressable-container='true']")
            total = containers.count()
            new_found = 0
            for i in range(total):
                c = containers.nth(i)
                try:
                    do_dump = args.debug_dump and dump_count < 5
                    post = extract_post(c, dump_count, do_dump)
                    if do_dump:
                        dump_count += 1
                except Exception:
                    continue
                if not post["text"]:
                    continue
                permalink = extract_permalink(c)
                key = permalink or f"{post['author']}::{post['text'][:60]}"
                if key not in collected:
                    collected[key] = post
                    new_found += 1

            if len(collected) >= args.scan:
                break
            if new_found == 0:
                stagnant_rounds += 1
                if stagnant_rounds >= 4:
                    break
            else:
                stagnant_rounds = 0
            page.mouse.wheel(0, 2500)
            time.sleep(1.5)

        posts = list(collected.values())
        print(f"Collected {len(posts)} unique posts while scrolling (target was {args.scan}).")

        if args.keep_open:
            input("Scraping done. Browser will stay open — press Enter here when you want to close it... ")

        context.close()

    if not posts:
        print("No posts extracted. Threads may have changed its markup, or the "
              "search returned nothing. Try --debug-dump and re-check selectors, "
              "or run without --headless to watch what's happening.")
        sys.exit(1)

    # Rank by engagement, keep top N
    posts.sort(key=lambda p: p["engagement"], reverse=True)
    top_posts = posts[: args.limit]

    output_path = args.output
    if not output_path:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_kw = re.sub(r"[^a-zA-Z0-9_-]+", "_", query)[:40]
        output_path = SCRIPT_DIR / f"threads_{safe_kw}_{ts}.csv"
    else:
        output_path = Path(output_path)

    Path("data").mkdir(parents=True, exist_ok=True)
    with open(Path("data") / Path(output_path).name, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["author", "text", "likes", "replies", "reposts", "engagement"])
        writer.writeheader()
        writer.writerows(top_posts)

    print(f"Saved top {len(top_posts)} posts (of {len(posts)} scanned) to {output_path}")


if __name__ == "__main__":
    main()