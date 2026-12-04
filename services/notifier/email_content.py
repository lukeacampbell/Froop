"""DEL-T05 criteria 1 and 6, and DEL-T06 criterion 3: instant and digest emails, as raw MIME.

The body holds only the posting's title, company, and location, its apply link,
the listing's attribution (JDM-Q11), and a note that the resume is attached.
Nothing from the bank or the posting description goes in (DEL-T05 criterion 6).
"""
import html
import re
from email.message import EmailMessage
from email.policy import SMTP

ATTACHMENT_NAME = "resume.pdf"


def _one_line(value, limit=200):
    """Collapse whitespace so no field can add a header or a line of its own."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _apply_url(snapshot):
    url = str(snapshot.get("applyUrl") or "").strip()
    return url if url.startswith("https://") and not re.search(r"\s", url) else ""


def posting_fields(snapshot):
    """The only posting fields an email may show."""
    return {"title": _one_line(snapshot.get("title")) or "A new match",
            "company": _one_line(snapshot.get("company")),
            "location": _one_line(snapshot.get("location")),
            "applyUrl": _apply_url(snapshot),
            "attribution": _one_line(snapshot.get("attribution"), 60)}


def _plain(fields):
    lines = ["Froop found a new match for you.", "", fields["title"]]
    lines += [value for value in (fields["company"], fields["location"]) if value]
    if fields["applyUrl"]:
        lines += ["", f"Apply: {fields['applyUrl']}"]
    if fields["attribution"]:
        lines.append(f"Listing via {fields['attribution']}")
    lines += ["", "Your tailored resume is attached."]
    return "\n".join(lines) + "\n"


def _html(fields):
    e = {key: html.escape(value, quote=True) for key, value in fields.items()}
    parts = ["<p>Froop found a new match for you.</p>", f"<p><strong>{e['title']}</strong>"]
    parts += [f"<br>{e[key]}" for key in ("company", "location") if e[key]]
    parts.append("</p>")
    if e["applyUrl"]:
        parts.append(f'<p><a href="{e["applyUrl"]}">Apply</a></p>')
    if e["attribution"]:
        parts.append(f"<p>Listing via {e['attribution']}</p>")
    parts.append("<p>Your tailored resume is attached.</p>")
    return "<!doctype html><html><body>" + "".join(parts) + "</body></html>\n"


def subject(fields):
    at = f" at {fields['company']}" if fields["company"] else ""
    return _one_line(f"New match: {fields['title']}{at}", 180)


def digest_email(entries, *, sender, recipient, link_days):
    """DEL-T06 criterion 3: one email listing matches, each with a signed resume link.

    `entries` is a list of (postingSnapshot, signed resume URL)."""
    items = [(posting_fields(snapshot), url) for snapshot, url in entries]
    count = len(items)
    noun = "match" if count == 1 else "matches"
    text = [f"Froop found {count} new {noun} for you.", ""]
    page = [f"<p>Froop found {count} new {noun} for you.</p><ul>"]
    for fields, url in items:
        text.append(fields["title"])
        text += [f"  {fields[key]}" for key in ("company", "location") if fields[key]]
        if fields["applyUrl"]:
            text.append(f"  Apply: {fields['applyUrl']}")
        if fields["attribution"]:
            text.append(f"  Listing via {fields['attribution']}")
        text += [f"  Your tailored resume: {url}", ""]
        e = {key: html.escape(value, quote=True) for key, value in fields.items()}
        entry = [f"<li><p><strong>{e['title']}</strong>"]
        entry += [f"<br>{e[key]}" for key in ("company", "location") if e[key]]
        if e["applyUrl"]:
            entry.append(f'<br><a href="{e["applyUrl"]}">Apply</a>')
        if e["attribution"]:
            entry.append(f"<br>Listing via {e['attribution']}")
        entry.append(f'<br><a href="{html.escape(url, quote=True)}">Your tailored resume</a></p></li>')
        page.append("".join(entry))
    note = f"Resume links work for {link_days} days. After that, open the match in your Froop dashboard."
    text.append(note)
    page.append(f"</ul><p>{note}</p>")
    message = EmailMessage(policy=SMTP)
    message["Subject"] = f"Froop: {count} new {noun}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content("\n".join(text) + "\n")
    message.add_alternative("<!doctype html><html><body>" + "".join(page) + "</body></html>\n", subtype="html")
    return message.as_bytes()


def instant_email(snapshot, pdf, *, sender, recipient):
    """One multipart/mixed message: text and HTML alternatives, plus the PDF."""
    fields = posting_fields(snapshot)
    message = EmailMessage(policy=SMTP)
    message["Subject"] = subject(fields)
    message["From"] = sender
    message["To"] = recipient
    message.set_content(_plain(fields))
    message.add_alternative(_html(fields), subtype="html")
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=ATTACHMENT_NAME)
    return message.as_bytes()
