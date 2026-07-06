# Threads keyword scraper

<img src="https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcQ5lkul6zokrKA_ARi5ZqPjDGXYxhFC_ZiCGSJ5KR_j7-V2M-jnLEI4_hA&s=10" alt="scraping meme">

threads_scraper.py — search Threads (threads.net) for a keyword and save the top-N posts (ranked by engagement) to a CSV file.


## WHY THIS RUNS ON YOUR OWN MACHINE, NOT IN A CHAT TOOL

Threads has no public search API. Getting search results requires a real, logged-in browser session. This script drives an actual Chromium browser via Playwright, using a persistent profile so you only log in once.

## SETUP (run these once)

``` bash
    pip install playwright --break-system-packages   # or: pip install playwright
    playwright install chromium

``` 

## FIRST RUN (interactive login)
``` bash 
  python threads_scraper.py --keyword "example" --limit 20 --login

```
  
This opens a visible browser window. Log into Threads manually (this is YOUR account/password — the script never sees or handles your credentials). Your session is saved in the "threads_profile" folder next to this script, so subsequent runs won't require logging in again. Threads limits posts when you are not logging in so log in to see the desired number of result.

After logging in, come back to the terminal where you run the code to press "Enter" to continue the programm. 


## NORMAL USE (after you've logged in once)

``` bash
    python threads_scraper.py --keyword "ai agents" --limit 25 --output results.csv
```

## ARGUMENTS
    ``` bash 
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
    --keep-open   Keep the browser open while scraping. After finishing, press Enter to close the 
                  browser and saves data to a .csv file.
    ```

# IMPORTANT CAVEATS

- Scraping Threads may be against Meta's Terms of Service. This script is provided for personal, light-weight, read-only use. Don't hammer the site with rapid/parallel requests — that risks your account being flagged or rate-limited. Use reasonable --scan values and don't run it in a tight loop.

- This script never stores or transmits your password. You log in yourself, in your own browser window.