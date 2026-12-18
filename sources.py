import html
import os
import time

import feedparser
import httpx

DAY = 24 * 60 * 60
AGENT = {"User-Agent": "brand-mentions"}


def since() -> int:
    return int(time.time()) - DAY


def get(url: str, **params) -> httpx.Response:
    page = httpx.get(url, params=params, headers=AGENT,
                     timeout=20, follow_redirects=True)
    if page.status_code == 429:  # too many requests
        time.sleep(20)
        page = httpx.get(url, params=params, headers=AGENT,
                         timeout=20, follow_redirects=True)
    page.raise_for_status()
    return page


def mention(brand, source, title, text, url) -> dict:
    return {"brand": brand, "source": source,
            "title": html.unescape(title).strip(),
            "url": url,
            "text": html.unescape(text).strip()[:300]}


COMMON = {"the", "and", "is", "to", "a", "of", "it",
          "for", "you", "your", "this", "that", "in", "on",
          "my", "i", "with", "are", "from", "what", "how",
          "not", "have", "was", "after", "new", "at"}


def english(m: dict) -> bool:
    """Latin letters and some common English words."""
    text = (m["title"] + " " + m["text"]).lower()
    letters = [c for c in text if c.isalpha()]
    latin = sum(c.isascii() for c in letters)
    words = {w.strip("!?.,:;()|#'\"") for w in text.split()}
    return (latin >= 0.8 * len(letters)
            and bool(words & COMMON))


def news(names: list[str]) -> list[dict]:
    found = []
    for brand in names:
        page = get("https://news.google.com/rss/search",
                   q=f'"{brand}" when:1d', hl="en-US",
                   gl="US", ceid="US:en")
        for item in feedparser.parse(page.text).entries:
            if brand.lower() not in item.title.lower():
                continue  # the story isn't about the brand
            found.append(mention(brand, "News",
                                 item.title, "", item.link))
    return found


def youtube(names: list[str]) -> list[dict]:
    found = []
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                          time.gmtime(since()))
    for brand in names:
        page = get("https://www.googleapis.com/youtube/v3/"
                   "search",
                   key=os.environ["YOUTUBE_API_KEY"],
                   q=f'"{brand}"', part="snippet",
                   type="video", maxResults=5,
                   publishedAfter=after,
                   relevanceLanguage="en")
        for item in page.json()["items"]:
            video = item["snippet"]
            url = ("https://www.youtube.com/watch?v="
                   + item["id"]["videoId"])
            found.append(mention(brand, "YouTube",
                                 video["title"],
                                 video["description"], url))
    return found


def comments(names: list[str]) -> list[dict]:
    found = []
    key = os.environ["YOUTUBE_API_KEY"]
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                          time.gmtime(since()))
    for brand in names:
        videos = get("https://www.googleapis.com/youtube/"
                     "v3/search", key=key, q=f'"{brand}"',
                     part="id", type="video", maxResults=5,
                     publishedAfter=after,
                     relevanceLanguage="en").json()
        for item in videos["items"]:
            video = item["id"]["videoId"]
            try:
                page = get("https://www.googleapis.com/"
                           "youtube/v3/commentThreads",
                           key=key, videoId=video,
                           part="snippet", order="time",
                           maxResults=10,
                           textFormat="plainText").json()
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 403:
                    raise
                continue  # comments are turned off
            for thread in page["items"]:
                top = thread["snippet"]["topLevelComment"]
                text = top["snippet"]["textDisplay"]
                if brand.lower() not in text.lower():
                    continue  # keep comments about the brand
                url = ("https://www.youtube.com/watch?v="
                       f"{video}&lc={top['id']}")
                found.append(mention(brand, "YouTube comment",
                                     text[:90], text, url))
    return found
