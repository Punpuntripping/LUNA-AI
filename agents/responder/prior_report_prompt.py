"""Prompt and package for the ``prior_report`` mode (plan artifact_analyzer.md §4.6).

Its own module so ``prompts.py`` keeps one line per mode. Leaf module: it imports
nothing from the responder package, so both ``prompts.py`` and ``prior_report.py``
can use it.
"""
from __future__ import annotations

import html
from typing import Any

PRIOR_REPORT_BLOCK = """\
# This turn: answering from what we already hold

Work done earlier in this conversation bears on the user's message. The turn package gives the question, the exact passages (numbered), what we do not hold, and any facts only the user can give. **Code keeps each passage word for word, with its source, behind its number: the user clicks [n] in your text to read passage n.** Your job is the plain sentences that carry those numbers.

You emit five fields: `chat_summary_md`, `next_steps`, `follow_up_question`, `question_basis`, `search_offer`.

## `chat_summary_md`

- One or two plain sentences that tell this user what the passages mean for their case. The passages carry the legal text; you carry the meaning.
- **Passage numbers: in this mode, and only in `chat_summary_md`, they replace the rule against citation markers.** End each sentence that rests on a passage with that passage's number in brackets, as the package numbers it, Western digits: «… وللمحكمة أن تتحرك من تلقاء نفسها.[1] [2]». Cite every passage your sentences rely on. Use no number the package does not give, and never put one in `follow_up_question`, `search_offer` or a chip.
- Do not repeat or reword the passages. State no rule, article, number or deadline that is not in them.
- Do not mention a card, and do not use a closing line.
- When the verdict is `partial`, add one sentence on what the passages do not settle, taken from `<missing>`. Say only that we do not have it. Never say or imply what a search would find, change or confirm.
- When the package has corrections, on any verdict: add one sentence for each, saying what the full text shows, as a correction of our earlier reading, for example «عند الرجوع إلى النص الكامل للحكم تبيّن أن…». End it with the number of the passage that holds the full text's words.

## `follow_up_question`

From `<ask_user>` only: the single fact that would change the answer most. null when that list is empty, and always null when the verdict is `partial`, because the offer is the question.

## `search_offer`

When the verdict is `partial`: one short question offering to search for the missing part, naming it. It promises nothing about the result, for example «تبغاني أبحث عن مدة التظلم في النظام القديم؟». When the verdict is `sufficient`: null.

## `next_steps` for this mode

Allowed kinds: `draft`, `apply`, and `answer` with a follow-up question. **Never `open` or `narrow_search`.** On `partial`, code adds the yes and no chips, so never add them yourself.
"""

CLOSING_INSTRUCTION = (
    "Now write `chat_summary_md`, `next_steps`, `follow_up_question`, `question_basis` "
    "and `search_offer` (all user-facing text in Arabic), according to the system rules "
    "above."
)


def _esc(value: object) -> str:
    return html.escape(str(value or ""), quote=False)


def _bullets(tag: str, items: list[str]) -> str:
    if not items:
        return f"<{tag}/>"
    lines = "\n".join(f"- {_esc(i)}" for i in items)
    return f"<{tag}>\n{lines}\n</{tag}>"


#: A passage from the user's own file (plan analyzer_attachments.md D4). Only a
#: package that holds one gets the rule, so every other package is unchanged.
_USER_FILE_SOURCE = "مستند المستخدم «{title}»"
_USER_FILE_RULE = (
    "## The user's own documents\n"
    "A passage marked kind=\"user_file\" is from a document the user gave us: a fact of their "
    "matter, never law. Present it as theirs, for example «في مستندك «…» …» or «بحسب مستندك …», "
    "never as a law, a ruling or a source we found, and state no rule from it."
)


def _from_file(q: Any) -> bool:
    return getattr(q, "from_file", False) is True


def _passage(n: int, q: Any) -> str:
    if _from_file(q):
        source = _USER_FILE_SOURCE.format(title=q.source_name or "")
        return f"<passage n=\"{n}\" source=\"{_esc(source)}\" kind=\"user_file\">{_esc(q.text)}</passage>"
    return f"<passage n=\"{n}\" source=\"{_esc(q.source_name)}\">{_esc(q.text)}</passage>"


def render_prior_report_package(artifact: Any) -> str:
    passages = "\n".join(_passage(n, q) for n, q in enumerate(artifact.quotes, 1))
    parts = [
        f"## The question\n{_esc(artifact.question)}",
        f"## Verdict\n{artifact.verdict}",
        "## The passages (code keeps these behind their numbers; cite them as [n], "
        f"do not repeat them)\n{passages or '(none)'}",
    ]
    if any(_from_file(q) for q in artifact.quotes):
        parts.append(_USER_FILE_RULE)
    parts += [
        f"## What we do not hold\n{_bullets('missing', artifact.missing)}",
        f"## Facts only the user can give\n{_bullets('ask_user', artifact.ask_user)}",
    ]
    corrections = getattr(artifact, "corrections", None) or []
    if corrections:
        parts.append(
            "## Corrections to our earlier reading\n" + "\n".join(
                f"<correction source=\"{_esc(c.source_name)}\">"
                f"<report_said>{_esc(c.report_text)}</report_said>"
                f"<full_text>{_esc(c.corrected_text)}</full_text></correction>"
                for c in corrections
            )
        )
    if artifact.version_rule:
        parts.append(artifact.version_rule)
    return "\n\n".join(parts)
