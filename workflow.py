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


def collect(name, fetch, what, ctx: Ctx) -> dict:
    last_try = ctx.attempt == 2
    ctx.log.info(f"{name}: try {ctx.attempt + 1} of 3")
    try:
        found = fetch(what)
    except Exception as error:
        # DEBUG (temporary): status and reason only, never the URL
        response = getattr(error, "response", None)
        if response is not None:
            try:
                why = response.json()["error"]["errors"][0]
            except Exception:
                why = {}
            ctx.log.info(f"DEBUG {name}: HTTP {response.status_code}"
                         f" {why.get('reason')} {why.get('domain')}")
        else:
            ctx.log.info(f"DEBUG {name}: {type(error).__name__}")
        if not last_try:
            ctx.log.info(f"{name} didn't answer, "
                         "trying again in 5 s")
            raise Fail(f"{name} didn't answer",
                       category=EXECUTION,
                       retry_after_ms=5_000)
        ctx.log.info(f"{name} still didn't answer, "
                     "noting it in the report")
        return {"mentions": [],
                "note": f"{name} didn't answer"}
    ctx.log.info(f"{name}: {len(found)} mentions")
    return {"mentions": found, "note": ""}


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
    found, notes, seen = [], [], set()
    for name in ["news", "youtube", "comments"]:
        got = inputs[name].value()
        notes += [got["note"]] if got["note"] else []
        for m in got["mentions"]:
            if m["url"] not in seen:
                seen.add(m["url"])
                found.append(m)
    ctx.log.info(f"Tagging {len(found)} mentions")
    tagger = load_tagger(ctx.log.info)
    for m in found:
        m["tag"] = tagger(m["title"] + "\n"
                          + m["text"][:100])
        ctx.log.info(f"{m['tag']}: {m['title'][:40]}")
    return {"mentions": found, "notes": notes}


@wf.node(
    depends=[tag],
    env=["RESEND_API_KEY", "MY_EMAIL"],
    retry=Retry(max_attempts=1),
)
def email(inputs: Inputs, ctx: Ctx) -> dict:
    tagged = inputs["tag"].value()
    found = tagged["mentions"]
    ctx.log.info(f"Sending the report on "
                 f"{len(found)} mentions")
    send_report(found, tagged["notes"])
    ctx.log.info("Report sent")
    return {"mentions": len(found)}
