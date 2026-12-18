import os
import time
from html import unescape

import feedparser
import httpx
from bs4 import BeautifulSoup

DAY = 24 * 60 * 60
AGENT = {"User-Agent": "brand-mentions"}


def since() -> int:
    return int(time.time()) - DAY


def get(url: str, **params) -> httpx.Response:
    page = httpx.get(url, params=params, headers=AGENT,
                     timeout=20, follow_redirects=True)
    page.raise_for_status()
    return page


def mention(brand, source, title, text, url) -> dict:
    # YouTube sends titles with &#39; for ' and so on
    return {"brand": brand, "source": source,
            "title": unescape(title).strip(), "url": url,
            "text": unescape(text).strip()[:300]}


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


def hacker_news(names: list[str]) -> list[dict]:
    found = []
    for brand in names:
        page = get("https://hn.algolia.com/api/v1/"
                   "search_by_date",
                   query=f'"{brand}"',
                   typoTolerance="false",
                   tags="(story,comment)",
                   numericFilters=f"created_at_i>{since()}")
        for hit in page.json()["hits"]:
            html = hit.get("comment_text") or ""
            text = BeautifulSoup(html, "html.parser").text
            if "Location:" in text:
                continue  # a job ad, not a mention
            title = hit.get("title") or hit["story_title"]
            url = ("https://news.ycombinator.com/item?id="
                   + hit["objectID"])
            found.append(mention(brand, "Hacker News",
                                 title, text, url))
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


def github(repos: list[str]) -> list[dict]:
    found = []
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                          time.gmtime(since()))
    for repo in repos:
        page = get(f"https://api.github.com/repos/{repo}"
                   "/issues", since=after, state="all",
                   per_page=100)
        for issue in page.json():
            new = issue["created_at"] >= after
            if new and "pull_request" not in issue:
                found.append(mention(repo.split("/")[0],
                                     "GitHub",
                                     issue["title"],
                                     issue["body"] or "",
                                     issue["html_url"]))
    return found
