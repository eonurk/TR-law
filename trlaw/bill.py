"""Read an amending bill or law as a list of operations on the corpus.

Turkish amending laws are drafted to a fixed grammar (Mevzuat Hazırlama Usul
ve Esasları Hakkında Yönetmelik). Every amending article is one operative
sentence, followed by the new text in quotes:

    MADDE 3- 19/6/1979 tarihli ve 2252 sayılı … Kanununun 5 inci maddesinin
    birinci fıkrasına (f) bendinden sonra gelmek üzere aşağıdaki bent
    eklenmiş ve mevcut (g) bendi buna göre teselsül ettirilmiştir.
    “g) …”

The sentence is a chain of clauses. Each clause names a place (act, madde,
fıkra, bent, alt bent, paragraf, cümle, “ibare”) and ends in a verb:

    eklenmiş                    add        (… sonra/önce gelmek üzere, başına, sonuna)
    değiştirilmiş               amend      (aşağıdaki şekilde / “Y” şeklinde)
    yürürlükten kaldırılmış     repeal
    madde metninden çıkarılmış  strike     (an “ibare”)
    yeniden düzenlenmiş         reenact    (a repealed or annulled provision)
    teselsül ettirilmiş         renumber

Later clauses inherit the place named before them: "… 5 inci maddesinin
birinci fıkrasına …, ikinci fıkrası …" is still article 5, and "fıkraya" or
"bendine" points back at the last fıkra or bent named. "mevcut ikinci fıkra"
means fıkra 2 as numbered before this bill.

`parse_law` turns a law text from tbmm.gov.tr (data/bills/law-NNNN.htm) into
`Op`s; `trlaw.billcheck` lints them against the corpus.
"""

from __future__ import annotations

import html as htmlmod
import re
from dataclasses import dataclass, field
from pathlib import Path

from .parse import ROOT, art_code, code_label, suffix_code
from .refs import ITEM, ITEM_PARTS, ORD, ORDWORD_RE, SEP, kind_of, ordword, tr_lower

BILLS = ROOT / "data" / "bills"

# --------------------------------------------------------------------------
# text


def law_paragraphs(path: Path) -> list[str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_text(), "html.parser")
    out = []
    for p in soup.find_all("p"):
        t = re.sub(r"\s+", " ", htmlmod.unescape(p.get_text(" "))).replace("­", "").strip()
        t = t.replace('"', "”") if t.count('"') and not t.count("“") else t
        if t:
            out.append(t)
    return out


ART_HEAD = re.compile(r"^(?:(?P<k>GEÇİCİ|Geçici|EK|Ek)\s+)?(?:MADDE|Madde)\s+(?P<n>\d+)\s*[-–—]\s*")
SUB_HEAD = re.compile(r"^\((\d+)\)\s*")
ITEM_HEAD = re.compile(r"^([a-zçğıöşü]{1,2}|\d{1,2})\)\s*")


@dataclass
class Block:
    """A quoted run of new text: one or more paragraphs, quote marks stripped."""
    paras: list[str]

    @property
    def text(self) -> str:
        return "\n".join(self.paras)


@dataclass
class BillArticle:
    no: int  # MADDE n; the bill's own GEÇİCİ MADDE n is 1000 + n
    lines: list[str] = field(default_factory=list)  # unquoted paragraphs, article head stripped
    blocks: list[Block] = field(default_factory=list)
    kind: str = "norm"  # amend | norm | entry_into_force | execution


@dataclass
class Law:
    no: str
    title: str
    accepted: str | None
    articles: list[BillArticle]
    annexes: list[str]


def split_law(paras: list[str], no: str = "", title: str = "") -> Law:
    arts: list[BillArticle] = []
    annexes: list[str] = []
    depth = 0
    cur_block: list[str] | None = None
    accepted = None
    for t in paras:
        opens_quote = depth == 0 and t.startswith("“")
        quoted = depth > 0 or opens_quote
        depth = max(0, depth + t.count("“") - t.count("”"))
        if quoted and arts:
            if cur_block is None:
                cur_block = []
                arts[-1].blocks.append(Block(cur_block))
            s = t
            if opens_quote or (len(cur_block) == 0 and s.startswith("“")):
                s = s[1:]
            if depth == 0 and s.endswith("”"):
                s = s[:-1]
            elif depth == 0:
                s = re.sub(r"”\s*[.,;]?$", "", s)
            cur_block.append(s.strip())
            if depth == 0:
                cur_block = None
            continue
        cur_block = None
        m = re.match(r"Kabul\s+Tarihi\s*:\s*(\S+)", t)
        if m:
            accepted = m.group(1)
            continue
        m = ART_HEAD.match(t)
        if m:
            n = int(m.group("n"))
            if m.group("k") and tr_lower(m.group("k")).startswith("g"):
                n += 1000
            arts.append(BillArticle(n, [t[m.end():]]))
            continue
        if not arts:
            continue
        if re.match(r"^\(?[IVX\d]+\)?\s*SAYILI\s+", t) or (re.match(r"^EK\s*[-–:]?\s*\d*\b", t) and t.isupper()):
            # annexes after the last article ("(1) SAYILI LİSTE")
            annexes.append(t)
            arts[-1].lines.append("\x00")  # stop: nothing after this is the article's own text
            continue
        if arts[-1].lines and arts[-1].lines[-1] == "\x00":
            annexes.append(t)
            continue
        arts[-1].lines.append(t)
    for a in arts:
        a.lines = [x for x in a.lines if x != "\x00"]
        body = " ".join(a.lines)
        if re.search(r"yürürlüğe\s+girer\.?\s*$", body):
            a.kind = "entry_into_force"
        elif re.search(r"yürütür\.?\s*$", body):
            a.kind = "execution"
        elif any(FINITE.search(tr_lower(x)) for x in a.lines):
            a.kind = "amend"
    return Law(no, title, accepted, arts, annexes)


# --------------------------------------------------------------------------
# operations

LEVELS = ("act", "art", "fikra", "bent", "alt", "term", "para", "cumle")
TR_ALPHA = "abcçdefgğhıijklmnoöprsştuüvyz"

VERB_RE = re.compile(
    r"(?P<strike>(?:(?:madde|fıkra|bent|cümle)\s+)?metn?inden\s+çıkarılm[ıi]ş(?:t[ıi]r)?|çıkarılm[ıi]ş(?:t[ıi]r)?)"
    r"|(?P<repeal>yürürlükten\s+kaldırılm[ıi]ş(?:t[ıi]r)?)"
    r"|(?P<reenact>yeniden\s+düzenlenm[ıi]ş(?:t[ıi]r)?)"
    r"|(?P<renumber>(?:buna\s+göre\s+)?teselsül\s+ettirilm[ıi]ş(?:t[ıi]r)?)"
    r"|(?P<add>eklenm[ıi]ş(?:t[ıi]r)?|ilave\s+edilm[ıi]ş(?:t[ıi]r)?)"
    r"|(?P<amend>değiştirilm[ıi]ş(?:t[ıi]r)?)"
)

NUMW = r"(?:" + ORDWORD_RE + r"|son|\(\s*\d+\s*\)\s*numaralı|\(\s*[a-zçğıöşü]\s*\)|\d+" + ORD + r")"
NUMLIST = NUMW + r"(?:" + SEP + NUMW + r")*"
PAREN = r"\(\s*[a-zçğıöşü\d]{1,2}\s*\)"
PARENLIST = PAREN + r"(?:\s*(?:,|\bve\b|\bile\b|\bila\b)\s*" + PAREN + r")*"
PRE = r"(?:(?P<{}>mevcut|mülga|iptal\s+edilen)\s+)?"

TOKEN_SPECS = [
    ("verb", VERB_RE.pattern),
    ("seklinde", r"§(?P<sq>\d+)§\s*(?:şeklinde|olarak)"),
    ("asagidaki_sekilde", r"aşağıdaki\s+şekilde"),
    ("obj", r"aşağı(?:daki|da\s+yer\s+alan)\s+(?:\(\s*[a-zçğıöşü\d]{1,2}\s*\)\s*(?:numaralı\s+)?|§\d+§(?:\s*(?:,|\bve\b)\s*§\d+§)*\s*)?(?P<ow>ek\s+geçici\s+madde\w*|geçici\s+madde\w*|ek\s+madde\w*|madde\w*|fıkra\w*|alt\s*ben[dt]\w*|"
            r"ben[dt]\w*|cümle\w*|paragraf\w*|tanım\w*|[a-zçğıöşü]+)"),
    ("annex", r"(?:ekli\s+)?(?:ek\s*)?\(\s*(?P<an>[ivxlcı\d]+)\s*\)\s*sayılı\s+(?:[a-zçğıöşü]+\s+){0,2}?(?:cetvel|liste|tablo|tarife)\w*"
              r"|ekli\s+(?:[a-zçğıöşü]+\s+){0,3}?(?:cetvel|liste|tablo|tarife|harita)\w*"),
    ("annex2", r"(?<=ve\s)(?:cetvel|liste|tablo|tarife)\w*"),
    ("diger", r"diğer\s+(?P<dw>fıkra|ben[dt]|madde|cümle)\w*"),
    ("pos", r"(?P<pw>sonra|önce)\s+gelmek\s+üzere"),
    ("edge", r"(?<![a-zçğıöşü])(?P<ew>başına|sonuna)(?![a-zçğıöşü])"),
    ("term", PRE.format("tp") + r"§(?P<tq>\d+)§\s*tanım(?P<tsf>\w*)"),
    ("ibare", r"(?P<iq>§\d+§(?:\s*(?:,|\bve\b|\bile\b)\s*§\d+§)*)\s*(?:ibare|ifade|kelime|sözcük|rakam)(?P<isuf>\w*)"),
    ("alt", PRE.format("ap") + r"(?P<al>" + PARENLIST + r")\s*numaralı\s+alt\s*ben[dt](?P<asuf>\w*)"),
    ("bent", PRE.format("bp") + r"(?P<bl>" + PARENLIST + r")\s*(?:numaralı\s+)?ben[dt](?P<bsuf>\w*)"),
    ("art", PRE.format("mp") + r"(?<![\d/.])(?P<ml>" + ITEM + r"(?:" + SEP + ITEM + r")*)\s+madde(?P<msuf>\w*)"),
    ("fikra", PRE.format("fp") + r"(?P<fl>" + NUMLIST + r")\s+fıkra(?P<fsuf>\w*)"),
    ("para", r"(?P<pl>" + NUMLIST + r")\s+paragraf(?P<psuf>\w*)"),
    ("cumle", PRE.format("cp") + r"(?P<cl>" + NUMLIST + r")\s+cümle(?P<csuf>\w*)"),
    ("title", r"başlığ(?P<tsuf>\w*)(?P<tw>\s+(?:ile\s+)?birlikte)?"),
    ("section", r"(?:" + ORDWORD_RE + r")\s+(?:kısm|bölüm|kitab)\w*"),
    ("a_art", r"(?:(?:aynı|bu)\s+)?madde(?:nin|ye|de|den|yi)(?![a-zçğıöşü])"),
    ("a_fikra", r"(?:(?:aynı|bu)\s+)?fıkra(?:nın|ya|da|dan|yı)(?![a-zçğıöşü])"),
    ("a_bent", r"(?:(?:aynı|bu)\s+)?(?:bend(?:in|ine|inde|inden|i)|bent(?:te|ten)|bende)(?![a-zçğıöşü])"),
    ("a_cumle", r"(?:(?:aynı|bu)\s+)?cümle(?:nin|ye|de|den|yi)(?![a-zçğıöşü])"),
    ("a_term", r"(?:(?:aynı|bu)\s+)tanım(?:ın|a|da|dan|ı)(?![a-zçğıöşü])"),
    ("a_para", r"(?:(?:aynı|bu)\s+)?paragraf(?:ın|a|ta|tan|ı)(?![a-zçğıöşü])"),
    ("act", r"§a(?P<ai>\d+)§"),
    ("quote", r"§(?P<qq>\d+)§"),
]
PLACE_KINDS = {"act", "art", "fikra", "bent", "alt", "term", "para", "cumle", "a_art", "a_fikra", "a_bent", "a_cumle",
               "a_term", "a_para", "title"}
NOM_SUF = re.compile(r"^(?:s?[ıiuü]|l[ae]r[ıi])$")  # "maddesi", "bendi", "fıkraları": a target, not an owner
TOKEN_RE = re.compile("|".join(f"(?P<T_{n}>{p})" for n, p in TOKEN_SPECS))

# act naming at the head of a clause: "10/3/1983 tarihli ve 2803 sayılı Jandarma … Kanununun"
ACT_HEAD = re.compile(r"(?<![(\d/])(?:(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})\s+tarihli\s+ve\s+)?(\d+)\s+(?:sayılı|numaralı)\s+")
ACT_NOUN = re.compile(r"^(?:kanun|kararname|tüzü|nizamname|yönetmeli|içtüzü)", re.I)
LENIENT_STOP = re.compile(r"^(?:madde|fıkra|bend|bent|cetvel|liste|tablo|tarife|ibare|cümle|paragraf|tanım|başlı|bölüm|kısım|yer|alan)")
CONNECT = {"ve", "ile", "ilişkin", "dair", "hakkında", "ait", "için", "olan", "bazı", "veya", "ilgili", "yönelik", "&", "-", "–", "bu", "dâir"}
SELF_ACT = re.compile(r"(?<![a-zçğıöşü])bu\s+kanun(?:un|a|da|la)?(?![a-zçğıöşü])")
NAMED_ACT = re.compile(r"(?:\d{1,2}\s+[A-ZÇĞİÖŞÜ][a-zçğıöşü]+\s+\d{4}\s+tarihli\s+)?"
                       r"(?P<t>(?:[A-ZÇĞİÖŞÜ][\wçğıöşüâîûÂÎÛ’']*\s+){1,10}?)(?P<n>Nizamname|Tüzü|Kanunu)\w*")
# a finite operation verb ends an operative sentence
FINITE = re.compile(r"(?:eklenm|değiştirilm|kaldırılm|çıkarılm|düzenlenm|ettirilm|edilm)[ıi]ş(?:t[ıi]r)?\s*\.?\s*$")


@dataclass
class ActRef:
    no: str | None
    act_type: str  # K | KHK | CBK | KARARNAME | T | DOC | SELF
    name: str
    date: tuple[int, int, int] | None
    case: str  # gen | dat | nom
    text: str


def scan_act(s: str, start: int) -> tuple[int, ActRef] | None:
    """Act noun after "N sayılı" at s[start:]: -> (end, ActRef)."""
    return _scan_act(s, start, lenient=False) or _scan_act(s, start, lenient=True)


def _scan_act(s: str, start: int, lenient: bool) -> tuple[int, ActRef] | None:
    """Strict: the title is capitalised words and connectives. Lenient (second
    try): old titles keep lower-case words and even nest another act ("1608
    sayılı Avrupa Konseyi … Anlaşmasına ek Üçüncü Protokolün onaylanmasına dair
    29/8/1961 tarihli ve 358 sayılı Kanuna Ek Kanunun"): any words, up to 40,
    until an act noun ends the title."""
    words = list(re.finditer(r"\S+", s[start:]))
    if lenient:
        words = words[:40]
    title: list[str] = []
    fallback = None
    for i, w in enumerate(words):
        raw = w.group(0)
        bare = raw.strip(",;:“”\"()")
        wl = tr_lower(bare)
        if ACT_NOUN.match(wl):
            nxt = words[i + 1].group(0) if i + 1 < len(words) else ""
            nn = words[i + 2].group(0) if i + 2 < len(words) else ""
            ends = (raw[-1:] in ",;:") or not nxt or nxt.startswith("§") or nxt[:1].isdigit()
            if not ends and (nxt[:1].isupper() or (tr_lower(nxt) in CONNECT and nn[:1].isupper())):
                # "… Kanun Hükmünde Kararname", "… Kanunu ve Bazı Kanunlarda …": the title
                # goes on. Keep this noun in case it does not ("Kanunun Anayasa Mahkemesi
                # tarafından iptal edilen …", "Kanunun İkinci Kısım …")
                if re.search(r"[ıiuü]n$", wl) and wl != "kanun":
                    fallback = (i, list(title) + [bare], raw)
                title.append(bare)
                continue
            return _act_end(s, start, w, raw, title + [bare], wl)
        if bare[:1].isupper() or wl in CONNECT or bare[:1].isdigit() or raw[:1] in "(“":
            title.append(bare)
            continue
        if lenient and not raw.startswith("§") and raw[-1:] not in ";:" and not FINITE.search(raw) \
                and not LENIENT_STOP.match(wl):
            title.append(bare)
            continue
        break
    if fallback:
        i, t, raw = fallback
        return _act_end(s, start, words[i], raw, t, tr_lower(raw.strip(",;:“”\"()")))
    return None


def _act_end(s: str, start: int, w, raw: str, title: list[str], wl: str) -> tuple[int, ActRef]:
    # the act's kind is its last noun: "… Cumhurbaşkanlığı Kararnamesinin Değiştirilerek
    # Kabul Edilmesine Dair Kanun" is a law, not a decree
    prev = tr_lower(" ".join(title[-3:-1]))
    if wl.startswith("kararname") and prev.endswith("kanun hükmünde"):
        at = "KHK"
    elif wl.startswith("kararname") and prev.endswith("cumhurbaşkanlığı"):
        at = "CBK"
    elif wl.startswith("kararname"):
        at = "KARARNAME"
    elif wl.startswith(("tüzü", "nizamname")):
        at = "T"
    elif wl.startswith(("yönetmeli", "içtüzü")):
        at = "DOC"
    else:
        at = "K"
    case = "gen" if re.search(r"[ıiuü]n$", wl) and wl != "kanun" else ("dat" if re.search(r"[ae]$", wl) else "nom")
    return start + w.start() + len(raw.rstrip(",;:")), ActRef(None, at, " ".join(title), None, case, "")


@dataclass
class Loc:
    act: int | None = None  # index into Parsed.acts
    art: list[int] | None = None  # article codes
    fikra: list | None = None  # ints, -1 = "son", or a letter for "(c) fıkrası"
    bent: list | None = None
    alt: list | None = None
    term: list | None = None  # a definition named by its term: “Kurul” tanımı
    para: list | None = None
    cumle: list | None = None
    title: bool = False
    with_title: bool = False
    section: str | None = None
    annex: str | None = None
    flags: dict = field(default_factory=dict)  # level -> "mevcut" | "mülga" | "iptal edilen"

    def copy(self) -> "Loc":
        return Loc(self.act, self.art, self.fikra, self.bent, self.alt, self.term, self.para, self.cumle,
                   self.title, self.with_title, self.section, self.annex, dict(self.flags))

    def set(self, level: str, value, flag: str | None = None) -> None:
        i = LEVELS.index(level)
        setattr(self, level, value)
        for lv in LEVELS[i + 1:]:
            setattr(self, lv, None)
            self.flags.pop(lv, None)
        self.flags.pop(level, None)
        if flag:
            self.flags[level] = flag
        self.title = self.with_title = False
        self.annex = None
        if level in ("act", "art"):
            self.section = None

    def depth(self) -> str:
        for lv in reversed(LEVELS):
            if getattr(self, lv) is not None:
                return lv
        return "act"

    def describe(self, acts=None) -> str:
        parts = []
        if self.art:
            parts.append(", ".join(code_label(c) for c in self.art))
        for lv, word in (("fikra", "fıkra"), ("bent", "bent"), ("alt", "alt bent"), ("term", "tanım"), ("para", "paragraf"),
                         ("cumle", "cümle")):
            v = getattr(self, lv)
            if v:
                fl = self.flags.get(lv)
                vs = ", ".join("son" if x == -1 else (f"“{x}”" if lv == "term" else f"({x})" if isinstance(x, str) else str(x))
                               for x in v)
                parts.append(f"{fl + ' ' if fl else ''}{word} {vs}")
        if self.title:
            parts.append("başlık")
        if self.section:
            parts.append(self.section)
        if self.annex:
            parts.append("ek " + self.annex)
        return " / ".join(parts) or "(whole act)"


@dataclass
class Op:
    art: int  # bill article
    item: str  # "(2) a)" inside the bill article
    verb: str | None  # add | amend | repeal | strike | reenact | renumber
    loc: Loc
    anchor: tuple[str, object] | None = None  # (level, value) or ("ibare", text)
    where: str | None = None  # after | before | start | end
    old: list[str] = field(default_factory=list)  # quoted wording named in the target
    plural: bool = False  # "ibareleri": every occurrence
    new: list[str] = field(default_factory=list)  # inline new wording
    obj: str | None = None  # "geçici madde", "fıkra", "bent", "şekilde" (replacement text follows)…
    obj_plural: bool = False
    blocks: list[int] = field(default_factory=list)
    rest: str | None = None  # "diğer fıkralar … teselsül"
    clause: str = ""
    obj_annex: str | None = None
    relabel: tuple | None = None  # "(f) bendi (g) bendi olarak teselsül"
    obj_label: list | None = None  # "… sonra gelmek üzere 274/A maddesi eklenmiştir"
    anchor_flag: str | None = None  # "mevcut onüçüncü fıkrasından sonra"
    coord: bool = False


class Parsed:
    """A law read into operations, with the acts it names."""

    def __init__(self, law: Law):
        self.law = law
        self.acts: list[ActRef] = []
        self.ops: list[Op] = []
        self.unparsed: list[tuple[int, str]] = []  # operative text with a verb but no op
        self.norm_text: list[tuple[int, str]] = []  # the bill's own (non-amending) provisions
        for a in law.articles:
            if a.kind == "amend":
                self._article(a)
            else:
                for t in a.lines:
                    self.norm_text.append((a.no, t))
        self._assign_blocks()

    # -- act namings
    def _act_index(self, ref: ActRef) -> int:
        for i, r in enumerate(self.acts):
            if r.no == ref.no and r.act_type == ref.act_type and (r.date == ref.date or not ref.date or not r.date):
                if ref.date and not r.date:
                    r.date = ref.date
                if len(ref.name) > len(r.name):
                    r.name = ref.name
                return i
        self.acts.append(ref)
        return len(self.acts) - 1

    def _mask(self, s: str) -> tuple[str, list[str], dict[int, int]]:
        """Replace quotes by §n§ and act namings by §aN§ (on the original-case
        text, since titles are recognised by capitals)."""
        quotes: list[str] = []

        def q(m):
            quotes.append(m.group(1))
            return f" §{len(quotes) - 1}§ "

        # a quoted act title right after "sayılı" stays text
        s = re.sub(r"(?<!sayılı )“([^”]*)”", q, s)
        s = s.replace("“", "").replace("”", "")
        acts: dict[int, int] = {}
        out, pos = [], 0
        for m in ACT_HEAD.finditer(s):
            if m.start() < pos:
                continue
            sc = scan_act(s, m.end())
            if not sc:
                continue
            end, ref = sc
            ref.no = m.group(4)
            if m.group(3):
                ref.date = (int(m.group(3)), int(m.group(2)), int(m.group(1)))
            ref.text = s[m.start():end]
            k = len(acts)
            acts[k] = self._act_index(ref)
            out.append(s[pos:m.start()] + f" §a{k}§ ")
            pos = end
        out.append(s[pos:])
        s = "".join(out)
        # "Bu Kanunun" in an operative clause: the bill itself (entry into force etc.)
        return s, quotes, acts

    def _article(self, a: BillArticle) -> None:
        outer: Loc | None = None  # scope opened by "… Kanununun;" or "… maddesinin;"
        inner: Loc | None = None  # nested: "b) … bölümünün;" then "1) …"
        pending: list[Op] = []  # list items waiting for the shared verb
        list_verb: str | None = None  # "… yürürlükten kaldırılmıştır:" then the items
        sub = item = ""
        for line in a.lines:
            m = SUB_HEAD.match(line)
            if m:
                sub, item = f"({m.group(1)})", ""
                line = line[m.end():]
                outer = inner = None
                list_verb = None
            m = ITEM_HEAD.match(line)
            depth = 0
            if m:
                depth = 2 if m.group(1).isdigit() else 1
                item = (item.split(" ")[0] + " " if depth == 2 and item else "") + f"{m.group(1)})"
                line = line[m.end():]
                if depth == 1:
                    inner = None
            carry = (inner or outer) if depth == 2 else (outer if depth == 1 or sub else outer)
            stripped = line.rstrip()
            low = tr_lower(stripped)
            in_list = carry is not None or list_verb is not None or bool(pending)
            operative = (FINITE.search(low) or stripped.endswith((";", ":")) or (depth and in_list)
                         or (in_list and VERB_RE.fullmatch(low.rstrip(". "))))
            if not operative:
                self.norm_text.append((a.no, line))
                if not depth:
                    outer = inner = None
                continue
            label = " ".join(x for x in (sub, item) if x)
            masked, quotes, acts = self._mask(line)
            if not acts and carry is None:
                mm = NAMED_ACT.match(masked.strip())
                if mm and (ref := self._named(mm)) is not None:
                    masked = masked.replace(mm.group(0), " §a0§ ", 1)
                    acts = {0: self._act_index(ref)}
            L = tr_lower(masked)
            ops, end_loc, dangling, bare_verb = self._clauses(a.no, label, L, quotes, acts, carry, line)
            line_verb = next((o.verb for o in reversed(ops) if o.verb), None)
            if pending and (bare_verb or line_verb):
                # "a) … şeklinde, b) … şeklinde değiştirilmiştir."
                for o in pending:
                    o.verb = o.verb or bare_verb or line_verb
                self.ops.extend(pending)
                pending = []
            self.ops.extend(ops)
            if dangling:
                if list_verb:
                    for o in dangling:
                        o.verb = o.verb or list_verb
                    self.ops.extend(dangling)
                else:
                    pending.extend(dangling)
            if stripped.endswith(":") and bare_verb is None and (v := VERB_RE.search(low)):
                list_verb = next(k for k, x in v.groupdict().items() if x)
            if stripped.endswith(";") and end_loc.act is not None:
                if depth == 1:
                    inner = end_loc
                else:
                    outer, inner = end_loc, None
            elif not depth and not stripped.endswith(":"):
                outer = inner = None
        if pending:
            self.ops.extend(pending)

    def _named(self, m) -> ActRef | None:
        # "Darülaceze Nizamnamesinin …": an act named by title only
        n = m.group("n")
        at = "T" if n in ("Nizamname", "Tüzü") else "K"
        return ActRef(None, at, (m.group("t") + n).strip(), None, "gen", m.group(0))

    def _clauses(self, bill_art, label, L, quotes, acts, start, raw):
        loc = start.copy() if start is not None else Loc()
        last_named: dict[str, object] = {}  # for "bu cümle", "aynı fıkra"
        ops: list[Op] = []
        pending: list[Op] = []
        last_tok: tuple[str, object] | None = None  # the last place named (anchor candidate)
        nom: str | None = None  # level of a place just named in the nominative
        touched = False
        bare_verb = None

        def new_draft():
            return {"old": [], "new": [], "plural": False, "obj": None, "anchor": None, "where": None,
                    "obj_plural": False, "rest": None, "annex": None, "relabel": None, "anchor_flag": None,
                    "obj_label": None}

        draft = new_draft()

        def has_content():
            return bool(draft["old"] or draft["new"] or draft["obj"] or draft["anchor"] or draft["where"]
                        or draft["annex"] or draft["relabel"])

        def close(coord=False):
            nonlocal draft, touched
            o = Op(bill_art, label, None, loc.copy(), draft["anchor"], draft["where"], list(draft["old"]),
                   draft["plural"], list(draft["new"]), draft["obj"], draft["obj_plural"], rest=draft["rest"],
                   obj_annex=draft["annex"])
            o.relabel = draft["relabel"]
            o.obj_label = draft["obj_label"]
            o.anchor_flag = draft["anchor_flag"]
            o.coord = coord
            o.clause = raw
            pending.append(o)
            draft = new_draft()
            touched = False

        def finish(verb):
            nonlocal pending
            # coordinated targets take the shared object: "(c) bendi ile yedinci cümlesi aşağıdaki şekilde"
            for i, o in enumerate(pending):
                if o.coord and not o.obj:
                    nxt = next((x for x in pending[i + 1:] if x.obj or x.new), None)
                    if nxt is not None:
                        o.obj = nxt.obj
                        o.new = list(nxt.new) if not nxt.obj else []
                o.verb = o.verb or verb
            ops.extend(pending)
            pending = []

        for m in TOKEN_RE.finditer(L):
            kind = next(k[2:] for k, v in m.groupdict().items() if k.startswith("T_") and v is not None)
            g = m.groupdict()
            prev_nom, nom = nom, None
            if kind in ("art", "fikra", "bent", "alt") and re.match(r"\s*olarak\b", L[m.end():m.end() + 10]):
                vals = {"art": lambda: parse_arts(g["ml"]), "fikra": lambda: parse_numlist(g["fl"]),
                        "bent": lambda: parse_parens(g["bl"]), "alt": lambda: parse_parens(g["al"])}[kind]()
                draft["relabel"] = (kind, vals)  # "mevcut (f) bendi (g) bendi olarak teselsül"
                nom = prev_nom
                continue
            is_place = kind in PLACE_KINDS and not (kind == "title" and g["tw"])
            if is_place and prev_nom is not None and not has_content():
                # "(c) bendi ile yedinci cümlesi", "başlığı ve ikinci fıkrası": the
                # first target is complete; the next one hangs off its parent
                close(coord=True)
                if prev_nom == "title":
                    loc.title = False
                else:
                    i = LEVELS.index(prev_nom)
                    for lv in LEVELS[i:]:
                        setattr(loc, lv, None)
                        loc.flags.pop(lv, None)
            if kind == "act":
                if has_content():
                    close()
                ai = acts[int(g["ai"])]
                loc.set("act", ai)
                touched = True
                last_tok = None
                continue
            if kind in ("art", "fikra", "bent", "alt", "term", "para", "cumle"):
                if kind == "art":
                    vals = parse_arts(g["ml"])
                    if vals is None:
                        continue
                    flag, suf = g["mp"], g["msuf"]
                elif kind == "fikra":
                    vals, flag, suf = parse_numlist(g["fl"]), g["fp"], g["fsuf"]
                elif kind == "bent":
                    vals, flag, suf = parse_parens(g["bl"]), g["bp"], g["bsuf"]
                elif kind == "alt":
                    vals, flag, suf = parse_parens(g["al"]), g["ap"], g["asuf"]
                elif kind == "term":
                    vals, flag, suf = [quotes[int(g["tq"])]], g["tp"], g["tsf"]
                elif kind == "para":
                    vals, flag, suf = parse_numlist(g["pl"]), None, g["psuf"]
                else:
                    vals, flag, suf = parse_numlist(g["cl"]), g["cp"], g["csuf"]
                if not vals:
                    continue
                if kind == "fikra" and isinstance(vals[0], str):
                    kind = "bent"  # "(c) fıkrası": a lettered fıkra is a bent in our tree
                if (draft["anchor"] and draft["where"] and not (draft["obj"] or draft["old"] or draft["new"])
                        and NOM_SUF.match(suf or "")):
                    # "274 üncü maddesinden sonra gelmek üzere 274/A maddesi eklenmiştir": the new unit
                    draft["obj"] = {"art": "madde", "fikra": "fıkra", "bent": "bent", "alt": "alt bent",
                                    "term": "tanım", "cumle": "cümle", "para": "paragraf"}[kind]
                    draft["obj_label"] = vals
                    continue
                if has_content():
                    close()
                loc.set(kind, vals, " ".join(flag.split()) if flag else None)
                last_named[kind] = vals
                last_tok = (kind, vals)
                touched = True
                if NOM_SUF.match(suf or ""):
                    nom = kind
                continue
            if kind in ("a_art", "a_fikra", "a_bent", "a_cumle", "a_term", "a_para"):
                lv = kind[2:]
                if has_content():
                    close()
                val = getattr(loc, lv) if getattr(loc, lv) is not None else last_named.get(lv)
                if val is not None:
                    loc.set(lv, val, loc.flags.get(lv))
                last_tok = (lv, val)
                touched = True
                continue
            if kind == "title":
                if g["tw"]:
                    loc.with_title = True
                else:
                    loc.title = True
                    if NOM_SUF.match(g["tsuf"] or ""):
                        nom = "title"
                touched = True
                continue
            if kind == "section":
                loc.section = m.group(0)
                touched = True
                continue
            if kind in ("annex", "annex2"):
                if draft["obj"] or (pending and pending[-1].obj):
                    if not draft["obj"]:
                        pending[-1].obj_annex = g.get("an") or m.group(0)
                    else:
                        draft["annex"] = g.get("an") or m.group(0)
                else:
                    if has_content():
                        close()
                    loc.annex = g.get("an") or m.group(0)
                    touched = True
                continue
            if kind == "ibare":
                qs = [quotes[int(x)] for x in re.findall(r"§(\d+)§", g["iq"])]
                suf = g["isuf"] or ""
                if re.match(r"(?:si|leri)nden$", suf) and re.match(r"\s*(?:sonra|önce)\b", L[m.end():m.end() + 12]):
                    if draft["old"] or draft["obj"] or draft["new"]:
                        close()
                    last_tok = ("ibare", qs[0])
                    continue
                if draft["new"] or (draft["old"] and draft["obj"]):
                    close()
                draft["old"].extend(qs)
                draft["plural"] = draft["plural"] or suf.startswith("leri") or len(qs) > 1
                touched = True
                continue
            if kind == "seklinde":
                draft["new"].append(quotes[int(g["sq"])])
                close()
                continue
            if kind == "quote":
                # “Bakanlık” ibaresi “Bakanlıklar” ve …: "şeklinde" left out
                if draft["old"] and not draft["new"]:
                    draft["new"].append(quotes[int(g["qq"])])
                    close()
                continue
            if kind == "asagidaki_sekilde":
                draft["obj"] = "şekilde"
                close()
                continue
            if kind == "obj":
                w = " ".join(g["ow"].split())
                if draft["obj"]:
                    close()
                draft["obj"] = next((n for n in OBJ_NAMES if w.replace("bend", "bent").startswith(n)), w)
                draft["obj_plural"] = bool(re.search(r"l[ae]r", w[len(draft["obj"]):]))
                if not draft["obj_plural"] and re.match(r"§\d+§\s*(?:,|ve)", L[m.start() + 9:m.start() + 30].lstrip()):
                    draft["obj_plural"] = True
                continue
            if kind == "pos":
                if draft["anchor"] and (draft["old"] or draft["obj"] or draft["new"]):
                    close()
                if last_tok and last_tok[0] == "ibare":
                    draft["anchor"] = last_tok
                elif last_tok and last_tok[1] is not None:
                    lv, val = last_tok
                    draft["anchor"] = (lv, val)
                    draft["anchor_flag"] = loc.flags.get(lv)
                    # the anchor names a sibling: the place is its parent
                    i = LEVELS.index(lv)
                    for x in LEVELS[i:]:
                        setattr(loc, x, None)
                        loc.flags.pop(x, None)
                draft["where"] = "after" if g["pw"] == "sonra" else "before"
                last_tok = None
                continue
            if kind == "edge":
                if draft["where"] and (draft["old"] or draft["obj"] or draft["new"]):
                    close()
                draft["where"] = "start" if g["ew"] == "başına" else "end"
                continue
            if kind == "diger":
                draft["rest"] = {"bend": "bent"}.get(g["dw"], g["dw"])
                touched = True
                continue
            if kind == "verb":
                verb = next(k for k in ("strike", "repeal", "reenact", "renumber", "add", "amend") if g.get(k))
                if not touched and not has_content() and not pending:
                    bare_verb = verb  # the verb shared by the list items above
                    continue
                if has_content() or touched:
                    close()
                finish(verb)
                continue
        dangling: list[Op] = []
        if has_content() or (touched and pending):
            close()
        if pending:
            dangling = pending  # list items whose verb comes later
        for o in ops + dangling:
            fix_add(o)
        return ops, loc, dangling, bare_verb

    def _assign_blocks(self) -> None:
        by_art: dict[int, list[Op]] = {}
        for o in self.ops:
            by_art.setdefault(o.art, []).append(o)
        self.block_problems: list[str] = []
        for a in self.law.articles:
            ops = [o for o in by_art.get(a.no, []) if o.obj]
            labels = [block_label(b) for b in a.blocks]
            nb = len(a.blocks)
            i = 0
            for k, o in enumerate(ops):
                if i >= nb and o.obj == "annex" and self.law.annexes:
                    continue  # the list is printed after the last article
                if i >= nb:
                    self.block_problems.append(f"MADDE {a.no}: no quoted text for “{o.obj}”")
                    break
                o.blocks.append(i)
                i += 1
                want = op_labels(o)
                taken = {labels[o.blocks[0]]}
                left = len(ops) - k - 1
                while i < nb and nb - i > left:
                    lab = labels[i]
                    fits = (lab is not None and lab not in taken and
                            ((want is not None and lab in want) or
                             (want is None and (o.obj_plural or o.obj_annex) and lab[0] == (labels[o.blocks[0]] or ("?",))[0])))
                    tg = getattr(o.loc, o.loc.depth()) if o.obj == "şekilde" and o.loc.depth() != "act" else None
                    if not fits and want is None and lab is None and isinstance(tg, list) and len(o.blocks) < len(tg):
                        fits = True  # "birinci, sekizinci ve dokuzuncu cümleleri aşağıdaki şekilde"
                    if not fits and not (o.obj_annex and lab and lab[0] == "annex"):
                        break
                    o.blocks.append(i)
                    taken.add(lab)
                    i += 1
            if i < nb and ops:
                # whatever is left belongs to the last operation that can take several
                flex = [o for o in ops if o.obj_plural or o.obj_annex or (op_labels(o) and len(op_labels(o)) > 1)]
                if flex:
                    flex[-1].blocks.extend(range(i, nb))
                    i = nb
            if i < nb and a.kind == "amend":
                self.block_problems.append(f"MADDE {a.no}: {nb - i} quoted block(s) not claimed by any operation")


def block_label(b: Block) -> tuple | None:
    """What a quoted block starts with: ("art", code) | ("fikra", n) | ("bent", x) | ("alt", n) | ("annex",)."""
    for t in b.paras[:2]:
        m = re.match(r"^(?:(EK\s+GEÇİCİ|GEÇİCİ|EK|MÜKERRER)\s+)?MADDE\s+(\d+)(?:\s*/\s*([A-ZÇĞİÖŞÜ]))?\s*[-–—]", t)
        if m:
            k = {"EK GEÇİCİ": 4, "GEÇİCİ": 2, "EK": 1, "MÜKERRER": 3}.get(" ".join((m.group(1) or "").split()), 0)
            return ("art", art_code(k, int(m.group(2)), suffix_code(m.group(3))))
    t = b.paras[0]
    if re.match(r"^\(?[IVX\d]+\)?\s*SAYILI\s", t):
        return ("annex",)
    if m := re.match(r"^\((\d+)\)", t):
        return ("fikra", int(m.group(1)))
    if m := re.match(r"^([a-zçğıöşü])\)", t):
        return ("bent", m.group(1))
    if m := re.match(r"^(\d+)\)", t):
        return ("alt", m.group(1))
    return None


def op_labels(o: Op) -> set | None:
    """Labels of the blocks an operation expects, when it names them."""
    if o.obj == "şekilde":
        lv = o.loc.depth()
        vals = getattr(o.loc, lv) if lv != "act" else None
        if lv in ("fikra", "bent", "alt") and vals:
            return {(lv, v if lv != "alt" else str(v)) for v in vals}
        if lv == "art" and vals:
            return {("art", v) for v in vals}
    if o.obj_label:
        lv = {"madde": "art", "fıkra": "fikra", "bent": "bent", "alt bent": "alt"}.get(o.obj)
        if lv:
            return {(lv, v) for v in o.obj_label}
    return None


OBJ_NAMES = ("ek geçici madde", "geçici madde", "ek madde", "madde", "fıkra", "alt bent", "bent", "cümle", "paragraf",
             "tanım", "bölüm", "satır", "sıra", "tablo", "liste", "cetvel")


def fix_add(o: Op) -> None:
    """For "eklenmiş", a nominative “ibare” is the new wording, not old; an
    annex named as the place is the thing added."""
    if o.verb == "add" and o.old and not o.new:
        o.new, o.old = o.old, []
    if o.verb in ("add", "amend") and o.loc.annex and not (o.obj or o.new or o.old):
        o.obj, o.obj_plural = "annex", True


def parse_arts(run: str) -> list[int] | None:
    toks = re.split(r"(" + SEP + r")", run)
    out = []
    last_kind = 0
    rng = False
    for tk in toks:
        if not tk.strip():
            continue
        if re.fullmatch(SEP, tk):
            rng = "ila" in tk
            continue
        m = ITEM_PARTS.fullmatch(tk.strip())
        if not m:
            return None
        k = kind_of(m.group("k")) if m.group("k") else last_kind
        last_kind = k
        n = int(m.group("n"))
        s = suffix_code(m.group("s").upper() if m.group("s") else None)
        if rng and out:
            pk, pn = divmod(out[-1], 1_000_000)[0], (out[-1] % 1_000_000) // 100
            out.extend(art_code(pk, x) for x in range(pn + 1, n))
            rng = False
        out.append(art_code(k, n, s))
    last = re.split(SEP, run)[-1].strip()
    lm = ITEM_PARTS.fullmatch(last)
    if not (lm and (lm.group("o") or lm.group("s"))):
        return None
    return out


def parse_numlist(s: str) -> list:
    out = []
    for tk in re.split(SEP, s):
        tk = tk.strip()
        if not tk:
            continue
        if tk == "son":
            out.append(-1)
            continue
        m = re.fullmatch(r"\(\s*([a-zçğıöşü])\s*\)", tk)
        if m:
            out.append(m.group(1))
            continue
        v = ordword(re.sub(r"numaralı", "", tk))
        if v is not None:
            out.append(v)
    return out


def parse_parens(s: str) -> list:
    vals = re.findall(r"\(\s*([a-zçğıöşü\d]{1,2})\s*\)", s)
    out = []
    if re.search(r"\bila\b", s) and len(vals) == 2 and all(len(v) == 1 and v in TR_ALPHA for v in vals):
        a, b = TR_ALPHA.index(vals[0]), TR_ALPHA.index(vals[1])
        return list(TR_ALPHA[a:b + 1])
    for v in vals:
        out.append(v)
    return out


def law_files(no: str) -> tuple[str, Path, Path]:
    """A law number in data/bills, or the path of a bill's .htm file (a draft,
    an example): -> (key, text, metadata). The key names the outputs."""
    if str(no).endswith((".htm", ".html")):
        p = Path(no)
        return p.stem.removeprefix("law-"), p, p.with_suffix(".json")
    return str(no), BILLS / f"law-{no}.htm", BILLS / f"law-{no}.json"


def load(no: str) -> Parsed:
    import json

    key, p, mp = law_files(no)
    meta = json.loads(mp.read_text()) if mp.exists() else {}
    paras = law_paragraphs(p)
    law = split_law(paras, key, meta.get("title") or (paras[0] if paras else ""))
    return Parsed(law)


if __name__ == "__main__":
    import sys

    P = load(sys.argv[1])
    for a in P.acts:
        print("ACT", a)
    for o in P.ops:
        print(f"MADDE {o.art} {o.item:7} {o.verb or '?':8} act={o.loc.act} {o.loc.describe():50} "
              f"anchor={o.anchor} where={o.where} old={o.old} new={[x[:30] for x in o.new]} obj={o.obj} blocks={o.blocks}")
    for u in P.unparsed:
        print("UNPARSED", u)
    for b in P.block_problems:
        print("BLOCKS", b)
