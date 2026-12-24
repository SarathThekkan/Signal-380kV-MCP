"""The only place where answer text is written: chat text, email HTML and web HTML."""

from datetime import datetime
from html import escape

from signal380.checker import Answer, Statement
from signal380.rules import BRUSSELS
from signal380.sources import load_register

NOT_FOUND = "Not found in these sources."
OFFER = "Do you want to search outside the given dataset? (That search is not available yet.)"
DECLINED = "Declined: this tool gives no personal data about private individuals."
LABELS = {
    "fact": "",
    "interpretation": "interpretation",
    "possible_link": "possible link",
    "prediction": "prediction",
}


def _local(utc_iso: str) -> str:
    t = datetime.fromisoformat(utc_iso).astimezone(BRUSSELS)
    return f"{t:%Y-%m-%d %H:%M} {t.tzname()}"


def _line(s: Statement, answer: Answer) -> str:
    e = answer.evidence[s.ref]
    flags = [LABELS[s.label], "provisional" if s.provisional else "",
             "simulated" if e.is_simulated else ""]  # fmt: skip
    label = f" ({', '.join(f for f in flags if f)})" if any(flags) else ""
    source = load_register().get(e.source_id)
    link = e.url or (source.base_url if source else "")
    when = e.ts[:10] if e.url else _local(e.ts)  # a document has a day, not a time
    cited = f"[{e.source_id}, {when}, fetched {_local(e.fetched_at)}{', ' if link else ''}{link}]"
    quote = f' Quote: "{e.quote}"' if e.quote else ""
    value = "" if e.value is None else f" Value: {e.value:.2f} {e.unit or ''}."
    return f"- {s.text}{value}{label}{quote} {cited}"


def _searched(answer: Answer) -> list[str]:
    if not answer.not_found or answer.notices:
        return []
    updated = answer.last_updated
    seen = [
        f"{s} (last updated {_local(updated[s])})" if s in updated else f"{s} (never updated)"
        for s in answer.not_found
    ]
    return ["Searched: " + "; ".join(seen), OFFER]


def _text(answer: Answer) -> list[str]:
    if answer.declined:
        return [DECLINED]
    # the model's short_answer is never shown: only its numbers could be checked
    empty = not answer.statements and not answer.notices
    lines = [NOT_FOUND] if empty else list(answer.notices)
    lines += [_line(s, answer) for s in answer.statements]
    lines += _searched(answer)
    if answer.settings_used:
        used = ", ".join(f"{k} = {v}" for k, v in answer.settings_used.items())
        lines.append(f"Settings used: {used}")
    return lines


STYLE = (
    "body{font-family:sans-serif;max-width:44em;margin:1em auto;padding:0 1em}img{max-width:100%}"
)
FORM = (
    '<form method="post" action="/ask"><input type="hidden" name="token" value="{}">'
    '<input name="question" maxlength="500" required aria-label="Question" size="40"> '
    "<button>Ask</button></form>"
)


def _html(lines: list[str], image: tuple[str, str] | None, link: str, token: str) -> str:
    """One page for email and web. Every value from outside is escaped here."""
    parts = [f"<h1>380kV Signal</h1>{FORM.format(escape(token)) if token else ''}"]
    parts += [f"<p>{escape(line)}</p>" for line in lines]
    if image:
        src, alt = escape(image[0]), escape(image[1])
        parts.append(f'<p><img src="{src}" alt="{alt}" width="680"></p><p>{alt}</p>')
    if link:
        parts.append(f'<p><a href="{escape(link)}">Open the web page</a></p>')
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>380kV Signal</title><style>{STYLE}</style></head>"
        f"<body>{''.join(parts)}</body></html>"
    )


def render(
    answer: Answer | None,
    channel: str = "chat",
    *,
    image: tuple[str, str] | None = None,  # (source, alt text with the key numbers)
    link: str = "",
    token: str = "",  # web only: puts the ask box on the page
) -> str:
    """`answer` None is the web page before a question."""
    if channel not in ("chat", "email", "web"):
        raise ValueError(f"unknown channel: {channel}")
    lines = _text(answer) if answer else []
    if channel == "chat":
        return "\n".join(lines)
    return _html(lines, image, link, token)
