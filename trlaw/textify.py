"""Word-exported HTML from mevzuat.gov.tr -> ordered paragraphs + footnotes.

The consolidated texts are Microsoft Word "filtered HTML". Body paragraphs
are <p> elements; footnotes live in <div id=ftnN> blocks at the end and are
anchored in the body by <a href="#_ftnN">[N]</a>. Footnotes are where the
editors record amendment history ("... 6217 sayılı Kanunun 17 nci maddesiyle
... değiştirilmiştir"), so we keep the anchor on the paragraph it sits in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag

_WS = re.compile(r"\s+")


@dataclass
class Para:
    text: str
    bold_lead: str = ""  # text of a leading <b> run (article headers, titles)
    footnotes: list[int] = field(default_factory=list)
    in_table: bool = False


def _clean(s: str) -> str:
    s = s.replace("\xa0", " ").replace("​", "").replace("﻿", "")
    return _WS.sub(" ", s).strip()


def _fn_num(a: Tag) -> int | None:
    m = re.search(r"_ftn(?:ref)?(\d+)", a.get("href", "") or "")
    return int(m.group(1)) if m else None


def textify(html: str) -> tuple[list[Para], dict[int, str]]:
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "link", "meta"]):
        t.decompose()

    # Footnotes first, then remove them so they don't leak into the body.
    notes: dict[int, str] = {}
    for div in soup.find_all("div", id=re.compile(r"^ftn\d+$")):
        n = int(div["id"][3:])
        for a in div.find_all("a", href=re.compile(r"_ftnref\d+")):
            a.decompose()  # the "[N]" back-link; Word bookmarks (<a name=_Hlk…>) hold text
        for a in div.find_all("a", attrs={"name": re.compile(r"^_ftn\d+$")}):
            a.decompose()
        notes[n] = _clean(div.get_text(" "))
        div.decompose()

    paras: list[Para] = []
    blocks = ["p", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "li"]
    for p in soup.find_all(blocks):
        if p.find_parent(blocks):
            continue  # nested block: its text is read with the parent
        is_h = p.name.startswith("h")
        fns = []
        for a in p.find_all("a", href=re.compile(r"#_ftn\d+")):
            n = _fn_num(a)
            if n is not None:
                fns.append(n)
            a.replace_with(" ")
        # leading bold run: concatenate <b>/<strong> text that appears before
        # any non-bold, non-empty text
        lead = []
        for node in p.descendants:
            if isinstance(node, NavigableString):
                if not node.strip():
                    continue
                if node.find_parent(["b", "strong"]) and node.find_parent(blocks) is p:
                    lead.append(str(node))
                    continue
                break
        text = _clean(p.get_text(" "))
        if not text:
            continue
        if is_h and not lead:
            # Word headings carry their weight in CSS, not <b>
            lead = [text]
        paras.append(Para(
            text=text,
            bold_lead=_clean(" ".join(lead)),
            footnotes=fns,
            in_table=p.find_parent("table") is not None,
        ))
    return paras, notes
