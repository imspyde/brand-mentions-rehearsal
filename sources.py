import os
import time
from html import unescape

import feedparser
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

NEWS = "https://news.google.com/rss/search?hl=en-US&q="
VIDEO = "https://youtu.be/"


def mention(brand, source, title, text, url):
    return {"brand": brand, "source": source, "url": url,
            "title": unescape(title),
            "text": unescape(text)}


def news(brand):
    feed = feedparser.parse(NEWS + f"intitle:{brand}+when:1d")
    return [mention(brand, "News", i.title, "", i.link)
            for i in feed.entries]


def api():
    return build("youtube", "v3",
                 developerKey=os.environ["YOUTUBE_API_KEY"])


def videos(brand):
    day_ago = time.gmtime(time.time() - 24 * 60 * 60)
    return api().search().list(
        q=brand, part="snippet", type="video", maxResults=5,
        relevanceLanguage="en",
        publishedAfter=time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                     day_ago),
    ).execute()["items"]


def youtube(brand):
    return [mention(brand, "YouTube", v["snippet"]["title"],
                    v["snippet"]["description"],
                    VIDEO + v["id"]["videoId"])
            for v in videos(brand)]


def video_comments(brand, video):
    try:
        found = api().commentThreads().list(
            videoId=video, searchTerms=brand, part="snippet",
            maxResults=10, textFormat="plainText",
        ).execute()["items"]
    except HttpError:
        found = []  # comments are turned off on this video
    texts = [c["snippet"]["topLevelComment"]["snippet"]
             ["textDisplay"] for c in found]
    return [mention(brand, "Comment", t[:90], t, VIDEO + video)
            for t in texts]


def comments(brand):
    ids = [v["id"]["videoId"] for v in videos(brand)]
    return sum([video_comments(brand, i) for i in ids], [])
