import os
import time

import css_inline
import resend
from jinja2 import Environment, FileSystemLoader

SECTIONS = [
    ("complaint", "Complaints", "Answer these first"),
    ("looking to buy", "Looking to buy",
     "People choosing a tool right now"),
    ("praise", "Praise", "Share or say thanks"),
]
HERE = os.path.dirname(__file__)
pages = Environment(loader=FileSystemLoader(HERE),
                    autoescape=True)


def build_html(found: list[dict], notes: list[str]):
    html = pages.get_template("report.html").render(
        found=found, notes=notes, sections=SECTIONS,
        day=time.strftime("%A, %d %B"))
    return css_inline.inline(html)  # styles email-safe


def send_report(found: list[dict], notes: list[str]):
    need = sum(m["tag"] in ("complaint", "looking to buy")
               for m in found)
    resend.api_key = os.environ["RESEND_API_KEY"]
    resend.Emails.send({
        "from": "Brand mentions <onboarding@resend.dev>",
        "to": os.environ["MY_EMAIL"],
        "subject": f"Brand mentions: {need} need you, "
                   f"{len(found)} in total",
        "html": build_html(found, notes),
    })
