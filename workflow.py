from collections import Counter
from dataclasses import dataclass

from dagflows.authoring import Execution, Retry, Workflow
from dagflows.failure import EXECUTION, Fail
from dagflows.runtime import Ctx, Inputs

import sources
from report import send_report
from tagger import load_tagger

wf = Workflow("brand-mentions")


@dataclass
class Brands:
    names: list[str]


brands = wf.trigger("brands", event=Brands)
SOURCES = ["news", "youtube", "comments"]


def collect(name, fetch, names, ctx: Ctx) -> dict:
    try:
        found = sum([fetch(brand) for brand in names], [])
        note = ""
    except Exception as error:
        if ctx.attempt < 2:  # tries 1 and 2: try again
            raise Fail(f"{name} didn't answer: {error}",
                       category=EXECUTION,
                       retry_after_ms=5_000)
        found, note = [], f"{name} didn't answer"
    ctx.log.info(f"{name}, try {ctx.attempt + 1} of 3: "
                 f"{len(found)} mentions {note}")
    return {"mentions": found, "note": note}


@wf.node(
    depends=[brands],
    execution=Execution(machine="gp-2", timeout_secs=60),
    retry=Retry(max_attempts=3),
)
def news(brands: Brands, ctx: Ctx) -> dict:
    return collect("News", sources.news,
                   brands.names, ctx)


@wf.node(
    depends=[brands],
    execution=Execution(machine="gp-2", timeout_secs=60),
    retry=Retry(max_attempts=3),
    env=["YOUTUBE_API_KEY"],
)
def youtube(brands: Brands, ctx: Ctx) -> dict:
    return collect("YouTube", sources.youtube,
                   brands.names, ctx)


@wf.node(
    depends=[brands],
    execution=Execution(machine="gp-2", timeout_secs=60),
    retry=Retry(max_attempts=3),
    env=["YOUTUBE_API_KEY"],
)
def comments(brands: Brands, ctx: Ctx) -> dict:
    return collect("Comments", sources.comments,
                   brands.names, ctx)


@wf.node(
    depends=[news, youtube, comments],
    execution=Execution(machine="gp-4", timeout_secs=600),
)
def tag(inputs: Inputs, ctx: Ctx) -> dict:
    got = [inputs[n].value() for n in SOURCES]
    found = sum([g["mentions"] for g in got], [])
    tagger = load_tagger()
    for m in found:
        m["tag"] = tagger(m["title"] + " " + m["text"][:100])
    counts = Counter(m["tag"] for m in found)
    ctx.log.info(f"Tagged {len(found)}: {dict(counts)}")
    notes = [g["note"] for g in got]
    return {"mentions": found, "notes": notes}


@wf.node(
    depends=[tag],
    env=["RESEND_API_KEY", "MY_EMAIL"],
    retry=Retry(max_attempts=1),
)
def email(inputs: Inputs, ctx: Ctx) -> dict:
    tagged = inputs["tag"].value()
    found = tagged["mentions"]
    send_report(found, tagged["notes"])
    ctx.log.info(f"Report sent: {len(found)} mentions")
    return {"mentions": len(found)}
