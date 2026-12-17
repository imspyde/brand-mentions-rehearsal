import html
import os
import re
import time
from dataclasses import dataclass
from xml.etree import ElementTree

import httpx
import resend

from dagflows.authoring import Execution, Retry, Workflow
from dagflows.failure import EXECUTION, Fail
from dagflows.runtime import Ctx, Inputs

wf = Workflow("brand-mentions")

BRANDS = ["n8n", "Zapier", "Airtable"]
REPOS = {"n8n": "n8n-io/n8n"}  # brands with public code
DAY = 24 * 60 * 60


@dataclass
class Morning:
    note: str = ""


morning = wf.trigger("morning", event=Morning)

# every source node gets the same settings
SOURCE = dict(
    depends=[morning],
    execution=Execution(timeout_secs=60),
    retry=Retry(max_attempts=3),
)


def fetch(ctx: Ctx, name: str, url: str, **params):
    try:
        page = httpx.get(url, params=params, timeout=10,
                         headers={"User-Agent": "brand-mentions"})
        page.raise_for_status()
        return page
    except httpx.HTTPError:
        if ctx.attempt < 2:
            ctx.log.info(f"{name} didn't answer, "
                         "trying again in 5 s")
            raise Fail(f"{name} didn't answer",
                       category=EXECUTION,
                       retry_after_ms=5_000)
        ctx.log.info(f"{name} still didn't answer, "
                     "leaving it out")
        return None


def mention(brand, source, text, url):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return {"brand": brand, "source": source,
            "text": " ".join(text.split())[:300], "url": url}


@wf.node(**SOURCE)
def news(morning: Morning, ctx: Ctx) -> dict:
    found = []
    for brand in BRANDS:
        page = fetch(ctx, "Google News",
                     "https://news.google.com/rss/search",
                     q=f'"{brand}" when:1d', hl="en-US",
                     gl="US", ceid="US:en")
        if page is None:
            return {"mentions": [], "note": "News didn't answer"}
        for item in ElementTree.fromstring(page.text).iter("item"):
            title = item.findtext("title") or ""
            if brand.lower() not in title.lower():
                continue  # the brand is only somewhere on the page
            found.append(mention(brand, "News", title,
                                 item.findtext("link")))
    ctx.log.info(f"News: {len(found)} mentions")
    return {"mentions": found, "note": ""}


@wf.node(**SOURCE)
def hacker_news(morning: Morning, ctx: Ctx) -> dict:
    found = []
    since = int(time.time()) - DAY
    for brand in BRANDS:
        page = fetch(ctx, "Hacker News",
                     "https://hn.algolia.com/api/v1/search_by_date",
                     query=f'"{brand}"', typoTolerance="false",
                     tags="(story,comment)",
                     numericFilters=f"created_at_i>{since}")
        if page is None:
            return {"mentions": [],
                    "note": "Hacker News didn't answer"}
        for hit in page.json()["hits"]:
            thread = hit.get("story_title") or ""
            if re.search(r"hiring|hired", thread, re.I):
                continue  # job posts name tools all the time
            text = hit.get("title") or hit.get("comment_text")
            url = ("https://news.ycombinator.com/item?id="
                   + hit["objectID"])
            found.append(mention(brand, "Hacker News", text, url))
    ctx.log.info(f"Hacker News: {len(found)} mentions")
    return {"mentions": found, "note": ""}


@wf.node(**SOURCE, env=["YOUTUBE_API_KEY"])
def youtube(morning: Morning, ctx: Ctx) -> dict:
    found = []
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                          time.gmtime(time.time() - DAY))
    for brand in BRANDS:
        page = fetch(ctx, "YouTube",
                     "https://www.googleapis.com/youtube/v3/search",
                     part="snippet", q=f'"{brand}"', type="video",
                     publishedAfter=since, order="relevance",
                     relevanceLanguage="en", maxResults=5,
                     key=os.environ["YOUTUBE_API_KEY"])
        if page is None:
            return {"mentions": [], "note": "YouTube didn't answer"}
        for video in page.json()["items"]:
            url = ("https://www.youtube.com/watch?v="
                   + video["id"]["videoId"])
            found.append(mention(brand, "YouTube",
                                 video["snippet"]["title"], url))
    ctx.log.info(f"YouTube: {len(found)} mentions")
    return {"mentions": found, "note": ""}


@wf.node(**SOURCE)
def github(morning: Morning, ctx: Ctx) -> dict:
    found = []
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                          time.gmtime(time.time() - DAY))
    for brand, repo in REPOS.items():
        page = fetch(ctx, "GitHub",
                     f"https://api.github.com/repos/{repo}/issues",
                     state="all", since=since, per_page=100)
        if page is None:
            return {"mentions": [], "note": "GitHub didn't answer"}
        for issue in page.json():
            if "pull_request" in issue or issue["created_at"] < since:
                continue
            found.append(mention(brand, "GitHub", issue["title"],
                                 issue["html_url"]))
    ctx.log.info(f"GitHub: {len(found)} new issues")
    return {"mentions": found, "note": ""}


MODEL = ("https://huggingface.co/MoritzLaurer/"
         "deberta-v3-base-zeroshot-v2.0/resolve/main/onnx/")
LABELS = {
    "complaint": "a complaint or a problem",
    "praise": "praise",
    "looking to buy": "looking to buy or choosing a tool",
    "other": "other: news or announcement",
}


def load_model(ctx: Ctx):
    import onnxruntime
    from tokenizers import Tokenizer

    path = "/tmp/model.onnx"
    with httpx.stream("GET", MODEL + "model.onnx", timeout=120,
                      follow_redirects=True) as r, \
            open(path, "wb") as f:
        for chunk in r.iter_bytes(1 << 20):
            f.write(chunk)
    tokens = Tokenizer.from_str(httpx.get(
        MODEL + "tokenizer.json", follow_redirects=True).text)
    tokens.enable_truncation(512)
    opts = onnxruntime.SessionOptions()
    opts.graph_optimization_level = (
        onnxruntime.GraphOptimizationLevel.ORT_ENABLE_BASIC)
    model = onnxruntime.InferenceSession(path, opts)
    ctx.log.info("Model loaded")
    return tokens, model


def best_label(tokens, model, text: str):
    import numpy as np

    pairs = [(text, f"This text is {d}.") for d in LABELS.values()]
    enc = tokens.encode_batch(pairs)
    n = max(len(e.ids) for e in enc)
    pad = lambda rows: np.array(
        [r + [0] * (n - len(r)) for r in rows], dtype=np.int64)
    scores = model.run(None, {
        "input_ids": pad([e.ids for e in enc]),
        "attention_mask": pad([e.attention_mask for e in enc]),
    })[0][:, 0]
    p = np.exp(scores - scores.max())
    p /= p.sum()
    k = int(p.argmax())
    return list(LABELS)[k], float(p[k])


@wf.node(depends=[news, hacker_news, youtube, github],
         execution=Execution(machine="gp-4",
                             timeout_secs=600))
def tag(inputs: Inputs, ctx: Ctx) -> dict:
    mentions, notes, seen = [], [], set()
    for source in ("news", "hacker_news", "youtube", "github"):
        result = inputs[source].value()
        if result["note"]:
            notes.append(result["note"])
        for m in result["mentions"]:
            if m["url"] not in seen:
                seen.add(m["url"])
                mentions.append(m)
    tokens, model = load_model(ctx)
    for m in mentions:
        label, sure = best_label(tokens, model, m["text"])
        m["tag"] = label if sure >= 0.5 else "other"
    ctx.log.info(f"Tagged {len(mentions)} mentions")
    return {"mentions": mentions, "notes": notes}


HEADINGS = {
    "complaint": ("Complaints", "#c0392b"),
    "looking to buy": ("Looking to buy", "#1e7e34"),
    "praise": ("Praise", "#1f6fb2"),
    "other": ("Other mentions", "#777"),
}


def item(m):
    title = html.escape(m["text"])
    return (f'<li style="margin:4px 0"><a href="{m["url"]}" '
            f'style="color:#111;text-decoration:none">{title}</a> '
            f'<span style="color:#888">· {m["source"]}</span></li>')


def report(mentions, notes):
    count = lambda t: sum(m["tag"] == t for m in mentions)
    parts = [
        '<div style="font-family:Arial,sans-serif;'
        'max-width:640px;color:#111;line-height:1.4">',
        "<h2 style=\"margin:0\">Yesterday's mentions</h2>",
        f'<p style="color:#555;margin:4px 0 16px">'
        f"{len(mentions)} in all · {count('complaint')} "
        f"complaints · {count('looking to buy')} looking "
        f"to buy · {count('praise')} praise</p>",
    ]
    for brand in BRANDS:
        mine = [m for m in mentions if m["brand"] == brand]
        parts.append(
            f'<h3 style="border-bottom:1px solid #ddd;'
            f'padding-bottom:4px">{brand} '
            f'<span style="color:#888;font-weight:normal">'
            f"({len(mine)})</span></h3>")
        for tag, (heading, color) in HEADINGS.items():
            group = [m for m in mine if m["tag"] == tag]
            if not group:
                continue
            shown = group if tag != "other" else group[:5]
            parts.append(
                f'<p style="margin:10px 0 2px;color:{color};'
                f'font-weight:bold">{heading} ({len(group)})</p>'
                '<ul style="margin:0;padding-left:18px">'
                + "".join(item(m) for m in shown) + "</ul>")
            if len(group) > len(shown):
                parts.append(f'<p style="color:#888;margin:2px 0 0 18px">'
                             f"and {len(group) - len(shown)} more</p>")
    for note in notes:
        parts.append(f'<p style="color:#c0392b">Note: {note}</p>')
    return "".join(parts) + "</div>"


@wf.node(depends=[tag], retry=Retry(max_attempts=1),
         env=["RESEND_API_KEY", "MY_EMAIL"])
def email(tag: dict, ctx: Ctx) -> dict:
    mentions = tag["mentions"]
    asks = sum(m["tag"] == "complaint" for m in mentions)
    subject = (f"Brand mentions: {asks} complaints, "
               f"{len(mentions)} in all")
    ctx.log.info(f"Sending the report on {len(mentions)} mentions")
    resend.api_key = os.environ["RESEND_API_KEY"]
    resend.Emails.send({
        "from": "Brand mentions <onboarding@resend.dev>",
        "to": os.environ["MY_EMAIL"],
        "subject": subject,
        "html": report(mentions, tag["notes"]),
    })
    ctx.log.info("Report sent")
    return {"mentions": len(mentions)}
