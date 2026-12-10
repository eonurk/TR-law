"""Consolidated act text -> article / fıkra / bent tree with status + provenance.

Structure follows the drafting rules of the Cumhurbaşkanlığı Mevzuat
Hazırlama Usul ve Esasları Hakkında Yönetmelik: madde -> fıkra "(1)" ->
bent "a)" -> alt bent "1)" / "aa)". Older acts number fıkras implicitly
(one paragraph each); we keep those but mark `fikra_explicit = False` so
fıkra-level checks only run where the numbering is printed.

Every article gets an integer code so provisions compare as integers:
    code = kind * 1_000_000 + number * 100 + suffix
(kind: 0 madde, 1 ek, 2 geçici, 3 mükerrer, 4 ek geçici; suffix: /A = 1 ...).
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .textify import Para, textify

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PARSED = ROOT / "data" / "parsed"
INDEX = ROOT / "data" / "index"

KINDS = {"madde": 0, "ek": 1, "gecici": 2, "mukerrer": 3, "ekgecici": 4}
KIND_TR = {0: "", 1: "ek ", 2: "geçici ", 3: "mükerrer ", 4: "ek geçici "}
TR_UPPER = "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"


def suffix_code(s: str | None) -> int:
    if not s:
        return 0
    s = s.strip().upper().replace("i", "İ")
    return TR_UPPER.index(s) + 1 if s in TR_UPPER else 99


def art_code(kind: int, num: int, suf: int = 0) -> int:
    return kind * 1_000_000 + num * 100 + suf


def code_label(code: int) -> str:
    kind, rest = divmod(code, 1_000_000)
    num, suf = divmod(rest, 100)
    s = f"{KIND_TR[kind]}madde {num}"
    if suf:
        s += "/" + (TR_UPPER[suf - 1] if suf <= len(TR_UPPER) else "?")
    return s


DASH = r"[-–—‒−]"
_NUM = r"\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ](?![a-zçğıöşü]))?"
HEADER = re.compile(
    r"^(?P<kind>EK\s+GEÇİCİ|Ek\s+Geçici|EK|Ek|GEÇİCİ|Geçici|MÜKERRER|Mükerrer)?\s*"
    r"(?:MADDE|Madde)\s*"
    r"(?P<first>" + _NUM + r")?"
    r"(?P<rest>(?:\s*(?:" + DASH + r"|ila|İLA|,|ve)\s*" + _NUM + r")*)"
    r"(?:\s*(?:" + DASH + r"+|:|\.(?!\d))\s*|\s+(?=\((?:Mülga|İptal|Ek|Değişik)))"
)
# "MADDE 428 İşyerinin …": no dash at all; only a single number is allowed
HEADER_NODASH = re.compile(
    r"^(?P<kind>EK\s+GEÇİCİ|Ek\s+Geçici|EK|Ek|GEÇİCİ|Geçici|MÜKERRER|Mükerrer)?\s*"
    r"MADDE\s*(?P<first>" + _NUM + r")(?P<rest>)\s+(?=[A-ZÇĞİÖŞÜ][a-zçğıöşü])"
)
# "MADDE 7" on its own line (text follows in the next paragraph)
HEADER_BARE = re.compile(
    r"^(?P<kind>EK\s+GEÇİCİ|Ek\s+Geçici|EK|Ek|GEÇİCİ|Geçici|MÜKERRER|Mükerrer)?\s*(?:MADDE|Madde)\s*(?P<first>" + _NUM + r")\s*$"
)

# the editors also write "Yeniden Düzenleme", "Yeniden düzenlenen bent", "Yeniden Düzenlenme"
ANN_KEYS = r"(?:Değişik|Ek|Mülga|İptal|Yeniden\s+[Dd]üzenle\w*|Mükerrer|Yürürlükten\s+[Kk]aldır\w*)"
ANN_PREFIX = r"(?:Başlığı(?:yla|\s+ile)?\s+[Bb]irlikte\s+)?"  # "(Başlığı ile Birlikte Değişik:RG-…)"
ANNOTATION = re.compile(r"\(\s*(?P<label>" + ANN_PREFIX + ANN_KEYS + r"[^():]{0,80}?)\s*:\s*(?P<body>[^()]{0,400}?)\)")
# "29/6/2005 – 5377/2 md."  or "2/7/2018-KHK-703/41 md."
ANN_SRC = re.compile(
    r"(?P<date>\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4})\s*(?:" + DASH + r"|/)?\s*(?P<khk>KHK\s*(?:" + DASH + r"|/)?\s*)?"
    r"(?P<no>\d+)\s*/\s*(?P<art>[\w ]+?)\s*md"
)
ANN_RG = re.compile(r"RG\s*[-–—]?\s*(?P<date>\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4})\s*[-–—/]\s*(?P<rg>\d{4,6})")
ANN_AYM = re.compile(r"Anayasa\s+Mahkemesi\S*\s+(?P<date>\d{1,2}/\d{1,2}/\d{4})")

APPX_ENTRY = re.compile(
    r"^\d+\s*[-–—)]\s*(?P<date>\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4})\s+tarihli\s+ve\s+(?P<no>\d+)\s+sayılı"
)
LOOSE_HDR = re.compile(r"^\W{0,3}(ek\s+geçici|ek|geçici|mükerrer)?\s*madde\s*(\d+)(?:\s*/\s*([a-zçğıöşü])(?![a-zçğıöşü]))?(?!\s*(?:inci|ıncı|uncu|üncü|nci|ncı|ncu|ncü))")
FIKRA = re.compile(r"^\(\s*(\d+)\s*\)\s*")
# Older agency regulations follow each annotation with the row number of the
# amending regulation in the editors' table: "Madde 76-(Değişik:RG-17/4/2015-29329) (11)".
# An act that ends a paragraph that way uses the markers throughout.
ANN_MARKER_END = re.compile(r"\(\s*" + ANN_PREFIX + ANN_KEYS + r"[^()]{0,160}\)\s*\(\d{1,2}\)\s*$")
ANN_MARKER = re.compile(r"(\(\s*" + ANN_PREFIX + ANN_KEYS + r"[^()]{0,160}\))\s*\(\d{1,2}\)")
# "Ek-1", "EK–2 (Değişik:RG-…)", "EK-3 BAŞVURU FORMU": an annex after the last article
ANNEX_HEAD = re.compile(r"^\s*(?:EK|Ek)\s*[-–—:]?\s*(?:\d{1,2}|[IVX]{1,4})?\s*[:.]?\s*(?P<rest>.*)$")
_ORD1 = {"birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4, "beşinci": 5, "altıncı": 6,
         "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9}
_ORD10 = {"on": 10, "yirmi": 20, "otuz": 30}
# "(Mülga üçüncü fıkra: …)", "(Değişik onikinci fıkra: …)": the editors name the fıkra
FIKRA_ANN = re.compile(
    r"^\(\s*(?:Mülga|Değişik|Ek|İptal|Yeniden\s+düzenle\w*)\s+(?P<o>(?:on|yirmi|otuz)?\s*(?:birinci|ikinci|üçüncü|dördüncü|beşinci|altıncı|yedinci|sekizinci|dokuzuncu)|onuncu|yirminci|otuzuncu)\s+fıkra",
    re.I)


def fikra_ordinal(o: str) -> int | None:
    o = re.sub(r"\s+", "", o.lower())
    if o in ("onuncu", "yirminci", "otuzuncu"):
        return {"onuncu": 10, "yirminci": 20, "otuzuncu": 30}[o]
    for t, v in _ORD10.items():
        if o.startswith(t) and o[len(t):] in _ORD1:
            return v + _ORD1[o[len(t):]]
    return _ORD1.get(o)
# "a) …", "(a) …", "a. …", and the unspaced "a)Yönetim", "c.General" of older texts
BENT = re.compile(r"^(?:\(\s?([a-zçğıöşü])\s?\)|([a-zçğıöşü])\s?\)|([a-zçğıöşü])\.(?=\s*[A-ZÇĞİÖŞÜ(]))(?:\s+|$|(?=[A-ZÇĞİÖŞÜ(]))")
DOT_FIKRA = re.compile(r"^(\d{1,2})\s*\.(?:\s+(?=\S)|\s*$)")  # "5." alone: a repealed fıkra
DOT_FIKRA_LOOSE = re.compile(r"^(\d{1,2})\s*\.?\s+(?=[A-ZÇĞİÖŞÜ(])")  # "2 Yalnız …" (dot dropped)
TR_ALPHA = "abcçdefgğhıijklmnoöprsştuüvyz"
BENT_UP = re.compile(r"^(?:\(([ÇĞİÖŞÜ])\)|([ÇĞİÖŞÜ])\))(?:\s+|$)")
ALT_BENT = re.compile(r"^(?:(\d+)\s*[.)]\s+|\(\s*(\d+)\s*\)(?:\s+(?=\S)|\s*$)|([a-zçğıöşü])\1\)\s+)")

# footnote: "2/7/2018 tarihli ve 700 sayılı KHK'nin 156 ncı maddesiyle, ... değiştirilmiştir."
FN_SRC = re.compile(
    r"(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+tarihli\s+ve\s+(?P<no>\d+)\s+sayılı\s+"
    r"(?P<what>Kanun\w*|KHK\S*|Kanun\s+Hükmünde\s+Kararname\w*|Cumhurbaşkanlığı\s+Kararname\w*)"
)
FN_VERB = re.compile(
    r"(değiştirilmiş|eklenmiş|yürürlükten\s+kaldırılmış|çıkarılmış|iptal\s+edilmiş|mülga|teselsül)", re.I
)


@dataclass
class Annotation:
    kind: str  # degisik | ek | mulga | iptal | other
    label: str
    date: str | None = None
    law_no: str | None = None
    law_type: str | None = None  # K | KHK | AYM | RG
    art: str | None = None
    raw: str = ""
    rg_no: str | None = None  # "Değişik:RG-6/9/2019-30880": Resmî Gazete issue of the amending regulation


@dataclass
class Unit:
    """One printed paragraph inside an article."""
    text: str  # annotations stripped
    fikra: int | None
    bent: str | None
    alt: str | None
    status: str  # in_force | mulga | iptal
    annotations: list[Annotation] = field(default_factory=list)
    footnotes: list[int] = field(default_factory=list)
    in_table: bool = False
    numbered: bool = False  # fıkra number printed as "(n)"


@dataclass
class Article:
    code: int
    kind: int
    num: int
    suf: int
    label: str
    title: str
    status: str  # in_force | mulga | iptal | processed
    group: list[int] = field(default_factory=list)  # codes covered by "MADDE 4 ila 12"
    fikra_explicit: bool = False
    num_style: str = ""  # "paren": (1) (2) …   "dot": 1. 2. …   "": unnumbered
    units: list[Unit] = field(default_factory=list)
    annotations: list[Annotation] = field(default_factory=list)  # on the header itself


def norm_kind(k: str | None) -> int:
    if not k:
        return 0
    k = k.lower().replace("i̇", "i")
    k = re.sub(r"\s+", " ", k)
    if "ek" in k and "geç" in k:
        return 4
    if k.startswith("ek"):
        return 1
    if k.startswith("geç"):
        return 2
    if k.startswith("mük"):
        return 3
    return 0


def parse_num(s: str) -> tuple[int, int]:
    m = re.match(r"(\d+)(?:\s*/\s*([A-ZÇĞİÖŞÜ]))?", s.strip())
    return int(m.group(1)), suffix_code(m.group(2))


def parse_annotation(m: re.Match) -> Annotation:
    label = " ".join(m.group("label").split())
    body = m.group("body")
    # str.lower() turns "İ" into "i" + U+0307, which "(İptal: …)" never matched
    low = re.sub(r"^başlığı\S*\s+(?:ile\s+)?birlikte\s+", "", label.replace("İ", "i").replace("I", "ı").lower())
    if low.startswith("mülga") or low.startswith("yürürlükten"):
        kind = "mulga"
    elif low.startswith("iptal"):
        kind = "iptal"
    elif low.startswith("değişik") or low.startswith("yeniden"):
        kind = "degisik"
    elif low.startswith("ek"):
        kind = "ek"
    else:
        kind = "other"
    a = Annotation(kind=kind, label=label, raw=m.group(0))
    s = ANN_SRC.search(body)
    if s:
        a.date = re.sub(r"\s+", "", s.group("date"))
        a.law_no = s.group("no")
        a.law_type = "KHK" if s.group("khk") else "K"
        a.art = s.group("art").strip()
    else:
        s2 = ANN_AYM.search(body)
        s3 = ANN_RG.search(body)
        if s2:
            a.date = s2.group("date")
            a.law_type = "AYM"
        elif s3:
            a.date = re.sub(r"\s+", "", s3.group("date"))
            a.law_type = "RG"
            a.rg_no = s3.group("rg")
    return a


# "; " or ", " before the next event: "(İptal: Anayasa Mahkemesinin … Kararı ile,
# Yeniden düzenleme: 18/5/1994 - KHK-527/8 md.)"
ANN_SPLIT = re.compile(r"[;,]\s*(?=" + ANN_KEYS + r"[^():]{0,80}?\s*:)")


def strip_annotations(text: str) -> tuple[str, list[Annotation]]:
    anns = []
    for m in ANNOTATION.finditer(text):
        # "(Mülga: 4/12/1985-3239/138 md.; Yeniden düzenleme: 9/4/2003-4842/2 md.)"
        # is two events in one bracket, in order
        parts = ANN_SPLIT.split(m.group(0)[1:-1])
        for part in parts:
            pm = ANNOTATION.fullmatch("(" + part.strip() + ")")
            anns.append(parse_annotation(pm) if pm else parse_annotation(m))
    out = ANNOTATION.sub(" ", text)
    return " ".join(out.split()), anns


# what an annotation's label names beyond its event: "(İptal birinci fıkra: …)",
# "(Mülga ibare: …)". PART: not the whole article; SUBPART: not the whole unit
PART = re.compile(r"fıkra|bent|cümle|ibare|paragraf|tanım|cetvel|liste|tablo|kısım|bölüm")
SUBPART = re.compile(r"cümle|ibare|paragraf|tanım|cetvel|liste|tablo")


def ann_rest(a: Annotation) -> str:
    low = re.sub(r"^başlığı\S*\s+(?:ile\s+)?birlikte\s+", "", a.label.replace("İ", "i").replace("I", "ı").lower())
    return re.sub(r"^(?:değişik|ek|mülga|iptal|yeniden\s+düzenle\w*|mükerrer|yürürlükten\s+kaldır\w*)\s*", "", low)


def removed_status(anns: list[Annotation]) -> str | None:
    """mulga / iptal if the latest status event removed the text; a later
    "Yeniden düzenleme" / "Ek" / "Değişik" re-enacts it."""
    st = None
    for a in anns:
        if a.kind in ("mulga", "iptal"):
            st = a.kind
        elif a.kind in ("degisik", "ek") and st:
            st = None
    return st


def only_status(text_wo_ann: str) -> bool:
    """True if nothing substantive remains once annotations are removed."""
    t = re.sub(r"[\s.,;:…\-–—‒]+", " ", text_wo_ann)
    t = re.sub(r"^\s*\d{1,3}\s*$", "", t)  # an unlinked footnote number
    return len(t.strip()) == 0


# "GEÇİCİ MADDE l8 –", "Madde 4l7 –": the editors typed a letter for the digit 1
DIGIT_TYPO = re.compile(r"^((?:(?:EK|Ek)\s+)?(?:(?:GEÇİCİ|Geçici|EK|Ek|MÜKERRER|Mükerrer)\s+)?(?:MADDE|Madde)\s*)"
                        r"(?=[lI\d]*\d)([lI\d]*[lI][lI\d]*)(?=\s*[-–—])")


def digit_typos(t: str) -> str:
    return DIGIT_TYPO.sub(lambda m: m.group(1) + m.group(2).replace("l", "1").replace("I", "1"), t)


def is_heading(p: Para) -> bool:
    """Section headings and article titles: fully bold, short, no list marker."""
    t = p.text
    if p.in_table or len(t) > 160:
        return False
    if not p.bold_lead or len(p.bold_lead) < len(t) * 0.9:
        return False
    if FIKRA.match(t) or BENT.match(t) or HEADER.match(t):
        return False
    return True


def parse_footnote(text: str) -> dict:
    d = {"text": text}
    m = FN_SRC.search(text)
    if m:
        what = m.group("what")
        d["date"] = m.group("date")
        d["law_no"] = m.group("no")
        d["law_type"] = "KHK" if ("KHK" in what or "Hükmünde" in what) else ("CBK" if "Cumhurbaşkanlığı" in what else "K")
    if re.search(r"Anayasa\s+Mahkemesi", text) and re.search(r"iptal", text, re.I):
        d["aym"] = True
    v = FN_VERB.search(text)
    if v:
        d["verb"] = v.group(1).lower()
    return d


def settle_status(a: Article) -> None:
    """An article with nothing left in force is gone, even when its header
    names parts: "Madde 17 – (İptal birinci fıkra: …) (Ek fıkra: …) (İptal
    ikinci fıkra: …)". It takes the status of its last removed part."""
    if a.status != "in_force" or not a.units:
        return
    if any(u.status in ("in_force", "processed") and not only_status(u.text) for u in a.units):
        return
    removed = [u.status for u in a.units if u.status in ("mulga", "iptal")]
    if removed:
        a.status = removed[-1]


def _ann_date(an) -> tuple[int, int, int] | None:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})$", getattr(an, "date", None) or "")
    return (int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


def settle_reenacted(a: Article) -> None:
    """The reverse case: "Ek Madde 70 – (Ek: …; Mülga: 31/5/2006-5510/106 md.)
    a) (Mülga: …) b) (Yeniden düzenlenen bent: 1/7/2022-7417/2 md.) …". The
    header removed the article, but a later act wrote one of its parts again,
    so the article is in force for that part."""
    if a.status not in ("mulga", "iptal") or not a.units:
        return
    gone = [d for an in a.annotations if an.kind in ("mulga", "iptal") and (d := _ann_date(an))]
    if not gone:
        return
    for u in a.units:
        if u.status != "in_force" or only_status(u.text):
            continue
        back = [d for an in u.annotations if an.kind in ("degisik", "ek") and an not in a.annotations and (d := _ann_date(an))]
        if back and max(back) > max(gone):
            a.status = "in_force"
            return


def merge_bent_continuations(a: Article) -> None:
    """Unlabelled paragraphs between bent (c) and bent (d) belong to the same
    fıkra (later insertions, run-on text), not to new ones: a new fıkra would
    restart its bents at (a)."""
    us = a.units
    idx = TR_ALPHA.index
    i = 1
    while i < len(us):
        u, p = us[i], us[i - 1]
        if u.bent is None and not u.numbered and u.fikra is not None and p.fikra is not None and u.fikra == p.fikra + 1:
            f0 = p.fikra
            last_b = next((x.bent for x in reversed(us[:i]) if x.fikra == f0 and x.bent), None)
            j, f = i, f0
            while j < len(us) and us[j].bent is None and not us[j].numbered and us[j].fikra == f + 1:
                f, j = f + 1, j + 1  # a run of plain paragraphs, each opening a "fıkra"
            nxt = us[j] if j < len(us) else None
            if (last_b and last_b in TR_ALPHA and nxt is not None and nxt.fikra == f and nxt.bent and nxt.bent in TR_ALPHA
                    and 1 <= idx(nxt.bent) - idx(last_b) <= 2):  # older lists skip ç, ğ
                shift = f - f0
                for x in us[i:]:
                    if x.fikra is not None:
                        x.fikra = f0 if x.fikra <= f else x.fikra - shift
                i = j
                continue
        i += 1


def is_annex_head(t: str) -> bool:
    """A short paragraph that opens an annex ("Ek-1", "EK – 2 BAŞVURU FORMU"),
    not a sentence that starts with "Ek-1 sayılı listede …"."""
    if len(t) > 150 or re.match(r"^\s*(?:EK|Ek)\s+(?:GEÇİCİ|Geçici|MADDE|Madde)", t):
        return False
    m = ANNEX_HEAD.match(t)
    if not m or not re.match(r"^\s*(?:EK|Ek)\s*(?:[-–—:]\s*)?(?:\d|[IVX]|$|LER)", t):
        return False
    rest = ANNOTATION.sub("", m.group("rest")).strip(" .:-–—")
    return not rest or not re.search(r"[a-zçğıöşü]", rest)


def parse_act(meta: dict, html: str) -> dict:
    paras, notes = textify(html)
    articles: list[Article] = []
    pending_title: list[str] = []
    preamble: list[str] = []
    cur: Article | None = None
    fikra_counter = 0
    cur_fikra: int | None = None
    cur_bent: str | None = None

    def add_unit(cur: Article, text: str, p: Para, explicit_f: int | None):
        nonlocal fikra_counter, cur_fikra, cur_bent
        body, anns = strip_annotations(text)
        alt = None
        fm = FIKRA.match(body)
        if fm and cur_bent is not None and cur.num_style != "paren":
            n = int(fm.group(1))
            last_alt = cur.units[-1].alt if cur.units else None
            if not (n >= 2 and last_alt is None and n == fikra_counter + 1):
                fm = None  # "a) Öğrencilerini; (1) …": a sub-item of the bent, not a fıkra
        if fm is None and cur.num_style == "paren":
            # "(2) … a) … b) … / 3) Birinci ve ikinci fıkralarda …": the next fıkra
            # typed with one parenthesis after a bent list
            pm = re.match(r"^(\d{1,2})\)\s+(?=[A-ZÇĞİÖŞÜ])", body)
            last_alt = cur.units[-1].alt if cur.units else None
            if pm and int(pm.group(1)) == fikra_counter + 1 >= 2 and last_alt is None:
                fm = pm
        if fm is None and cur.num_style in ("", "dot"):
            dm = DOT_FIKRA.match(body) or (DOT_FIKRA_LOOSE.match(body) if cur.num_style == "dot" else None)
            if dm:
                n = int(dm.group(1))
                prev_alt = cur.units[-1].alt if cur.units else None
                if cur.num_style == "dot":
                    # next dotted fıkra (one may be missing), unless it continues
                    # a numbered sub-list ("1. … 2. …" under a bent)
                    if fikra_counter < n <= fikra_counter + 2 and not (
                            prev_alt and prev_alt.isdigit() and int(prev_alt) == n - 1):
                        fm = dm
                elif n == 1 and cur_bent is None and not any(u.fikra for u in cur.units):
                    cur.num_style = "dot"  # "Madde 7 – 1. … 2. …"
                    fm = dm
        bm = BENT.match(body) if not fm else None
        if not fm and not bm and cur_bent is not None:
            bm = BENT_UP.match(body)  # "Ç)" typed in capitals inside a bent list
        am = ALT_BENT.match(body) if not fm and not bm else None
        if explicit_f is not None:
            cur_fikra, cur_bent = explicit_f, None
        elif fm:
            cur_fikra, cur_bent = int(fm.group(1)), None
            fikra_counter = cur_fikra
            cur.fikra_explicit = True
            if fm.re is FIKRA and not cur.num_style:
                cur.num_style = "paren"
            body = body[fm.end():]
            body, more = strip_annotations(body)
            anns += more
            if bm2 := BENT.match(body):
                # "(1) a) …": the first bent shares the fıkra's paragraph
                cur_bent = bm2.group(1) or bm2.group(2) or bm2.group(3)
                body = body[bm2.end():]
        elif bm:
            cur_bent = (bm.group(1) or bm.group(2) or (bm.group(3) if bm.re is BENT else None)).replace("İ", "i").lower()
            body = body[bm.end():]
            body, more = strip_annotations(body)
            anns += more
            if cur_fikra is None:
                fikra_counter += 1
                cur_fikra = fikra_counter if not cur.fikra_explicit else cur_fikra
        elif am and cur_bent is not None:
            alt = am.group(1) or am.group(2) or (am.group(3) * 2)
            body = body[am.end():]
        else:
            fo = FIKRA_ANN.match(text.strip())
            n_ann = fikra_ordinal(fo.group("o")) if fo else None
            if cur.fikra_explicit and (n_ann or re.match(r"\(\s*Ek\s+fıkra", text.strip(), re.I)):
                # "(1) … (2) … (Mülga üçüncü fıkra …) Kurul üyeliklerinde …":
                # the "(n)" numbering stopped; count paragraphs from here
                cur.fikra_explicit = False
            if not cur.fikra_explicit and not n_ann and cur_bent is not None and body[:1].islower():
                # "a) … b) … / yürürlükten kaldırılmıştır.": the sentence
                # closing a bent list, same fıkra
                cur_bent = None
            elif not cur.fikra_explicit:
                # implicit fıkra: a new paragraph that is not a list item
                fikra_counter = n_ann if n_ann else fikra_counter + 1
                cur_fikra = fikra_counter
                cur_bent = None
        status = "in_force"
        if only_status(body) and anns:
            status = removed_status([a for a in anns if not SUBPART.search(ann_rest(a))]) or "in_force"
        cur.units.append(Unit(
            text=body, fikra=cur_fikra, bent=cur_bent if (bm or am or fm) else None, alt=alt,
            status=status, annotations=anns, footnotes=p.footnotes, in_table=p.in_table,
            numbered=bool(fm),
        ))

    markers = any(not p.in_table and ANN_MARKER_END.search(p.text) for p in paras)
    mode = "main"
    loose_codes: set[int] = set()
    annex_skipped = 0
    appendix: list[dict] = []
    main_articles = articles
    for p in paras:
        t = digit_typos(p.text)
        # The consolidated text ends with provisions of *other* (amending)
        # acts that could not be merged in ("... KANUNA İŞLENEMEYEN
        # HÜKÜMLER"), then a table of amendment dates. In those provisions
        # "bu Kanun" means the amending act, so they must not be read as
        # part of this act.
        if not p.in_table and re.search(r"İŞLENEMEYEN|[İi]şlenemeyen\s+hüküm", t) and len(t) < 200:
            mode = "appendix"
            cur = None
            pending_title = []
            continue
        if not p.in_table and re.search(r"YÜRÜRLÜĞE\s+GİRİŞ\s+TARİHİNİ\s+GÖSTER", t):
            mode = "table"
            cur = None
            continue
        if not p.in_table and len(t) < 200 and re.search(
                r"EK\s+VE\s+DEĞİŞİKLİK\s+YAPAN\s+MEVZUATIN|YÜRÜRLÜKTEN\s+KALDIRDIĞI\s+(?:KANUN|HÜKÜM)", t):
            # "… MEVZUATIN YÜRÜRLÜKTEN KALDIRDIĞI KANUN VE HÜKÜMLERİ GÖSTERİR
            # LİSTE": an editors' table of what amending acts repealed
            mode = "list"
            cur = None
            continue
        if mode == "list":
            continue
        if mode == "main" and p.in_table and len(t) < 260 and not re.search(r"[a-zçğıöşü]", t) and re.search(
                r"DEĞİŞİKLİK\s+(?:GETİREN|YAPAN)", t) and re.search(r"YÜRÜRLÜĞE\s+GİRİŞ\s+TARİH", t):
            # the same table with its heading in the table's own first cell
            # ("… YÖNETMELİĞE EK VE DEĞİŞİKLİK GETİREN YÖNETMELİKLERİN
            # YÜRÜRLÜĞE GİRİŞ TARİHLERİNİ GÖSTEREN TABLO"): only the full
            # heading counts, since table mode does not end
            mode = "table"; cur = None; continue
        if mode == "main" and not p.in_table and len(t) < 220 and not re.search(r"[a-zçğıöşü]", t) and re.search(
                r"DEĞİŞİKLİK\s+(?:GETİREN|YAPAN)|YÜRÜRLÜĞE\s+GİRİŞ\s+TARİH|GÖSTERİR\s+(?:LİSTE|TABLO|CETVEL)", t):
            # the editors' table of amending acts and their dates, with its
            # heading often broken over two or three lines ("5320 SAYILI
            # KANUNA EK VE DEĞİŞİKLİK GETİREN" / "… YÜRÜRLÜĞE GİRİŞ
            # TARİHLERİNİ" / "GÖSTERİR LİSTE"); its rows are not the last
            # article's text
            mode = "table"
            cur = None
            continue
        if markers and not p.in_table:
            p = Para(text=ANN_MARKER.sub(r"\1", t), bold_lead=p.bold_lead, footnotes=p.footnotes, in_table=p.in_table)
            t = p.text
        if mode == "main" and cur is not None and is_annex_head(t) and (
                not p.in_table or re.fullmatch(r"\s*(?:EK|Ek)\s*[-–—]\s*\d{1,2}\s*", t)):
            mode = "annex"
            cur = None
            pending_title = []
            continue
        if mode == "annex":
            # an annexed form may number its own clauses "MADDE 1 …"; only a
            # header that continues this act's numbering ends the annex
            hm = None if p.in_table else (HEADER.match(t) or HEADER_BARE.match(t))
            if hm and hm.group("first"):
                n, sf = parse_num(hm.group("first"))
                c = art_code(norm_kind(hm.group("kind")), n, sf)
                have = {a.code for a in articles}
                top = max((a.num for a in articles if a.kind == 0), default=0)
                if c not in have and (norm_kind(hm.group("kind")) != 0 or n > top):
                    mode = "main"
            if mode == "annex":
                annex_skipped += 1
                continue
        if mode == "table":
            # the date table is sometimes followed by more appendix entries
            if APPX_ENTRY.match(t):
                mode = "appendix"
            else:
                continue
        if mode == "appendix":
            em = APPX_ENTRY.match(t)
            if em:
                appendix.append({"src_no": em.group("no"), "src_date": em.group("date"), "heading": t[:200], "articles": []})
                articles = []
                appendix[-1]["_arts"] = articles
                cur = None
                pending_title = []
                continue
            if not appendix:
                appendix.append({"src_no": None, "src_date": None, "heading": "", "articles": []})
                articles = []
                appendix[-1]["_arts"] = articles
        if mode == "main" and not p.in_table:
            lm = LOOSE_HDR.match(t.replace("İ", "i").replace("I", "ı").lower())
            if lm:
                loose_codes.add(art_code(norm_kind(lm.group(1)), int(lm.group(2)), suffix_code(lm.group(3).upper() if lm.group(3) else None)))
        m = None if p.in_table else (HEADER.match(t) or HEADER_BARE.match(t) or HEADER_NODASH.match(t))
        if m and (m.group("first") or norm_kind(m.group("kind")) == 2):
            kind = norm_kind(m.group("kind"))
            if m.group("first"):
                num, suf = parse_num(m.group("first"))
                unnumbered = False
            else:  # "GEÇİCİ MADDE –" (sole transitional article)
                num, suf, unnumbered = 1, 0, True
            code = art_code(kind, num, suf)
            if (mode == "main" and kind == 0 and num == 1 and not suf
                    and any(a.code == code for a in articles)
                    and max((a.num for a in articles if a.kind == 0), default=0) >= 3):
                # numbering restarts at "MADDE 1": a document embedded after the
                # last article ("… Usul ve Esaslar", a model contract), not this act
                mode = "annex"
                cur = None
                pending_title = []
                annex_skipped += 1
                continue
            group = []
            rest = m.groupdict().get("rest") or ""
            if rest.strip():
                # "ila" and dashes are ranges ("Madde 38 – 43 – (Mülga…)"),
                # commas and "ve" are lists
                toks = re.findall(r"(ila|İLA|" + DASH + r"|" + _NUM + r")", rest)
                prev = num
                is_range = False
                for tk in toks:
                    if tk in ("ila", "İLA") or re.fullmatch(DASH, tk):
                        is_range = True
                        continue
                    n2, s2 = parse_num(tk)
                    if is_range:
                        group.extend(art_code(kind, k) for k in range(prev + 1, n2 + 1))
                        is_range = False
                    else:
                        group.append(art_code(kind, n2, s2))
                    prev = n2
            remainder = t[m.end():] if m.re is not HEADER_BARE else ""
            nums = [parse_num(x)[0] for x in re.findall(_NUM, rest)]
            if len(group) > 80 or (nums and nums[0] <= num):
                # "Madde 7 – 1. Birinci derece …": the "1." opens fıkra 1;
                # a grouped header always counts upward
                group = []
                if nums and nums[0] <= num:
                    remainder = re.sub(r"^\s*(?:" + DASH + r")+\s*", "", t[m.start("rest"):])
            body, anns = strip_annotations(remainder)
            label = code_label(code) + (" (numarasız)" if unnumbered else "")
            status = "in_force"
            whole = [a for a in anns if not PART.search(ann_rest(a))]
            if only_status(body):
                if removed_status(whole):
                    status = removed_status(whole)
                elif re.search(r"yer(?:ler)?ine\s+işlenmiştir|ilgili\s+olup", remainder):
                    status = "processed"
            if re.search(r"yer(?:ler)?ine\s+işlenmiştir", remainder):
                status = "processed"
            cur = Article(
                code=code, kind=kind, num=num, suf=suf, label=label,
                title=(pending_title[-1] if pending_title else "").strip(), status=status, group=group,
                annotations=anns,
            )
            articles.append(cur)
            pending_title = []
            fikra_counter = 0
            cur_fikra = None
            cur_bent = None
            if status in ("in_force",) and body:
                fm = FIKRA.match(body)
                if fm:
                    cur.fikra_explicit = True
                add_unit(cur, remainder, p, None)
            elif body or anns:
                # status-only header: keep a unit so provenance is preserved. "Madde 14 –
                # (İptal birinci fıkra: …)" names a fıkra: that one is gone, the article is not
                fo = FIKRA_ANN.match(remainder.strip())
                n_ann = fikra_ordinal(fo.group("o")) if fo and status == "in_force" else None
                if n_ann:
                    fikra_counter = n_ann
                    cur_fikra = n_ann
                    status_u = removed_status(anns) or "in_force"
                else:
                    status_u = status
                cur.units.append(Unit(text=body, fikra=n_ann, bent=None, alt=None, status=status_u,
                                      annotations=anns, footnotes=p.footnotes))
            continue
        if is_heading(p):
            pending_title.append(t)
            continue
        if cur is None:
            preamble.append(t)
            continue
        if pending_title:
            # a bold line inside an article that wasn't followed by a header:
            # treat as text, not as a title
            for pt in pending_title:
                add_unit(cur, pt, Para(text=pt), None)
            pending_title = []
        add_unit(cur, t, p, None)

    articles = main_articles
    for a in articles:
        merge_bent_continuations(a)
        settle_status(a)
        settle_reenacted(a)
    for ap in appendix:
        ap["articles"] = [asdict(a) for a in ap.pop("_arts")]

    # parse quality signals
    seen: dict[int, int] = {}
    for a in articles:
        seen[a.code] = seen.get(a.code, 0) + 1
    dups = sorted(c for c, n in seen.items() if n > 1)
    main_nums = sorted({a.num for a in articles if a.kind == 0})
    gaps = []
    covered = {c for a in articles for c in [a.code, *a.group]}
    for n in range(1, (max(main_nums) if main_nums else 0) + 1):
        if not any(art_code(0, n, s) in covered for s in range(0, 30)):
            gaps.append(n)

    return {
        **meta,
        "preamble": preamble[:40],
        "articles": [asdict(a) for a in articles],
        "appendix": appendix,
        "footnotes": {str(k): parse_footnote(v) for k, v in notes.items()},
        "quality": {
            "n_articles": len(articles),
            "duplicate_codes": dups,
            "main_number_gaps": gaps[:200],
            "n_gaps": len(gaps),
            "loose_codes": sorted(loose_codes),
            "annex_paragraphs_skipped": annex_skipped,
            "amendment_row_markers": markers,
        },
    }


def load_index() -> dict[str, dict]:
    out = {}
    for f in INDEX.glob("*.json"):
        for r in json.loads(f.read_text()):
            out[r["id"]] = r
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="act ids (default: everything downloaded)")
    a = ap.parse_args(argv)
    idx = load_index()
    PARSED.mkdir(parents=True, exist_ok=True)
    files = sorted(RAW.glob("*/*.html"))
    if a.ids:
        files = [f for f in files if f.stem in set(a.ids)]
    n = 0
    for f in files:
        meta = idx.get(f.stem)
        if not meta:
            continue
        html = f.read_bytes().decode("utf-8", errors="replace")
        try:
            act = parse_act(meta, html)
        except Exception as e:  # keep going; report at the end
            print(f"PARSE FAIL {f.stem}: {e}", file=sys.stderr)
            continue
        (PARSED / f"{f.stem}.json").write_text(json.dumps(act, ensure_ascii=False))
        n += 1
    print(f"parsed {n} acts", file=sys.stderr)


if __name__ == "__main__":
    main()
