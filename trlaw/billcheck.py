"""Lint a bill against the corpus, and backtest the bill parser.

    python -m trlaw.billcheck backtest            # laws the corpus already contains
    python -m trlaw.billcheck lint 7599           # a law the corpus does not contain yet

**Backtest.** mevzuat.gov.tr marks every change in the consolidated text with
the law and article that made it: "(Değişik: 24/7/2026-7590/5 md.)", or a
footnote "… 7590 sayılı Kanunun 5 inci maddesiyle …". For a law already
merged, each parsed operation should land on an article carrying that law's
mark from the same bill article (precision), and each mark should be
explained by some parsed operation (recall).

**Lint.** For a law (or bill) the corpus does not contain yet, every
operation is checked against the corpus as it stands, which is the text the
bill amends. See `lint` for the checks.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .bill import BILLS, LEVELS, TR_ALPHA, Op, Parsed, block_label, load
from .check import Corpus, tdate
from .parse import ROOT, art_code, code_label
from .refs import tr_lower

OUT = ROOT / "out"
ORD_ART = re.compile(r"(\d+)\s*['’]?\s*(?:inci|ıncı|uncu|üncü|nci|ncı|ncu|ncü)\s+madde(?:si|leri)(?:yle|ile|\s+ile)?")


# --------------------------------------------------------------------------
# text helpers

def norm(t: str) -> str:
    t = unicodedata.normalize("NFC", t)
    for a, b in (("â", "a"), ("î", "i"), ("û", "u"), ("Â", "A"), ("Î", "İ"), ("Û", "U")):
        t = t.replace(a, b)
    t = re.sub(r"[’‘`´']", "'", t)
    t = re.sub(r"[“”\"]", '"', t)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([,.;:)])", r"\1", t)
    t = re.sub(r"\(\s+", "(", t)
    t = re.sub(r"%\s+", "%", t)
    return tr_lower(t).strip()


def count(hay: str, needle: str) -> tuple[int, int]:
    """(whole-word occurrences, raw substring occurrences) of an “ibare”."""
    n, h = norm(needle), norm(hay)
    if not n:
        return 0, 0
    raw = h.count(n)
    pre = r"(?<![a-zçğıöşü0-9])" if re.match(r"[a-zçğıöşü0-9]", n) else ""
    post = r"(?![a-zçğıöşü0-9])" if re.search(r"[a-zçğıöşü0-9]$", n) else ""
    word = len(re.findall(pre + re.escape(n) + post, h))
    return word, raw


SENT = re.compile(r"(?<!\bmd)(?<!\bvb)(?<!\bvs)(?<!\bno)(?<!\bdr)(?<!\bprof)(?<![\s(][a-zçğıöşüA-ZÇĞİÖŞÜ])[.!?](?=\s+[A-ZÇĞİÖŞÜ(“\"\d]|\s*$)")


def sentences(text: str) -> list[str]:
    out, pos = [], 0
    for m in SENT.finditer(text):
        out.append(text[pos:m.end()].strip())
        pos = m.end()
    if text[pos:].strip():
        out.append(text[pos:].strip())
    return out


# --------------------------------------------------------------------------
# the corpus side

@dataclass
class Target:
    aid: str | None
    status: str  # ok | act_unresolved:<why> | name_mismatch | …
    arts: list[dict] = field(default_factory=list)  # the articles named (existing ones)
    codes: list[int] = field(default_factory=list)
    units: list[dict] = field(default_factory=list)  # units at the place named
    missing: list[str] = field(default_factory=list)  # parts of the place that do not exist
    gone: list[str] = field(default_factory=list)  # parts that exist but are repealed/annulled
    scope_text: str = ""  # text the “ibare” must occur in
    scope_kind: str = ""  # which level scope_text covers
    note: str = ""


# words every act title or naming may carry ("… tarihli ve 358 sayılı Kanuna Ek Kanun"):
# sharing only these says nothing about two titles being the same act
GENERIC_STEMS = {"tarih", "sayıl", "numar", "kanun", "madde"}


class Resolver:
    def __init__(self, C: Corpus | None = None):
        self.C = C or Corpus()

    def acts(self, P: Parsed) -> list[tuple[str | None, str]]:
        out = []
        full: dict[tuple[str, str], object] = {}  # the bill's own dated naming of each number
        for r in P.acts:
            if r.no:
                if r.act_type == "DOC":
                    out.append((None, "regulation"))
                    continue
                date_, name = r.date, r.name
                if r.date:
                    full[(r.act_type, r.no)] = r
                elif (r.act_type, r.no) in full:
                    # "1608 sayılı Kanunun" after "11/7/1972 tarihli ve 1608 sayılı …": the same act
                    date_, name = full[(r.act_type, r.no)].date, full[(r.act_type, r.no)].name
                aid, st = self.C.resolve_act(r.act_type, r.no, name, date_)
                if st == "date_mismatch":
                    # numbers repeat across Düstur series: if the cited title matches the act
                    # we have, the bill cites a wrong date; otherwise the act is not in the corpus
                    from .check import stems
                    cands = self.C.by_num.get((r.act_type, r.no), [])
                    mine = stems(name or "") - GENERIC_STEMS
                    if not any(mine & stems(self.C.acts[c]["title"]) for c in cands):
                        st = "not_in_corpus"
                if aid is None and r.act_type == "K" and date_ and st != "not_in_corpus":
                    # amending laws are listed but not consolidated: still name the number
                    aid2, st2 = self.C.resolve_act("K", r.no, None, None)
                    if aid2 and st2 == "ok":
                        d = tdate(self.C.acts[aid2].get("kabul"))
                        if d and d.year == date_[0]:
                            aid, st = aid2, "ok"
                out.append((aid, st))
            else:
                out.append(self.by_title(r.name))
        return out

    def by_title(self, name: str) -> tuple[str | None, str]:
        """An act cited by title alone ("Darülaceze Nizamnamesinin")."""
        from .check import title_key
        words = name.split()
        if words:
            words[-1] = re.sub(r"(?:n[ıiuü]n|[yn]?[ae]|[ıiuü]n)$", "", words[-1])
        k = title_key(" ".join(words))
        hits = [aid for aid, a in self.C.acts.items() if title_key(a["title"]).startswith(k)] if len(k) > 6 else []
        if len(hits) == 1:
            return hits[0], "ok"
        return None, "ambiguous" if hits else "title_unknown"

    # -- structure of one article
    @staticmethod
    def fikra_numbers(art: dict) -> list[int]:
        return sorted({u["fikra"] for u in art["units"] if isinstance(u["fikra"], int)})

    def place(self, aid: str, o: Op) -> Target:
        C = self.C
        act = C.acts[aid]
        t = Target(aid, "ok")
        loc = o.loc
        if not loc.art:
            t.scope_kind = "act"
            return t
        arts = []
        for c in loc.art:
            a = C.arts[aid].get(c)
            if a is None:
                t.missing.append(code_label(c))
            else:
                arts.append(a)
                if a["status"] in ("mulga", "iptal"):
                    t.gone.append(f'{code_label(c)} ({a["status"]})')
        t.arts, t.codes = arts, list(loc.art)
        if not arts:
            return t
        units = [u for a in arts for u in a["units"]]
        scope = "article"
        if loc.fikra:
            sel = []
            for a in arts:
                nums = self.fikra_numbers(a)
                for f in loc.fikra:
                    f2 = nums[-1] if (f == -1 and nums) else f
                    us = [u for u in a["units"] if u["fikra"] == f2]
                    if not us:
                        t.missing.append(f"{a['label']} fıkra {f}")
                    elif all(u["status"] in ("mulga", "iptal") for u in us):
                        t.gone.append(f"{a['label']} fıkra {f2} ({us[0]['status']})")
                    sel.extend(us)
            units, scope = sel, "fikra"
        if loc.bent:
            sel = []
            for b in loc.bent:
                us = [u for u in units if u["bent"] == b]
                if not us and b.isdigit():
                    us = [u for u in units if str(u["alt"]) == b]
                if not us and b.isdigit():
                    # "1. … 2. …" items that the corpus parse reads as fıkras
                    us = [u for a in arts for u in a["units"] if re.match(rf"^\(?{b}\s*[.)]\s", u["text"])]
                if not us:
                    t.missing.append(f"bent ({b})")
                elif all(u["status"] in ("mulga", "iptal") for u in us):
                    t.gone.append(f"bent ({b}) ({us[0]['status']})")
                sel.extend(us)
            units, scope = sel, "bent"
        if loc.alt:
            sel = []
            for x in loc.alt:
                us = [u for u in units if str(u["alt"]) == str(x)]
                if not us:
                    t.missing.append(f"alt bent ({x})")
                sel.extend(us)
            units, scope = sel, "alt"
        if loc.term:
            sel = []
            for x in loc.term:
                us = [u for u in units if norm(u["text"]).startswith(norm(x))]
                if not us:
                    us = [u for u in units if norm(x) + ":" in norm(u["text"])[:len(x) + 20]]
                if not us:
                    t.missing.append(f"tanım “{x}”")
                sel.extend(us)
            units, scope = sel, "term"
        t.units = units
        text = " ".join(u["text"] for u in units if u["status"] not in ("mulga", "iptal"))
        if loc.para and units:
            paras = [u for u in units if u["bent"] is None and u["alt"] is None] or units
            sel = []
            for p in loc.para:
                i = (len(paras) if p == -1 else p) - 1
                if 0 <= i < len(paras):
                    sel.append(paras[i])
                else:
                    t.note = f"paragraf {p} of {len(paras)}"
            if sel:
                text = " ".join(u["text"] for u in sel)
                scope = "para"
        if loc.cumle and text:
            base = text
            if scope in ("fikra", "article") and any(u["bent"] for u in units):
                # sentences of a fıkra are those of its own text, not of its bents
                base = " ".join(u["text"] for u in units if u["bent"] is None and u["alt"] is None) or text
            ss = sentences(base)
            sel = []
            for c in loc.cumle:
                i = (len(ss) if c == -1 else c) - 1
                if 0 <= i < len(ss):
                    sel.append(ss[i])
                else:
                    t.note = f"cümle {c} of {len(ss)}"
            if sel:
                text = " ".join(sel)
                scope = "cumle"
        t.scope_text, t.scope_kind = text, scope
        return t


# --------------------------------------------------------------------------
# backtest

def traces(C: Corpus, law_no: str) -> dict[tuple[str, int], set[int]]:
    """(act, article code) -> bill articles of `law_no` that left a mark there."""
    out: dict[tuple[str, int], set[int]] = defaultdict(set)
    for aid, act in C.acts.items():
        fns = act["footnotes"]
        for art in act["articles"]:
            marks = list(art.get("annotations") or [])
            for u in art["units"]:
                marks.extend(u["annotations"])
                for fid in u["footnotes"]:
                    fn = fns.get(str(fid))
                    if fn and fn.get("law_no") == law_no:
                        m = ORD_ART.search(fn["text"][fn["text"].find(law_no):])
                        out[(aid, art["code"])].add(int(m.group(1)) if m else -1)
            for an in marks:
                if an.get("law_no") == law_no:
                    m = re.match(r"\s*(\d+)", an.get("art") or "")
                    out[(aid, art["code"])].add(int(m.group(1)) if m else -1)
    return out


def new_codes(P: Parsed, o: Op, aid: str | None, C: Corpus) -> list[int]:
    """Codes of the articles an "add" operation creates."""
    if o.obj not in ("madde", "ek madde", "geçici madde", "ek geçici madde") and not (o.obj_label and o.obj == "madde"):
        return []
    a = next(x for x in P.law.articles if x.no == o.art)
    out = []
    for bi in o.blocks:
        lab = block_label(a.blocks[bi])
        if lab and lab[0] == "art":
            out.append(lab[1])
    if not out and o.obj_label:
        out = list(o.obj_label)
    return out


def applied_evidence(C: Corpus, P: Parsed, o: Op, aid: str, codes: list[int]) -> str | None:
    """For an operation the editors left no mark for: is its effect visible in
    today's text of the target? New wording present, struck wording gone, the
    new block's opening words present, or the target repealed."""
    arts = [C.arts[aid][c] for c in codes if c in C.arts[aid]]
    if not arts:
        return None
    text = " ".join(u["text"] for a in arts for u in a["units"] if u["status"] in ("in_force", "processed"))
    if o.new:
        if all(count(text, x)[1] for x in o.new):
            return "new wording present"
        return None
    if o.verb == "strike" and o.old:
        return "struck wording gone" if not any(count(text, x)[1] for x in o.old) else None
    if o.verb == "repeal":
        return "repealed" if all(a["status"] in ("mulga", "iptal") for a in arts) or o.loc.depth() != "art" else None
    ba = next(x for x in P.law.articles if x.no == o.art)
    for bi in o.blocks:
        for para in ba.blocks[bi].paras:
            t = re.sub(r"^(?:(?:EK\s+GEÇİCİ|GEÇİCİ|EK)\s+)?MADDE\s+\d+(?:/[A-ZÇĞİÖŞÜ])?\s*[-–—]\s*", "", para)
            t = re.sub(r"^\(\d+\)\s*|^[a-zçğıöşü]\)\s*|^\d+\)\s*", "", t)
            words = t.split()
            if len(words) >= 6:
                probe = " ".join(words[:8])
                return "new text present" if count(text, probe)[1] else None
    return None


def backtest(laws: list[str] | None = None) -> dict:
    R = Resolver()
    C = R.C
    if laws is None:
        laws = []
        for f in sorted(BILLS.glob("law-*.htm")):
            no = f.stem.split("-")[1]
            if no.isdigit() and int(no) >= 7560:
                laws.append(no)
    rows = []
    tot = Counter()
    for no in laws:
        tr = traces(C, no)
        if not tr:
            continue
        P = load(no)
        acts = R.acts(P)
        explained: set[tuple[str, int, int]] = set()
        st = Counter()
        for o in P.ops:
            aid, ast = acts[o.loc.act]
            st["ops"] += 1
            if aid is None:
                st["act_unresolved"] += 1
                st["act_unresolved:" + ast] += 1
                rows.append({"law": no, "art": o.art, "item": o.item, "verdict": "act_unresolved", "why": ast,
                             "act": P.acts[o.loc.act].text})
                continue
            if o.loc.section or (o.loc.annex and not o.loc.art):
                st["out_of_model"] += 1  # section titles, annexes, tariffs
                continue
            codes = list(o.loc.art or [])
            if o.verb == "add":
                codes = new_codes(P, o, aid, C) or codes
            if not codes:
                st["no_article"] += 1
                rows.append({"law": no, "art": o.art, "item": o.item, "verdict": "no_article", "act": aid,
                             "place": o.loc.describe(), "clause": o.clause[:200]})
                continue
            hit = [c for c in codes if o.art in tr.get((aid, c), set()) or -1 in tr.get((aid, c), set())]
            any_law = [c for c in codes if tr.get((aid, c))]
            for c in codes:
                explained.add((aid, c, o.art))
            if hit:
                st["traced"] += 1
            elif any_law:
                st["traced_other_article"] += 1
                rows.append({"law": no, "art": o.art, "item": o.item, "verdict": "traced_other_article", "act": aid,
                             "place": o.loc.describe(), "marks": {code_label(c): sorted(tr[(aid, c)]) for c in any_law}})
            else:
                st["untraced"] += 1
                ev = applied_evidence(C, P, o, aid, codes)
                st["untraced_applied" if ev else "untraced_unverified"] += 1
                rows.append({"law": no, "art": o.art, "item": o.item, "verdict": "untraced", "applied": ev, "act": aid,
                             "verb": o.verb, "place": o.loc.describe(), "codes": [code_label(c) for c in codes],
                             "clause": o.clause[:240]})
        for (aid, code), arts in tr.items():
            for a in arts:
                st["marks"] += 1
                if (aid, code, a) in explained or (a == -1 and any((aid, code, x) in explained for x in range(1, 200))):
                    st["marks_explained"] += 1
                else:
                    rows.append({"law": no, "verdict": "mark_unexplained", "act": aid, "article": code_label(code),
                                 "bill_art": a})
        tot.update(st)
        print(f"{no}: {dict(st)}")
    judged = max(1, tot["traced"] + tot["traced_other_article"] + tot["untraced"])
    res = {"laws": laws, "totals": dict(tot),
           "precision": round(tot["traced"] / judged, 4),
           "confirmed": round((tot["traced"] + tot["untraced_applied"]) / judged, 4),
           "recall": round(tot["marks_explained"] / max(1, tot["marks"]), 4), "rows": rows}
    OUT.mkdir(exist_ok=True)
    (OUT / "bill_backtest.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, ensure_ascii=False, indent=1))
    return res



# --------------------------------------------------------------------------
# the state after the bill, for the articles it touches
#
# An article is a list of fıkras and a fıkra a list of bents, both by
# position: inserting a fıkra after the thirteenth makes the old fourteenth
# the fifteenth ("teselsül"). Repealing keeps the place (Turkish practice: a
# repealed fıkra keeps its number). `trlaw.billlean` encodes the same model in
# Lean and recomputes it in the kernel.

ST = {"in_force": "resolves", "processed": "resolves", "mulga": "repealed", "iptal": "annulled"}


SPECIALS = {"ç": ("c", "d"), "ğ": ("g", "h"), "ı": ("h", "i"), "ö": ("o", "p"), "ş": ("s", "t"), "ü": ("u", "v")}


def alphabet(letters) -> str:
    """The letter sequence a fıkra's bents follow. Older acts skip ç, ğ, ı, ö,
    ş, ü (a b c d …); newer ones use the full Turkish alphabet; some mix. A
    special letter is in the scheme if it occurs, out if both its neighbours
    occur without it; the rest follow the majority of that evidence (default:
    full alphabet, as in current drafting)."""
    s = set(letters)
    use, skip = set(), set()
    for ch, (lo, hi) in SPECIALS.items():
        if ch in s:
            use.add(ch)
        elif lo in s and hi in s:
            skip.add(ch)
    drop = skip | ({ch for ch in SPECIALS if ch not in use} if len(skip) > len(use) else set())
    return "".join(c for c in TR_ALPHA if c not in drop)


@dataclass
class PF:  # a fıkra
    orig: int | None  # its number before the bill; None if the bill adds it
    st: str  # resolves | repealed | annulled
    bents: list[list] = field(default_factory=list)  # [letter (None: next in sequence), st]

    def letters(self) -> list[str]:
        alpha = alphabet([x[0] for x in self.bents if x[0]])
        out, prev = [], None
        for x in self.bents:
            if x[0]:
                cur = x[0]
            elif prev is None:
                cur = alpha[0]
            else:
                i = alpha.find(prev)
                cur = alpha[i + 1] if 0 <= i < len(alpha) - 1 else "?"
            out.append(cur)
            prev = cur
        return out

    def bent_pos(self, letter: str) -> int | None:
        ls = self.letters()
        return ls.index(letter) if letter in ls else None


@dataclass
class PA:  # an article
    code: int
    st: str
    fikras: list[PF]
    new: bool = False  # the bill adds or rewrites it


def pre_article(art: dict) -> PA:
    """The corpus article as positional fıkras/bents."""
    fk: dict[int, PF] = {}
    order: list[int] = []
    for u in art["units"]:
        f = u["fikra"]
        if not isinstance(f, int):
            continue
        if f not in fk:
            fk[f] = PF(f, ST.get(u["status"], "resolves"), [])
            order.append(f)
        elif u["status"] == "in_force":
            fk[f].st = "resolves"
        b = u["bent"]
        if b and len(b) == 1 and b in TR_ALPHA and u["alt"] is None:
            if not any(x[0] == b for x in fk[f].bents):
                fk[f].bents.append([b, ST.get(u["status"], "resolves")])
    fikras = []
    for f in sorted(order):
        # keep numbering positional: fill gaps the editors left out (merged fıkras)
        while len(fikras) + 1 < f:
            fikras.append(PF(len(fikras) + 1, "repealed", []))
        fikras.append(fk[f])
    return PA(art["code"], ST.get(art["status"], "resolves"), fikras)


def parse_block(paras: list[str]) -> list[PF]:
    """New text -> fıkras with bents. "(n)" or unnumbered paragraphs are
    fıkras, "a)" bents, "1)" items of a bent."""
    out: list[PF] = []
    for t in paras:
        t = re.sub(r"^(?:(?:EK\s+GEÇİCİ|GEÇİCİ|EK|MÜKERRER)\s+)?MADDE\s+\d+(?:\s*/\s*[A-ZÇĞİÖŞÜ])?\s*[-–—]\s*", "", t)
        if not t:
            continue
        if re.match(r"^[a-zçğıöşü]\)\s", t) and out:
            out[-1].bents.append([None, "resolves"])
            continue
        if re.match(r"^\d+\)\s|^\([a-zçğıöşü]{2}\)\s|^[a-zçğıöşü]{2}\)\s", t) and out:
            continue
        if not re.match(r"^\(\d+\)", t) and out and len(t) < 120 and t.rstrip().endswith(":") is False and not out[-1].bents \
                and re.match(r"^[A-ZÇĞİÖŞÜ][^.]{0,100}$", t) and len(paras) > 1 and t is paras[0]:
            continue  # an article title line
        out.append(PF(None, "resolves", []))
    return out


def is_title_line(t: str, nxt: str | None) -> bool:
    return bool(nxt and re.match(r"^(?:(?:EK\s+GEÇİCİ|GEÇİCİ|EK|MÜKERRER)\s+)?MADDE\s+\d", nxt) and not re.match(r"^\(?\d", t))


def pos_lookup(a: "PA | None", fk: int, b: int) -> str:
    """The verdict at a position; the same function as `Art.lookup` in
    lean/TRLaw/BillKernel.lean (an absent article is missing)."""
    if a is None:
        return "missing"
    if fk == 0 or a.st != "resolves":
        return a.st
    if not (1 <= fk <= len(a.fikras)):
        return "missing"
    f = a.fikras[fk - 1]
    if b == 0 or f.st != "resolves":
        return f.st
    return f.bents[b - 1][1] if 1 <= b <= len(f.bents) else "missing"


def op_claims(pp: "Post", aid: str, o: Op, codes_new: list[int]) -> list[dict]:
    """What an operation takes for granted about the act before the bill, as
    positional claims: its targets, its anchors, and that new numbers are free."""
    out: list[dict] = []
    loc = o.loc

    def add(code: int, fk: int, b: int, what: str):
        out.append({"act": aid, "code": code, "fk": fk, "bent": b, "what": what,
                    "verdict": pos_lookup(pp.get(aid, code), fk, b)})

    for c in codes_new:
        add(c, 0, 0, "new number")
    ints = loc.fikra if loc.fikra and all(isinstance(x, int) for x in loc.fikra) else None
    letters = [x for x in (loc.bent or []) if isinstance(x, str) and len(x) == 1]
    for code in loc.art or []:
        if not ints:
            add(code, 0, 0, "target")
            continue
        for f in ints:
            if letters:
                for b in letters:
                    add(code, *pp.locate(aid, code, f, b), "target")
            else:
                add(code, pp.locate(aid, code, f)[0], 0, "target")
    if o.anchor and loc.art:
        lv, val = o.anchor
        if lv == "art":
            for c in val:
                add(c, 0, 0, "anchor")
        elif lv == "fikra":
            for f in val:
                if isinstance(f, int):
                    add(loc.art[0], pp.locate(aid, loc.art[0], f)[0], 0, "anchor")
        elif lv == "bent" and ints:
            for b in val:
                if isinstance(b, str) and len(b) == 1:
                    add(loc.art[0], *pp.locate(aid, loc.art[0], ints[0], b), "anchor")
    elif o.anchor and o.anchor[0] == "art":
        for c in o.anchor[1]:
            add(c, 0, 0, "anchor")
    return out


class Post:
    def __init__(self, R: Resolver):
        self.R = R
        self.arts: dict[tuple[str, int], PA] = {}
        self.log: list[str] = []

    def get(self, aid: str, code: int) -> PA | None:
        k = (aid, code)
        if k not in self.arts:
            a = self.R.C.arts[aid].get(code)
            if a is None:
                return None
            self.arts[k] = pre_article(a)
        return self.arts[k]

    def locate(self, aid: str, code: int, fikra: int | None = None, bent: str | None = None) -> tuple[int, int]:
        """A place as positions (1-based; 0 = the level above): fıkras are numbered
        by position, bents by their letters in the fıkra's own scheme. A letter the
        fıkra lacks is placed one past its last bent, where it looks up as missing."""
        a = self.get(aid, code)
        if a is None or fikra is None:
            return 0, 0
        fk = len(a.fikras) if fikra == -1 else fikra
        if bent is None:
            return fk, 0
        if 1 <= fk <= len(a.fikras):
            f = a.fikras[fk - 1]
            i = f.bent_pos(bent)
            return fk, (i + 1 if i is not None else len(f.bents) + 1)
        return fk, 1

    def lookup(self, aid: str, code: int, fikra: int | None = None, bent: str | None = None) -> str:
        fk, b = self.locate(aid, code, fikra, bent)
        return pos_lookup(self.get(aid, code), fk, b)

    @staticmethod
    def fpos(a: PA, orig: int) -> int | None:
        for i, f in enumerate(a.fikras):
            if f.orig == orig:
                return i
        return None

    def apply(self, aid: str, o: Op, blocks: list[list[str]], codes_new: list[int]) -> list[tuple]:
        """Apply one operation; returns the structural steps taken (for Lean)."""
        loc, steps = o.loc, []
        depth = loc.depth()
        if loc.section or (loc.annex and not loc.art):
            return steps
        if o.verb == "add" and codes_new:
            for c, paras in zip(codes_new, blocks or [[]] * len(codes_new)):
                fk = parse_block(paras)
                self.arts[(aid, c)] = PA(c, "resolves", fk, new=True)
                steps.append(("addArt", c, [len(f.bents) for f in fk]))
            return steps
        if not loc.art:
            return steps
        for ci, code in enumerate(loc.art):
            a = self.get(aid, code)
            if a is None:
                continue
            fl = loc.fikra if (depth != "art" and loc.fikra and all(isinstance(x, int) for x in loc.fikra)) else None
            if o.verb == "renumber":
                # letters only: fıkras and articles are positional already
                for fno in (fl or ([f.orig for f in a.fikras] if o.rest == "bent" else [])):
                    p = self.fpos(a, fno)
                    if p is None:
                        continue
                    f = a.fikras[p]
                    if o.relabel and o.relabel[0] == "bent" and loc.bent:
                        for old, new in zip(loc.bent, o.relabel[1]):
                            for x in f.bents:
                                if x[0] == old:  # "mevcut": the letter before the bill
                                    x[0] = new
                                    break
                    elif o.rest == "bent":
                        first_new = next((j for j, x in enumerate(f.bents) if x[0] is None), None)
                        if first_new is not None:
                            for x in f.bents[first_new:]:
                                x[0] = None
                continue
            if depth == "art" and not o.obj:
                if o.verb == "repeal":
                    a.st = "repealed"
                    steps.append(("repealArt", code))
                elif o.verb in ("amend", "strike", "add"):
                    steps.append(("touchArt", code))
                continue
            if depth == "art" and o.obj == "şekilde":
                paras = blocks[ci] if ci < len(blocks) else (blocks[0] if blocks else [])
                fk = parse_block(paras)
                a.fikras, a.st, a.new = fk, "resolves", True
                steps.append(("replaceArt", code, [len(f.bents) for f in fk]))
                continue
            if depth == "art" and o.obj in ("fıkra",):
                fk = [f for b in blocks for f in parse_block(b)]
                if o.where == "start":
                    pos = 0
                elif o.anchor and o.anchor[0] == "fikra" and o.anchor[1]:
                    an = o.anchor[1][-1]
                    p = self.fpos(a, len(a.fikras) if an == -1 else an)
                    pos = (p + 1) if p is not None else len(a.fikras)
                    if o.where == "before" and p is not None:
                        pos = p
                else:
                    pos = len(a.fikras)
                a.fikras[pos:pos] = fk
                steps.append(("addFikras", code, pos, [len(f.bents) for f in fk]))
                continue
            if not fl:
                steps.append(("touchArt", code))
                continue
            for fi, fno in enumerate(fl):
                p = self.fpos(a, len([x for x in a.fikras if x.orig is not None]) if fno == -1 else fno)
                if p is None:
                    continue
                f = a.fikras[p]
                if depth == "fikra" and not o.obj and o.verb == "repeal":
                    f.st = "repealed"
                    steps.append(("repealFikra", code, p + 1))
                elif depth == "fikra" and o.obj == "şekilde" or (depth == "fikra" and o.verb == "reenact"):
                    paras = blocks[fi] if fi < len(blocks) else (blocks[0] if blocks else [])
                    nf = parse_block(paras)
                    f.st = "resolves"
                    f.bents = nf[0].bents if nf else []
                    steps.append(("replaceFikra", code, p + 1, len(f.bents)))
                elif depth == "fikra" and o.obj == "bent":
                    nb = sum(len([t for t in b if re.match(r"^[a-zçğıöşü]\)\s", t)]) or 1 for b in blocks)
                    if o.anchor and o.anchor[0] == "bent" and o.anchor[1]:
                        letters = f.letters()
                        an = o.anchor[1][-1]
                        bp = (letters.index(an) + 1) if an in letters else len(f.bents)
                        if o.where == "before" and an in letters:
                            bp -= 1
                    else:
                        bp = len(f.bents)
                    f.bents[bp:bp] = [[None, "resolves"] for _ in range(nb)]
                    steps.append(("addBents", code, p + 1, bp, nb))
                elif depth == "bent" and loc.bent and not o.obj and o.verb == "repeal":
                    for b in loc.bent:
                        j = f.bent_pos(b)
                        if j is not None:
                            f.bents[j][1] = "repealed"
                            steps.append(("repealBent", code, p + 1, j + 1))
                else:
                    steps.append(("touchFikra", code, p + 1))
        return steps


# --------------------------------------------------------------------------
# lint

SEV = {"error": 0, "warning": 1, "info": 2}


def lint(no: str, R: Resolver | None = None, write: bool = True) -> dict:
    from .check import OUTDATED_RE
    from .refs import extract

    R = R or Resolver()
    C = R.C
    P = load(no)
    no = P.law.no  # a path becomes its key
    acts = R.acts(P)
    findings: list[dict] = []
    stats = Counter()

    def F(kind: str, sev: str, o: Op | None, msg: str, **kw):
        row = {"kind": kind, "severity": sev, "message": msg}
        if o is not None:
            aid = acts[o.loc.act][0] if o.loc.act is not None else None
            row.update({"bill_article": o.art, "item": o.item, "verb": o.verb, "act": aid,
                        "act_title": C.acts[aid]["title"] if aid else P.acts[o.loc.act].text,
                        "place": o.loc.describe(), "clause": o.clause})
        row.update(kw)
        findings.append(row)

    for b in P.block_problems:
        F("parse_blocks", "info", None, b)
    # 1. the acts the bill names
    for i, (aid, st) in enumerate(acts):
        r = P.acts[i]
        if aid is None:
            sev = "info" if st in ("regulation", "not_downloaded", "not_in_corpus") else "error"
            F("act_unresolved", sev, None, f"{r.text}: {st}", cited=r.text)
        elif st == "name_mismatch":
            F("act_name_mismatch", "warning", None, f"{r.text}: number {r.no} is {C.acts[aid]['title']}", cited=r.text, act=aid)

    post = Post(R)
    art_by_no = {a.no: a for a in P.law.articles}
    ops_steps: list[dict] = []
    renumbered: set[tuple] = set()
    for o in P.ops:
        aid = acts[o.loc.act][0]
        if aid and o.verb == "renumber":
            renumbered.add((aid, tuple(o.loc.art or ()), tuple(o.loc.fikra or ())))
    touched: dict[tuple, list[Op]] = defaultdict(list)
    structural: dict[tuple, set[int]] = defaultdict(set)  # (act, code) -> bill articles that changed its structure
    pp = Post(R)  # the acts as they stand before the bill, never applied to
    pre_claims: list[dict] = []

    for oi, o in enumerate(P.ops):
        aid, ast = acts[o.loc.act]
        stats["ops"] += 1
        if aid is None:
            stats["ops_act_unresolved"] += 1
            continue
        if o.loc.section or (o.loc.annex and not o.loc.art):
            stats["ops_out_of_model"] += 1
            continue
        act = C.acts[aid]
        ba = art_by_no[o.art]
        blocks = [ba.blocks[i].paras for i in o.blocks]
        t = R.place(aid, o)
        codes_new = new_codes(P, o, aid, C) if o.verb == "add" else []
        # -- the place must exist
        if t.missing:
            sev = "error"
            F("target_missing", sev, o, f"{', '.join(t.missing)} not in {aid}", missing=t.missing)
        flags = set(o.loc.flags.values())
        if t.gone:
            if o.verb == "repeal":
                F("already_repealed", "error", o, f"{', '.join(t.gone)}: already gone before this bill", gone=t.gone)
            elif o.verb == "reenact":
                stats["reenact_ok"] += 1
            elif not (flags & {"mülga", "iptal edilen"}):
                F("target_repealed", "error", o, f"{', '.join(t.gone)}: the bill amends text that is no longer in force",
                  gone=t.gone)
        elif o.verb == "reenact" and not t.missing and t.arts:
            F("reenact_in_force", "warning", o, "“yeniden düzenlenmiş” but the place is in force in the corpus")
        if flags & {"mülga", "iptal edilen"} and not t.gone and not t.missing and t.arts and o.verb != "reenact":
            F("mulga_claim_mismatch", "warning", o, "the bill calls the place repealed/annulled; the corpus has it in force")
        if t.note:
            F("sentence_out_of_range", "warning", o, f"{t.note} in the corpus text", note=t.note)
        # -- quoted wording that must be there
        for x in o.old:
            w, raw = count(t.scope_text, x)
            stats["ibare_checked"] += 1
            if w == 0 and raw == 0:
                wide = " ".join(u["text"] for a in t.arts for u in a["units"] if u["status"] == "in_force")
                w2, raw2 = count(wide, x)
                if w2 or raw2:
                    where = [f'fıkra {u["fikra"]}' + (f' ({u["bent"]})' if u["bent"] else "")
                             for a in t.arts for u in a["units"] if count(u["text"], x)[1]]
                    F("ibare_elsewhere", "warning", o, f"“{x}” is not in {t.scope_kind} but occurs in {', '.join(where[:4])}",
                      ibare=x, found_in=where)
                elif t.scope_text or t.arts:
                    F("ibare_not_found", "error", o, f"“{x}” does not occur in the place named", ibare=x,
                      scope=t.scope_kind, scope_text=t.scope_text[:600])
            elif w == 0:
                F("ibare_inside_word", "info", o, f"“{x}” occurs only inside longer words ({raw}×)", ibare=x)
            elif not o.plural and w > 1:
                F("ibare_ambiguous", "warning", o, f"“{x}” occurs {w} times in the {t.scope_kind}; “ibaresi” changes one",
                  ibare=x, occurrences=w)
            elif o.plural and w == 1 and len(o.old) == 1:
                F("ibare_plural_single", "info", o, f"“{x}” ibareleri, but it occurs once", ibare=x)
        # -- anchors ("… sonra gelmek üzere")
        if o.anchor:
            lv, val = o.anchor
            if lv == "ibare":
                w, raw = count(t.scope_text, val)
                if not (w or raw):
                    F("anchor_missing", "error", o, f"anchor “{val}” not in the place named", anchor=val)
            elif lv == "art":
                for c in val:
                    if c not in C.arts[aid]:
                        F("anchor_missing", "error", o, f"anchor {code_label(c)} not in {aid}", anchor=code_label(c))
            elif lv == "fikra" and t.arts:
                nums = R.fikra_numbers(t.arts[0])
                for f in val:
                    if f != -1 and f not in nums:
                        F("anchor_missing", "error", o, f"anchor fıkra {f} not in {t.arts[0]['label']} (has {len(nums)})",
                          anchor=f"fıkra {f}")
            elif lv == "bent":
                letters = {u["bent"] for u in t.units}
                for b in val:
                    if b not in letters:
                        F("anchor_missing", "error", o, f"anchor bent ({b}) not in the place named", anchor=f"({b})")
        # -- numbers of added articles
        if codes_new:
            kind_obj = {"geçici madde": 2, "ek madde": 1, "ek geçici madde": 4, "madde": 0}.get(o.obj)
            # numbers as they stand when this operation applies: the corpus plus
            # what earlier operations of the bill (and earlier codes here) added
            have = {c2: a2 for (a1, c2), a2 in post.arts.items() if a1 == aid and a2.new}
            for c in codes_new:
                k = c // 1_000_000
                ex = C.arts[aid].get(c)
                if ex is None and c in have:
                    F("added_number_taken", "error", o, f"{code_label(c)} is also added by an earlier article of this bill",
                      new=code_label(c), existing_status="added_by_bill")
                if kind_obj is not None and kind_obj != k and not (o.obj == "madde" and k == 0):
                    F("added_kind_mismatch", "error", o, f"adds “{o.obj}” but the text is headed {code_label(c)}",
                      new=code_label(c))
                if ex is not None:
                    sev = "error" if ex["status"] == "in_force" else "warning"
                    F("added_number_taken", sev, o, f"{code_label(c)} already exists in {aid} ({ex['status']})",
                      new=code_label(c), existing_status=ex["status"])
                nums = sorted({a["num"] for a in act["articles"] if a["kind"] == k}
                              | {(c2 % 1_000_000) // 100 for c2 in have if c2 // 1_000_000 == k and c2 % 100 == 0})
                if o.anchor and o.anchor[0] == "art":
                    an = o.anchor[1][-1]
                    if c // 100 != an // 100 or (c % 100) == 0:
                        if not (c % 100 == 0 and k != 0):
                            F("added_number_unexpected", "warning", o,
                              f"added after {code_label(an)} but headed {code_label(c)}", new=code_label(c))
                elif c % 100 == 0 and nums and (c % 1_000_000) // 100 > nums[-1] + 1:
                    F("added_number_gap", "warning", o,
                      f"{code_label(c)} leaves a gap: the last {code_label(k * 1_000_000)[:-2]} is {nums[-1]}",
                      new=code_label(c), last=nums[-1])
                have[c] = None
        # -- letters of added bents
        if o.verb == "add" and o.obj == "bent" and t.units is not None and blocks:
            letters = [u["bent"] for u in t.units if u["bent"] and len(u["bent"]) == 1]
            letters = list(dict.fromkeys(letters))
            news = [re.match(r"^([a-zçğıöşü])\)", p).group(1) for b in blocks for p in b if re.match(r"^[a-zçğıöşü]\)\s", p)]
            if news:
                def after(x: str) -> set[str]:
                    # the next letter in the fıkra's own scheme, or in the full alphabet
                    out = set()
                    for alpha in (alphabet(letters), TR_ALPHA):
                        i = alpha.find(x)
                        if 0 <= i < len(alpha) - 1:
                            out.add(alpha[i + 1])
                    return out

                if o.anchor and o.anchor[0] == "bent":
                    an = o.anchor[1][-1]
                    exp = after(an) if o.where != "before" else {an}
                else:
                    exp = after(letters[-1]) if letters else {"a"}
                if exp and news[0] not in exp:
                    F("added_bent_letter", "warning", o, f"new bent is ({news[0]}); expected ({'/'.join(sorted(exp))})",
                      new=news[0], expected=sorted(exp))
                key = (aid, tuple(o.loc.art or ()), tuple(o.loc.fikra or ()))
                if news[0] in letters and key not in renumbered and not o.rest:
                    F("added_bent_collision", "warning", o, f"new bent ({news[0]}) and existing ({news[0]}): no renumbering stated",
                      new=news[0])
        for cl in op_claims(pp, aid, o, codes_new):
            # what the operation expects to find: a free number, a repealed place it
            # re-enacts or calls "mülga", otherwise text in force
            if cl["what"] == "new number":
                exp = ["missing"]
            elif cl["what"] == "target" and (o.verb == "reenact" or flags & {"mülga", "iptal edilen"}):
                exp = ["repealed", "annulled"]
            else:
                exp = ["resolves"]
            pre_claims.append({"op": oi, "bill_article": o.art, "verb": o.verb, "expected": exp, **cl})
        steps = post.apply(aid, o, blocks, codes_new)
        ops_steps.append({"op": oi, "act": aid, "steps": steps})
        for stp in steps:
            if stp[0] not in ("touchArt", "touchFikra"):
                structural[(aid, stp[1])].add(o.art)
        for c in (o.loc.art or codes_new):
            touched[(aid, c)].append(o)

    # 2. references in the new text, against the state after the bill
    newtext_refs = []
    for oi, o in enumerate(P.ops):
        aid = acts[o.loc.act][0]
        if not aid:
            continue
        ba = art_by_no[o.art]
        texts = [p for i in o.blocks for p in ba.blocks[i].paras] + list(o.new)
        if not texts:
            continue
        home = (new_codes(P, o, aid, C) if o.verb == "add" else []) or list(o.loc.art or [])
        carry, quote_open = None, False
        for txt in texts:
            refs, quote_open, carry = extract(txt, quote_open, carry)
            for r in refs:
                stats["newtext_refs"] += 1
                tgt, st = None, "ok"
                if r.scope == "self":
                    tgt = aid
                elif r.scope in ("num", "const") and r.act_no:
                    tgt, st = C.resolve_act(r.act_type or "K", r.act_no, r.act_name, r.act_date)
                elif r.scope == "title" and r.act_name:
                    tgt, st = C.resolve_title(r.act_name, r.act_type)
                elif r.scope == "relative" and home:
                    tgt = aid
                if tgt is None:
                    stats["newtext_refs_unresolved"] += 1
                    continue
                codes = r.codes if r.scope != "relative" else home[:1]
                for c in codes:
                    v = post.lookup(tgt, c)
                    rec = {"op": oi, "bill_article": o.art, "src_act": aid, "tgt": tgt, "code": c,
                           "fikra": r.fikra, "bent": r.bent, "cited": txt[r.start:r.end], "verdict": v}
                    rec["pos"] = [0, 0]
                    if v == "resolves" and len(codes) == 1 and r.fikra:
                        v2 = post.lookup(tgt, c, r.fikra, r.bent)
                        rec["verdict_sub"] = v2
                        rec["pos"] = list(post.locate(tgt, c, r.fikra, r.bent))
                    newtext_refs.append(rec)
                    if r.near_mulga or r.historical:
                        continue
                    if v != "resolves":
                        pre = ST.get(C.arts[tgt].get(c, {}).get("status"), "missing") if C.arts[tgt].get(c) else "missing"
                        F("newtext_" + ("dangling" if v == "missing" else "ref_" + v), "error", o,
                          f"new text cites {code_label(c)} of {tgt}: {v} after the bill"
                          + (" (this bill removes it)" if pre == "resolves" else ""),
                          cited=txt[max(0, r.start - 80):r.end + 40], target=tgt, target_article=code_label(c))
                    elif rec.get("verdict_sub") and rec["verdict_sub"] != "resolves":
                        F("newtext_sub_" + rec["verdict_sub"], "error" if rec["verdict_sub"] == "missing" else "warning", o,
                          f"new text cites {code_label(c)} fıkra {r.fikra}" + (f" ({r.bent})" if r.bent else "")
                          + f" of {tgt}: {rec['verdict_sub']} after the bill",
                          cited=txt[max(0, r.start - 80):r.end + 40], target=tgt, target_article=code_label(c))
            L = tr_lower(txt)
            for rx, rep, when, by in OUTDATED_RE:
                for m in rx.finditer(L):
                    pre = L[max(0, m.start() - 40):m.start()]
                    if re.search(r"(mülga|kapatılan|kaldırılan|eski|önceki)\s+$", pre) or re.search(r"sayılı\s+$", pre):
                        continue
                    F("newtext_outdated_term", "warning", o, f"new text names “{txt[m.start():m.end()]}” (abolished {when}; now {rep})",
                      term=txt[m.start():m.end()], replacement=rep)

    # 3. what the bill does to references already in the corpus
    impact = []
    rrefs = json.loads((ROOT / "data" / "resolved_refs.json").read_text())
    by_tgt: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for r in rrefs:
        by_tgt[(r["tgt"], r["code"])].append(r)
    for (aid, code), ops in touched.items():
        a = post.get(aid, code)
        pre_art = C.arts[aid].get(code)
        if a is None or pre_art is None:
            continue
        pre = pre_article(pre_art)
        for r in by_tgt.get((aid, code), []):
            if r["status"] not in ("in_force", "processed"):
                continue
            if r["src"] == aid and r["src_art"] == code and a.new:
                continue  # the bill rewrote the citing article itself
            fk, bt = r.get("fikra"), r.get("bent")
            pos = fk if (fk and isinstance(fk, int)) else 0
            before = pos_lookup(pre, pos, 0)
            after = pos_lookup(a, pos, 0)
            orig_after = None
            if after == "resolves" and pos and 1 <= pos <= len(a.fikras):
                # a fıkra that moved: same number, different provision
                orig_after = a.fikras[pos - 1].orig or 0
                if orig_after != pos:
                    after = "shifted"
            if before != "resolves":
                continue
            if after != "resolves":
                rec = {"src": r["src"], "src_art": code_label(r["src_art"]), "tgt": aid, "article": code_label(code),
                       "code": code, "fikra": fk, "bent": bt, "pos": pos, "after": after, "orig_after": orig_after,
                       "bill_articles": sorted(structural.get((aid, code)) or {o.art for o in ops})}
                impact.append(rec)
    by_kind = Counter(x["after"] for x in impact)
    for (tgt, art, fk, after), grp in _group(impact):
        sev = "error" if after in ("repealed", "missing") else "warning"
        F("impact_" + after, sev, None,
          f"{len(grp)} reference(s) in force cite {art}" + (f" fıkra {fk}" if fk else "") + f" of {tgt}: {after} after the bill",
          target=tgt, target_article=art, fikra=fk, citing=[f'{x["src"]} {x["src_art"]}' for x in grp][:20],
          bill_articles=grp[0]["bill_articles"])

    # 4. the bill's own articles
    nums = {a.no for a in P.law.articles}
    for a in P.law.articles:
        if a.kind != "entry_into_force":
            continue
        body = " ".join(a.lines)
        for m in re.finditer(r"(\d+)\s*(?:inci|ıncı|uncu|üncü|nci|ncı|ncu|ncü)\s+madde", body):
            if int(m.group(1)) not in nums:
                F("bill_self_ref", "error", None, f"entry-into-force article {a.no} names article {m.group(1)}, which the bill lacks",
                  bill_article=a.no)
    seen: dict[tuple, Op] = {}
    for o in P.ops:
        aid = acts[o.loc.act][0]
        if not aid or not o.loc.art:
            continue
        key = (aid, tuple(o.loc.art), tuple(o.loc.fikra or ()), tuple(o.loc.bent or ()))
        if key in seen and seen[key].art != o.art and "repeal" in (seen[key].verb, o.verb) and seen[key].verb != o.verb:
            F("conflicting_ops", "error", o, f"MADDE {seen[key].art} and MADDE {o.art} both act on {o.loc.describe()} "
              f"({seen[key].verb} / {o.verb})")
        seen.setdefault(key, o)

    findings.sort(key=lambda f: (SEV[f["severity"]], f.get("bill_article") or 0))
    res = {"law": no, "title": P.law.title, "accepted": P.law.accepted,
           "acts": [{"cited": r.text, "act": acts[i][0], "status": acts[i][1]} for i, r in enumerate(P.acts)],
           "ops": [op_json(P, o, acts) for o in P.ops], "steps": ops_steps,
           "findings": findings, "pre_claims": pre_claims, "newtext_refs": newtext_refs, "impact": impact,
           "stats": dict(stats), "by_severity": dict(Counter(f["severity"] for f in findings)),
           "by_kind": dict(Counter(f["kind"] for f in findings))}
    if write:
        (OUT / "bills").mkdir(parents=True, exist_ok=True)
        (OUT / "bills" / f"law-{no}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def _group(impact):
    g: dict[tuple, list] = defaultdict(list)
    for x in impact:
        g[(x["tgt"], x["article"], x["fikra"], x["after"])].append(x)
    return g.items()


def op_json(P: Parsed, o: Op, acts) -> dict:
    return {"bill_article": o.art, "item": o.item, "verb": o.verb, "act": acts[o.loc.act][0],
            "place": o.loc.describe(), "anchor": o.anchor, "where": o.where, "old": o.old, "new": o.new,
            "object": o.obj, "blocks": o.blocks}


def marked_laws(C: Corpus) -> Counter:
    """Law number -> marks (annotations, footnotes) it left in the corpus: a law
    with none has not been consolidated yet, so the corpus is its pre-bill state."""
    out: Counter = Counter()
    for act in C.acts.values():
        for fn in act["footnotes"].values():
            if fn.get("law_no"):
                out[fn["law_no"]] += 1
        for art in act["articles"]:
            for an in list(art.get("annotations") or []) + [a for u in art["units"] for a in u["annotations"]]:
                if an.get("law_no"):
                    out[an["law_no"]] += 1
    return out


def pending_laws(C: Corpus) -> list[str]:
    marked = marked_laws(C)
    nos = sorted(p.stem[4:] for p in (ROOT / "data" / "bills").glob("law-*.htm"))
    return [n for n in nos if not marked.get(n)]


LAG_DAYS = 120  # consolidation lag: an unmarked law older than this was absorbed and its marks lost


def law_state(res: dict) -> str:
    """pending: adopted shortly before the corpus copies of its acts were
    fetched, so the corpus is its pre-bill state. stale: older; it left no mark
    because the provisions it touched were later repealed, annulled or rewritten,
    or its acts are not in the corpus, so its findings describe today's corpus,
    not the one it was written against."""
    import os
    from datetime import date
    d = tdate(res["accepted"])
    fetched = [os.path.getmtime(f) for a in res["acts"] if a["act"] for f in (ROOT / "data" / "raw").glob(f"*/{a['act']}.html")]
    if d is None or not fetched:
        return "stale"
    return "pending" if (date.fromtimestamp(min(fetched)) - d).days <= LAG_DAYS else "stale"


def lint_pending(R: Resolver) -> dict:
    """Lint every fetched law the corpus has not absorbed (no marks)."""
    rows = []
    for no in pending_laws(R.C):
        try:
            res = lint(no, R)
        except Exception as e:  # keep going; report the law as failed
            rows.append({"law": no, "error": repr(e)})
            continue
        rows.append({"law": no, "title": res["title"], "accepted": res["accepted"], "state": law_state(res),
                     "stats": res["stats"], "by_severity": res["by_severity"], "by_kind": res["by_kind"]})
    tot = Counter()
    for r in rows:
        for k, v in (r.get("by_kind") or {}).items():
            tot[k] += v
    out = {"laws": rows, "by_kind": dict(tot.most_common())}
    (OUT / "bills" / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backtest"
    if cmd == "backtest":
        backtest(sys.argv[2:] or None)
    elif cmd == "pending":
        R = Resolver()
        res = lint_pending(R)
        for r in res["laws"]:
            print(r["law"], r.get("error") or r["by_severity"])
        print(json.dumps(res["by_kind"], indent=1))
    elif cmd == "lint":
        R = Resolver()
        for no in sys.argv[2:]:
            res = lint(no, R)
            print(json.dumps({k: res[k] for k in ("law", "stats", "by_severity", "by_kind")}, ensure_ascii=False, indent=1))
            for f in res["findings"]:
                if f["severity"] != "info":
                    arts = f.get("bill_article") or ", ".join(str(x) for x in f.get("bill_articles") or []) or "-"
                    print(f'{f["severity"]:7} {f["kind"]:24} MADDE {arts} {f.get("act") or f.get("target") or ""} '
                          f'{f.get("place") or ""}: {f["message"]}')
