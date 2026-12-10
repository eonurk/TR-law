"""Extract cross-references from Turkish legislative text.

Turkish drafting is formulaic, so a grammar gets most references:

    bu Kanunun 12 nci maddesinin birinci fıkrasının (a) bendi
    26/9/2004 tarihli ve 5237 sayılı Türk Ceza Kanununun 53 üncü maddesi
    aynı Kanunun 7, 8 ve 9 uncu maddeleri
    geçici 3 üncü madde / ek 2 nci madde / 6/A maddesi
    Anayasanın 90 ıncı maddesi
    üçüncü fıkrada (same article)

The hard part is scope: which act does "53 üncü maddesi" belong to? The rule
(see `extract`) follows Turkish grammar: an article number belongs to the act
named in the genitive just before it. Whenever that is unclear we skip the
reference. Precision over recall: every skip is counted in the stats.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .parse import art_code, suffix_code

ORD = r"(?:\s*['’]?\s*(?:inci|ıncı|uncu|üncü|nci|ncı|ncu|ncü))"
KW = r"(?<![a-zçğıöşü])(?:ek\s+geçici|ek|geçici|mükerrer)"
ITEM = r"(?:" + KW + r"(?:\s*[-–]\s*|\s+))?\d{1,4}(?:\s*/\s*[a-zçğıöşü](?![a-zçğıöşü]))?" + ORD + r"?"
SEP = r"\s*(?:,|\bve\b|\bile\b|\bila\b|\bveya\b|\byahut\b)\s*"
RUN = re.compile(r"(?<![\d/.])(?P<run>" + ITEM + r"(?:" + SEP + ITEM + r")*)\s+(?P<mw>madde\w*)")
ITEM_PARTS = re.compile(
    r"(?:(?P<k>(?<![a-zçğıöşü])(?:ek\s+geçici|ek|geçici|mükerrer))(?:\s*[-–]\s*|\s+))?(?P<n>\d{1,4})(?:\s*/\s*(?P<s>[a-zçğıöşü])(?![a-zçğıöşü]))?(?P<o>" + ORD + r")?"
)

ORDWORDS = {
    "birinci": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4, "beşinci": 5, "altıncı": 6,
    "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10,
}
TENS = {"on": 10, "yirmi": 20, "otuz": 30}
ORDWORD_RE = r"(?:(?:on|yirmi|otuz)\s*)?(?:birinci|ikinci|üçüncü|dördüncü|beşinci|altıncı|yedinci|sekizinci|dokuzuncu|onuncu|yirminci|otuzuncu)"
FIKRA_TOKEN = r"(?:" + ORDWORD_RE + r"|son|\(\s*\d+\s*\)\s*numaralı|\d+" + ORD + r")"
SUB = re.compile(
    r"^\s+(?P<f>" + FIKRA_TOKEN + r")\s+fıkra\w*"
    r"(?:\s+\(\s*(?P<b>[a-zçğıöşü]{1,2})\s*\)\s*bend\w*"
    r"(?:\s+\(\s*(?P<a>\d+|[a-zçğıöşü]{2})\s*\)\s*(?:numaralı\s+)?alt\s*bend\w*)?)?"
)
SUB_BENT_ONLY = re.compile(r"^\s+\(\s*(?P<b>[a-zçğıöşü]{1,2})\s*\)\s*bend\w*")
REL_FIKRA = re.compile(
    r"(?<![\wçğıöşü])(?P<pre>bu\s+maddenin\s+)?(?P<f>" + ORDWORD_RE + r"|\(\s*\d+\s*\)\s*numaralı)\s+fıkra\w*"
    r"(?:\s+\(\s*(?P<b>[a-zçğıöşü]{1,2})\s*\)\s*bend\w*)?"
)

# Every way a document is named. Matched on lowercased text; the noun may be
# followed by a quoted-title suffix (“… Kanun” un).
GEN_NOUN = re.compile(
    r"(?<![\wçğıöşü])(?P<noun>(?:kanun\s+hükmünde\s+)?kararname\w*|khk\S*|kanun\w*|anayasa\w*|tüzü\w*|içtüzü\w*|"
    r"yönetmeli\w*|sözleşme\w*|tebliğ\w*|protokol\w*|anlaşma\w*|antlaşma\w*|andlaşma\w*|karar\w*|yönerge\w*|"
    r"genelge\w*|statü\w*|şartname\w*|konvansiyon\w*|nizamname\w*|talimatname\w*|mukavele\w*|mukavelename\w*|tarife\w*)(?:\s*\([^()]{1,40}\))?(?:['’][a-zçğıöşü]+)?(?P<qsuf>[”\"]\s*['’]?\s*n?[uüıi]n\b)?"
)
GENITIVE_END = re.compile(r"(?:[ıiuü]n|['’](?:nin|nın|nun|nün|in|ın|un|ün))$")
NOMINATIVE_IN = {"kanun"}  # stems that themselves end in -Vn
OTHER_DOC_NOM = {"yönetmelik", "tüzük", "içtüzük", "kararname", "tebliğ", "yönerge", "genelge", "karar", "sözleşme", "protokol"}
# a genitive whose possessed noun already came ("Kanununun … hükümlerine
# tabi"): a possessive+case word not followed by a postposition
POSS_CASE = re.compile(
    r"(?<![a-zçğıöşü])[a-zçğıöşü]{3,}(?:s?[ıiuü]n(?:a|e|da|de|dan|den|ı|i|u|ü|ın|in|un|ün)|l[ae]r[ıi](?:n(?:a|e|da|de|dan|den|ın|in))?)"
    r"(?![a-zçğıöşü])(?!\s+(?:ilişkin|dair|yönelik|göre|ait|uygun|karşı|kadar|istinaden|dayanılarak|uyarınca|aykırı|tabi\s+olarak))"
)
# a later non-genitive naming that only qualifies the article ("2670 sayılı Kanunla değişik 72 nci maddesi")
QUALIFIER_AFTER = re.compile(r"^\s*(?:ile\s+)?(?:değişik|değiştirilen|değiştirilmiş|eklenen|eklenmiş|ihdas\s+edilen|yeniden\s+düzenlenen|kaldırılan)\b")
ACT_NOUNS = ("kanun", "kararname", "khk", "anayasa", "tüzü")
CONNECT = {"ve", "ile", "ilişkin", "dair", "hakkında", "ait", "için", "olan", "bazı", "veya", "ilgili", "yönelik", "&", "-", "–"}
SAME_WORDS = {"aynı", "anılan", "mezkûr", "mezkur"}
DATE_BEFORE = re.compile(r"(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})\s+tarih(?:li)?\s+ve\s*$")

# glue between two references that keeps the first one's scope
CHAIN_GLUE = re.compile(
    r"^(?:\s|[,;]|\bve\b|\bile\b|\bveya\b|\bya\s+da\b|\bmadde\w*|\bfıkra\w*|\bbent\w*|\bbend\w*|\bhüküm\w*|\bhükm\w*|"
    r"\bbirinci\b|\bikinci\b|\büçüncü\b|\bdördüncü\b|\bson\b|\(\w{1,2}\)|\bnumaralı\b|\balt\b|\bmülga\b|\bdeğişik\b)*$"
)
MULGA_NEAR = re.compile(
    r"(mülga|mülgâ|yürürlükten\s+kaldırılan|kaldırılan|iptal\s+edilen|yapılmadan\s+önceki|değişiklikten\s+önceki|"
    r"değiştirilmeden\s+önceki|önceki\s+hükümleri|yürürlükte\s+bulunan|yürürlükteki)\W{0,3}(\S+\s+){0,8}$"
)
AMENDATORY = re.compile(
    r"(değiştirilmiş|eklenmiş|yürürlükten\s+kaldırılmış|kaldırılmıştır|ilave\s+edilmiş|çıkarılmış|teselsül|"
    r"madde\s+olarak\s+eklen|aşağıdaki\s+şekilde|ibaresi\s+.{0,80}şeklinde|değişiklik\s+yapılmasına|"
    r"ile\s+(?:eklenen|değiştirilen|yeniden\s+düzenlenen|yürürlükten\s+kaldırılan)|"
    r"(?:maddesiyle|maddeleriyle)\s+(?:eklenen|değiştirilen|yeniden\s+düzenlenen|yürürlükten\s+kaldırılan))"
)
SENT_END = re.compile(r"(?<!\bmd)(?<!\b[A-ZÇĞİÖŞÜa-zçğıöşü])[.!?]\s+(?=[A-ZÇĞİÖŞÜ(“\"\d])")
ANAPHOR = re.compile(r"(?:anılan|aynı|söz\s+konusu|mezkûr|mezkur|bahse\s+konu|sözü\s+edilen|adı\s+geçen|yukarıda\s+belirtilen)\s+$")
POSSESSIVE = re.compile(r"^madde(?:si|leri(?!n$))")
MAX_GAP = 100  # chars between a naming and the article number it governs
# "4502 sayılı Kanunun geçici 1 inci maddesi ile … ihdas edilen kadrolar",
# "Anayasanın 120 nci maddesi kapsamında ilan edilen olağanüstü hal": the
# text names something done under the provision, not the provision's rule
HISTORICAL = re.compile(
    r"^[^.;:]{0,40}?\b(?:ile|uyarınca|gereğince|kapsamında|çerçevesinde|göre|istinaden|dayanılarak)\s+(?:\S+\s+){0,4}?"
    r"(?:ihdas\s+edil|ilan\s+edil|kurulmuş|kurulan|tahsis\s+edilmiş|atanmış|devredil|oluşturulmuş|tesis\s+edilmiş|"
    r"yapılmış|verilmiş|alınmış|ödenmiş|çıkarılmış|yürürlüğe\s+konul|tahakkuk\s+ettirilmiş|kazanılmış)"
)

# statute abbreviations used in the texts themselves ("TTK’nın 18 inci maddesi").
# Only unambiguous ones (KVK is both Kurumlar Vergisi and Kişisel Verilerin Korunması)
ABBREV = {
    "TCK": "5237", "TTK": "6102", "TBK": "6098", "TMK": "4721", "HMK": "6100", "CMK": "5271",
    "İİK": "2004", "VUK": "213", "GVK": "193", "KDVK": "3065", "ÖTVK": "4760", "AATUHK": "6183",
    "İYUK": "2577", "DMK": "657",
}
ABBR_RE = re.compile(r"(?<![\wÇĞİÖŞÜçğıöşü])(?P<ab>[A-ZÇĞİÖŞÜ]{2,8})\s*['’](?P<suf>[a-zçğıöşü]+)")
GEN_SUF = {"nin", "nın", "nun", "nün", "in", "ın", "un", "ün"}



# "… maddesi ile [up to ~120 chars] kaldırılan / değiştirilen / eklenen": an
# act does not amend itself, so this "bu Kanun" is the amending law
AMENDING_SELF = re.compile(
    r"[’'”]?\s*(?:ile|ve\s+\d+\s*\w*\s+maddeleri\s+ile)\s+(?:[^.;]{0,120}?\s)?"
    r"(?:kaldırılan|yürürlükten\s+kaldırılan|değiştirilen|eklenen|yeniden\s+düzenlenen|ihdas\s+edilen)\b")

def tr_lower(s: str) -> str:
    """Length-preserving Turkish lowercasing (offsets stay valid)."""
    return s.replace("İ", "i").replace("I", "ı").lower()


def mask_quotes(s: str, open_in: bool) -> tuple[str, bool]:
    """Blank out text inside “...” (inserted/replaced wording that belongs to
    another act), keeping offsets. A quoted act *title* right after
    "N sayılı" is kept. Returns the masked string and whether a quote is still
    open at the end (quotes can span paragraphs)."""
    out = []
    inside = open_in
    keep = False
    for i, ch in enumerate(s):
        if ch == "“":
            keep = bool(re.search(r"sayılı\s*$", s[max(0, i - 12):i]))
            inside = not keep
            out.append(" ")
            continue
        if ch == "”":
            inside = False
            keep = False
            out.append(ch)
            continue
        out.append(" " if inside else ch)
    return "".join(out), inside


def ordword(s: str) -> int | None:
    s = s.strip()
    m = re.match(r"\(\s*(\d+)\s*\)", s)
    if m:
        return int(m.group(1))
    m = re.match(r"(\d+)", s)
    if m:
        return int(m.group(1))
    s = re.sub(r"\s+", "", s)
    if s == "yirminci":
        return 20
    if s == "otuzuncu":
        return 30
    for t, tv in TENS.items():
        if s.startswith(t) and s != "onuncu" and s[len(t):] in ORDWORDS:
            return tv + ORDWORDS[s[len(t):]]
    return ORDWORDS.get(s)


def kind_of(k: str | None) -> int:
    if not k:
        return 0
    k = " ".join(k.split())
    return {"ek": 1, "geçici": 2, "mükerrer": 3, "ek geçici": 4}.get(k, 0)


def act_type_of(noun: str) -> str:
    noun = " ".join(noun.split())
    if noun.startswith("kanun hükmünde") or noun.startswith("khk"):
        return "KHK"
    if noun.startswith("cumhurbaşkanlığı"):
        return "CBK"
    if noun.startswith("kararname"):
        return "KARARNAME"  # CBK or KHK; resolver tries both
    if noun.startswith("anayasa"):
        return "ANAYASA"
    if noun.startswith("tüzü"):
        return "T"
    if not noun.startswith("kanun"):
        return "DOC"
    return "K"


@dataclass
class Ref:
    scope: str  # self | num | title | const | bare | other_doc | blocked | same_unresolved | relative
    act_type: str | None
    act_no: str | None
    act_name: str | None
    codes: list[int]
    act_date: tuple[int, int, int] | None = None  # "26/9/2004 tarihli ve ..."
    carried_kind: list[int] = field(default_factory=list)  # codes whose ek/geçici was inferred
    fikra: int | None = None
    bent: str | None = None
    alt: str | None = None
    start: int = 0
    end: int = 0
    near_mulga: bool = False
    is_list: bool = False
    via: str = ""
    alts: list = field(default_factory=list)
    range_inner: list = field(default_factory=list)  # codes inside "X ila Y", not named
    historical: bool = False  # names something done under the provision


def parse_run(run: str) -> tuple[list[int], list[int], list[int]] | None:
    items = []
    toks = re.split(r"(" + SEP + r")", run)
    range_next = False
    for tk in toks:
        if not tk.strip():
            continue
        if re.fullmatch(SEP, tk):
            range_next = "ila" in tk
            continue
        m = ITEM_PARTS.fullmatch(tk.strip())
        if not m:
            return None
        k = kind_of(m.group("k"))
        n = int(m.group("n"))
        s = suffix_code(m.group("s").upper() if m.group("s") else None)
        if range_next and items:
            pk, pn, _ = items[-1]
            for x in range(pn + 1, n):
                items.append((pk, x, -1))  # -1: filled in by "ila"
            range_next = False
        items.append((k, n, s))
    # "ek 1 ve 2 nci maddeleri": kind carries over to later bare numbers, but
    # that reading is not certain, so those codes are marked
    out, carried, inner = [], [], []
    last_kind = 0
    for i, (k, n, s) in enumerate(items):
        fill = s == -1
        s = max(s, 0)
        if k:
            last_kind = k
            c = art_code(k, n, s)
        else:
            c = art_code(last_kind if i > 0 else 0, n, s)
            if last_kind and i > 0:
                carried.append(c)
        out.append(c)
        if fill:
            inner.append(c)
    return out, carried, inner


def run_is_valid(run: str) -> bool:
    """Last item must carry an ordinal suffix or a /A suffix ("6/A maddesi")."""
    last = re.split(SEP, run)[-1].strip()
    m = ITEM_PARTS.fullmatch(last)
    return bool(m and (m.group("o") or m.group("s")))


@dataclass
class Naming:
    start: int
    end: int
    kind: str  # self | num | title | same | const | bare | other_doc
    act_type: str | None
    no: str | None
    name: str
    date: tuple[int, int, int] | None
    genitive: bool


def namings(masked: str, L: str) -> list[Naming]:
    out = []
    for m in GEN_NOUN.finditer(L):
        noun = m.group("noun")
        whole = L[m.start():m.end()]
        flat = re.sub(r"\s+", "", whole)
        gen = bool(m.group("qsuf")) or (bool(GENITIVE_END.search(flat)) and flat not in NOMINATIVE_IN)
        is_act = noun.startswith(ACT_NOUNS) or "hükmünde" in noun
        pre_o = masked[max(0, m.start() - 300):m.start()]
        words = re.findall(r"\S+", pre_o)
        title_words: list[str] = []
        kind, no, date = None, None, None
        i = len(words) - 1
        nested = 0  # numbered act names inside this title ("… ve 6785 Sayılı İmar Kanununun Bir Maddesinin … Hakkında Kanun")
        while i >= 0:
            w = words[i]
            wl = tr_lower(w).strip(",“”\"")
            if not title_words and w.endswith((",", ";", ":")):
                break  # "Bu Yönetmelik, Kanunun …"
            if wl in OTHER_DOC_NOM:
                break
            if wl in ("bu", "işbu") and (not title_words or w == "bu"):
                kind = "self"
                break
            two = (tr_lower(words[i - 1]) + " " + wl) if i > 0 else ""
            if wl in SAME_WORDS or two in ("söz konusu", "bahse konu", "adı geçen", "sözü edilen", "yukarıda belirtilen"):
                kind = "same"
                break
            if wl == "sayılı" and i > 0 and re.fullmatch(r"\d+", words[i - 1]) and nested:
                nested -= 1
                title_words[:0] = [words[i - 1], w]
                i -= 2
                continue
            if wl == "sayılı" and i > 0 and re.fullmatch(r"\d+", words[i - 1]):
                kind, no = "num", words[i - 1]
                dm = DATE_BEFORE.search(" ".join(words[max(0, i - 6):i - 1]) + " ")
                if dm:
                    date = (int(dm.group(3)), int(dm.group(2)), int(dm.group(1)))
                break
            if (wl.startswith("kararname") and i >= 2 and title_words and GENITIVE_END.search(wl)
                    and tr_lower(words[i - 1]) == "hükmünde" and tr_lower(words[i - 2]) == "kanun"
                    and title_words[0][:1].isupper() and tr_lower(title_words[0]) not in CONNECT):
                # "3234 sayılı Orman … Hakkında Kanun Hükmünde Kararnamenin
                # Değiştirilerek Kabulü Hakkında Kanunun": the decree is part of the title
                title_words[:0] = words[i - 2:i + 1]
                i -= 3
                continue
            if re.match(r"(kanun|kararname|khk|anayasa|tüzü)", wl) and title_words:
                if GENITIVE_END.search(wl) and wl not in NOMINATIVE_IN and title_words[0][:1].isupper() \
                        and tr_lower(title_words[0]) not in CONNECT and i > 1 and any(
                            tr_lower(x) == "sayılı" for x in words[max(0, i - 8):i]):
                    nested += 1  # genitive act name continuing into a capitalised title
                    title_words.insert(0, w)
                    i -= 1
                    continue
                break  # "6183 sayılı Kanun ve İcra ve İflas Kanununun": a title holds one act noun
            if re.match(r"(kanun|kararname|khk)", wl) and not title_words:
                break
            if w[:1].isupper() or w[:1] in "“\"" or wl in CONNECT:
                title_words.insert(0, w.strip("“”\""))
                i -= 1
                continue
            break
        while title_words and tr_lower(title_words[0]) in CONNECT:
            title_words.pop(0)  # "6183 sayılı Kanun ve İcra ve İflas Kanununun" -> "İcra ve İflas"
        name = " ".join(title_words).strip(" ,")
        if not is_act and kind != "self":
            kind = "other_doc"
        elif kind is None:
            if noun.startswith("anayasa"):
                kind = "const"
            elif name[:1].isupper():
                kind = "title"
            else:
                kind = "bare"
        at = act_type_of(noun)
        if at == "KARARNAME" and tr_lower(name).endswith("cumhurbaşkanlığı"):
            at = "CBK"
        out.append(Naming(m.start(), m.end(), kind, at, no, name, date, gen))
    for m in ABBR_RE.finditer(masked):
        ab, gen = m.group("ab"), m.group("suf") in GEN_SUF
        no = ABBREV.get(ab)
        if no:
            out.append(Naming(m.start(), m.end(), "num", "K", no, ab, None, gen))
        elif gen:
            # an abbreviation that owns articles is some document we cannot name
            out.append(Naming(m.start(), m.end(), "other_doc", None, None, ab, None, True))
    for m in re.finditer(r"(?<![a-zçğıöşü])bu\s+madde\w*", L):
        out.append(Naming(m.start(), m.end(), "self", None, None, "", None, False))
    out.sort(key=lambda n: n.start)
    return out


def _scope_of(n: Naming, all_n: list[Naming], carry: dict | None) -> dict:
    if n.kind == "same":
        prev = [x for x in all_n if x.end <= n.start and x.kind in ("num", "title", "const")]
        fam = {"K": {"K"}, "KHK": {"KHK", "KARARNAME"}, "CBK": {"CBK", "KARARNAME"}, "KARARNAME": {"KHK", "CBK", "KARARNAME"}, "T": {"T"}}.get(n.act_type or "")
        if fam and any(x.act_type in fam for x in prev):
            prev = [x for x in prev if x.act_type in fam]
        if prev:
            alts = [(x.act_type, x.no, x.name, x.date) for x in prev[:-1] if x.kind == "num"][-3:]
            return _scope_of(prev[-1], all_n, carry) | {"via_same": True, "alts": alts, "same_start": prev[-1].start}
        if carry:
            return dict(carry) | {"via_same": True}
        return {"scope": "same_unresolved"}
    if n.kind == "self":
        return {"scope": "self", "act_type": n.act_type}
    if n.kind == "num":
        return {"scope": "num", "act_type": n.act_type, "act_no": n.no, "act_name": n.name, "act_date": n.date}
    if n.kind == "const":
        return {"scope": "const", "act_type": "ANAYASA", "act_no": "2709"}
    if n.kind == "title":
        return {"scope": "title", "act_type": n.act_type, "act_name": n.name}
    if n.kind == "bare":
        return {"scope": "bare", "act_type": n.act_type}
    return {"scope": "other_doc"}


def extract(text: str, quote_open: bool = False, carry: dict | None = None):
    """-> (refs, quote_open_after, carry_out)

    Scope rule, applied to each article number at position s:
      * R = previous reference in the same sentence, G = latest genitive
        naming of a document in the same sentence (both before s).
      * R after G: if only list glue lies between ("..., 7 nci maddesi ile
        9 uncu maddesi") the number takes R's scope; if R was this act's own
        article, also this act; otherwise unknown (skipped).
      * G after R (or no R): G's scope, provided G is within MAX_GAP chars
        ("Vergi Usul Kanununun vergi uyuşmazlıklarına ilişkin 379 ila 412 nci
        madde"); "bu Kanunun" further away still means this act.
      * Nothing genitive in the sentence: if another act is named in another
        case ("5510 sayılı Kanuna göre 12 nci madde") the scope is unknown;
        else the scope carried from the previous paragraph of the same fıkra
        ("a) 506 sayılı Kanunun;"), else this act.
    """
    masked, q_after = mask_quotes(text, quote_open)
    L = tr_lower(masked)
    refs: list[Ref] = []
    consumed: list[tuple[int, int]] = []
    ns = namings(masked, L)
    sent_starts = [0] + [m.end() for m in SENT_END.finditer(masked)]

    def sent_start(pos: int) -> int:
        return max(x for x in sent_starts if x <= pos)

    made: list[tuple[int, dict]] = []  # (end, scope) of refs so far

    for m in RUN.finditer(L):
        run = m.group("run")
        if not run_is_valid(run):
            continue
        pr = parse_run(run)
        if not pr:
            continue
        codes, carried, inner = pr
        s = m.start()
        ss = sent_start(s)
        Gg = next((n for n in reversed(ns) if ss <= n.start and n.end <= s and n.genitive), None)
        Sn = next((n for n in reversed(ns) if ss <= n.start and n.end <= s and n.kind == "self"), None)
        G = Gg if (Gg and (s - Gg.end <= MAX_GAP or Gg.kind == "self")) else Sn
        anyN = next((n for n in reversed(ns) if ss <= n.start and n.end <= s), None)
        if G is not None and G is Gg and anyN is not None and anyN.start >= G.end and not anyN.genitive:
            between = L[anyN.end:s]
            if anyN.kind == "self" and CHAIN_GLUE.match(between):
                G = anyN  # "bu madde ve 352 nci madde"
            elif anyN.kind != "self" and not QUALIFIER_AFTER.match(between):
                G = None  # "… Kanunun …, 5510 sayılı Kanun uyarınca 12 nci madde"
        gap = list(L[G.end:s]) if G is not None else []
        if G is not None:
            for n in ns:  # other namings in the gap are not possessed nouns
                if G.end <= n.start < s:
                    lo = max(n.start - G.end - 80, 0)
                    gap[lo:n.end - G.end] = " " * (n.end - G.end - lo)
        if G is not None and G.genitive and "".join(gap).strip(" ’'”") and POSS_CASE.search("".join(gap)):
            G = None  # genitive already taken: "Kanununun … hükümlerine tabi … 936 ncı madde"
        R = next((x for x in reversed(made) if ss <= x[0] <= s), None)
        if ANAPHOR.search(L[max(0, s - 30):s]):
            sc, via = {"scope": "anaphoric"}, "anaphoric"  # "anılan 359 uncu madde": refers back
        elif R and (not G or R[0] >= G.end):
            if CHAIN_GLUE.match(L[R[0]:s]):
                if R[1].get("scope") != "self" and not POSSESSIVE.match(m.group("mw")):
                    # "… Kanunun 8 inci maddesi, 109 uncu maddede" (ours) but also
                    # "… 965 inci maddesinin … ile 967 nci madde hükmü" (theirs):
                    # drafting is too loose to tell, so leave it unresolved
                    sc, via = {"scope": "blocked"}, "chain-nonpossessive"
                else:
                    sc, via = dict(R[1]), "chain"
            elif R[1].get("scope") == "self":
                sc, via = {"scope": "self", "act_type": None}, "after-self"
            else:
                sc, via = {"scope": "blocked"}, "blocked-after-ref"
        elif G:
            sc, via = _scope_of(G, ns, carry), ("direct" if not L[G.end:s].strip(" ’'”") else "sentence")
        elif anyN and anyN.kind != "self":
            sc, via = {"scope": "blocked"}, "blocked-nongenitive"
        elif carry and POSSESSIVE.match(m.group("mw")):
            # list items under "…Kanununun;" are possessive ("24 üncü maddesinin")
            sc, via = dict(carry), "carry"
        elif POSSESSIVE.match(m.group("mw")):
            # "7 nci maddesi" with no owner in sight: the owner was named
            # earlier, outside this sentence ("7 nci maddede" would be ours)
            sc, via = {"scope": "possessive_no_owner"}, "possessive"
        else:
            sc, via = {"scope": "self", "act_type": None}, "default"
        if sc.get("scope") == "self" and AMENDING_SELF.match(L[m.end():m.end() + 160]):
            # "bu Kanunun 53 üncü maddesi ile kaldırılan Mükerrer 86 ncı madde",
            # "Bu Kanunun 34 üncü maddesi ile Harçlar Kanununa … eklenen": an
            # amending law's own transitional text, copied into the act it
            # amended; its "bu Kanun" is the amending law
            sc, via = {"scope": "blocked"}, "amending-self"
        r = Ref(scope=sc.get("scope"), act_type=sc.get("act_type"), act_no=sc.get("act_no"),
                act_name=sc.get("act_name"), act_date=sc.get("act_date"), codes=codes, carried_kind=carried,
                start=s, end=m.end(), is_list=len(codes) > 1, via=via + ("+same" if sc.get("via_same") else ""))
        r.alts = sc.get("alts") or []
        r.range_inner = inner
        r.near_mulga = bool(MULGA_NEAR.search(L[max(0, s - 80):s]))
        if sc.get("same_start") is not None:
            # "mülga 6326 sayılı Petrol Kanununun … ve aynı Kanunun 58 inci
            # maddesine": "aynı" points at the act the text calls repealed
            st0 = sc["same_start"]
            r.near_mulga = r.near_mulga or bool(MULGA_NEAR.search(L[max(0, st0 - 80):st0]))
        r.historical = bool(HISTORICAL.match(L[m.end():m.end() + 160]))
        mw = m.group("mw")
        tail = L[m.end():m.end() + 200]
        if len(codes) == 1 and (mw.endswith("nin") or mw.endswith("nın")):
            if sm := SUB.match(tail):
                r.fikra = None if sm.group("f") == "son" else ordword(sm.group("f"))
                r.bent = sm.group("b")
                r.alt = sm.group("a")
                r.end = m.end() + sm.end()
            elif sm := SUB_BENT_ONLY.match(tail):
                r.bent = sm.group("b")
                r.end = m.end() + sm.end()
        refs.append(r)
        consumed.append((r.start, r.end))
        made.append((r.end, sc))

    # a genitive naming left open at the end of the paragraph carries into
    # the next paragraphs of the same fıkra ("a) 506 sayılı Kanunun;")
    carry_out = carry  # persists through the items of a list ("…Kanununun;")
    if ns:
        last = ns[-1]
        last_ref_end = refs[-1].end if refs else -1
        if last.end > last_ref_end and last.genitive and last.kind in ("num", "title", "const", "same"):
            new = _scope_of(last, ns, carry)
            carry_out = None if new.get("scope") == "same_unresolved" else new

    # relative fıkra refs inside the same article ("üçüncü fıkrada")
    for m in REL_FIKRA.finditer(L):
        if any(a <= m.start() < b for a, b in consumed):
            continue
        pre = L[max(0, m.start() - 40):m.start()]
        if re.search(r"(madde\w*|bend\w*|fıkra\w*|yukarıdaki|önceki|sonraki|aşağıdaki|ilgili)\s*$", pre):
            continue
        if not m.group("pre") and re.search(r"madde\w*\s+(?:" + ORDWORD_RE + r"|\(\s*\d+\s*\)\s*numaralı)(?:\s*,\s*|\s+ve\s+|\s+ile\s+)", pre + " "):
            continue  # "maddesinin birinci ve beşinci fıkraları"
        # possessive "ikinci fıkrası/fıkrasında/fıkraları" points back at
        # something named earlier; only "bu maddenin ikinci fıkrası" is safe
        if not m.group("pre") and re.search(r"fıkras|fıkraları", m.group(0)):
            continue
        if re.search(r"madde\s+\d+[^.()]{0,30}$", pre):
            continue  # "(madde 154, ikinci ve üçüncü fıkra)": another act's article
        if re.match(r"\w*\s*(?:hariç|dahil)?\s*,?\s*madde\s+\d", L[m.end():m.end() + 30]):
            continue  # "(iki, yedi ve sekizinci fıkralar hariç, madde 220)"
        f = ordword(m.group("f"))
        if f is None:
            continue
        refs.append(Ref(scope="relative", act_type=None, act_no=None, act_name=None, codes=[],
                        fikra=f, bent=m.group("b"), start=m.start(), end=m.end()))
    return refs, q_after, carry_out


def is_amendatory(text: str) -> bool:
    return bool(AMENDATORY.search(tr_lower(text)))
