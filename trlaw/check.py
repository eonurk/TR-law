"""Resolve every reference in the corpus and report what does not hold.

Finding kinds (mirroring Lexifina's US fault families where they apply):

  dangling_ref        target article does not exist in the cited act
  ref_to_repealed     target article exists but is "Mülga" (repealed)
  ref_to_annulled     target article was annulled by the Constitutional Court
  missing_fikra       cited fıkra does not exist in the target article
  missing_bent        cited bent does not exist
  ref_to_repealed_act cited act number is on the repealed-laws list
  name_number_conflict cited number and cited title belong to different acts (no rename on record)
  outdated_term       names an institution that no longer exists

Each finding carries provenance: the amendment (or original enactment) that
wrote the referring text, and for repealed targets the act that repealed
them, so we can say whether the reference was born broken or broke later.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from .parse import PARSED, ROOT, code_label
from .refs import extract, is_amendatory, tr_lower

OUT = ROOT / "out"
INDEX = ROOT / "data" / "index"

STOP = {
    "ve", "ile", "hakkında", "dair", "ilişkin", "bazı", "için", "kanun", "kanunu", "kanunun", "kanununun",
    "kanunda", "kanunla", "kararname", "kararnamesi", "kararnamenin", "hükmünde", "türkiye", "cumhuriyeti",
    "teşkilat", "teşkilatı", "kuruluş", "kuruluşu", "görevleri", "değişiklik", "yapılmasına", "ile", "olan",
    "veya", "ait", "genel", "usul", "usulü", "esasları", "hk", "ilgili",
}


AMENDING_TITLE = re.compile(
    r"DEĞİŞİKLİK|BAZI KANUN|ÇEŞİTLİ KANUN|KANUNLARDA|KABULÜ HAKKINDA|DEĞİŞTİRİLEREK|DEĞİŞTİRİLMESİ|EKLENMESİ|KALDIRILMASI|MADDESİNİN|MADDELERİNİN")

# which acts may call themselves "bu Kanun", "bu Tüzük", "bu Yönetmelik" …
SELF_NOUNS = {
    "K": ("K",), "ANAYASA": ("K",), "KHK": ("KHK",), "CBK": ("CBK",), "KARARNAME": ("KHK", "CBK"),
    "T": ("T",), "DOC": ("CBY", "KY"),
}


def title_key(t: str) -> str:
    t = tr_lower(t).replace("â", "a").replace("î", "i").replace("û", "u")
    t = re.sub(r"\(.*?\)", " ", t)
    t = re.sub(r"[^a-zçğıöşü ]", " ", t)
    t = re.sub(r"\bkanun\w*", "kanun", t)
    t = re.sub(r"\btüzü\w*", "tüzük", t)
    return " ".join(t.split())


def tdate(s: str | None) -> date | None:
    if not s:
        return None
    m = re.match(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s.strip())
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def stems(name: str) -> set[str]:
    toks = re.findall(r"[a-zçğıöşüâîû]+", tr_lower(name).replace("â", "a").replace("î", "i").replace("û", "u"))
    return {t[:5] for t in toks if t not in STOP and len(t) > 2}


class Corpus:
    def __init__(self):
        self.acts: dict[str, dict] = {}
        for f in sorted(PARSED.glob("*.json")):
            a = json.loads(f.read_text())
            self.acts[a["id"]] = a
        self.by_num: dict[tuple[str, str], list[str]] = defaultdict(list)
        for aid, a in self.acts.items():
            self.by_num[(a["type"], a["no"])].append(aid)
        # full index (acts we know exist even if not downloaded/parsed)
        self.index_num: dict[tuple[str, str], list[dict]] = defaultdict(list)
        self.title_ix: dict[str, list[str]] = defaultdict(list)
        for code in ("K", "KHK", "CBK", "T"):
            f = INDEX / f"{code}.json"
            if f.exists():
                for r in json.loads(f.read_text()):
                    self.index_num[(code, r["no"])].append(r)
                    self.title_ix[title_key(r["title"])].append(r["id"])
        self.repealed = {}
        mk = INDEX / "MK.json"
        if mk.exists():
            for r in json.loads(mk.read_text()):
                # entries like "... KANUNUNUN YÜRÜRLÜKTEN KALDIRILMIŞ HÜKÜMLERİ" are
                # repealed *provisions* of a law still in force, not repealed laws
                if "HÜKÜMLERİ" in r["title"] or ("K", r["no"]) in self.index_num:
                    continue
                self.repealed.setdefault(r["no"], []).append(r)
        # article lookup: act -> code -> article (groups expand)
        self.arts: dict[str, dict[int, dict]] = {}
        for aid, a in self.acts.items():
            m = {}
            for art in a["articles"]:
                m.setdefault(art["code"], art)
                for g in art.get("group") or []:
                    m.setdefault(g, art)
            self.arts[aid] = m
        self.loose: dict[str, set[int]] = {aid: set(a["quality"].get("loose_codes", [])) for aid, a in self.acts.items()}

    def resolve_title(self, name: str, act_type: str | None = "K") -> tuple[str | None, str]:
        noun = " tüzük" if act_type == "T" else " kanun"
        types = {"T": ("T",), "KHK": ("KHK",), "CBK": ("CBK",), "KARARNAME": ("KHK", "CBK")}.get(act_type or "K", ("K",))
        k = title_key(name + noun)
        ids = self.title_ix.get(k, [])
        if not ids:
            # titles cited without "Türkiye Cumhuriyeti" etc.: try suffix match
            ids = [i for t, v in self.title_ix.items() if t.endswith(" " + k) for i in v] if len(k) > 12 else []
        ids = [i for i in dict.fromkeys(ids) if i.split("-")[0] in types]
        if len(ids) == 1:
            return (ids[0], "ok") if ids[0] in self.acts else (None, "not_downloaded")
        return None, ("ambiguous" if ids else "title_unknown")

    def resolve_act(self, act_type: str, no: str, name: str | None, cited_date=None) -> tuple[str | None, str]:
        """-> (act id or None, status) status: ok | ambiguous | unknown | repealed | name_mismatch | date_mismatch"""
        types = {"K": ["K"], "ANAYASA": ["K"], "KHK": ["KHK"], "CBK": ["CBK"], "KARARNAME": ["CBK", "KHK"], "T": ["T"]}.get(act_type, ["K"])
        cands = [aid for t in types for aid in self.by_num.get((t, no), [])]
        if cited_date and cands:
            # "7.3.1954 tarihli ve 6326 sayılı": numbers repeat across Düstur
            # series, so the cited date picks the act (or rules all out)
            y = cited_date[0]
            dated = [c for c in cands if any((tdate(self.acts[c].get(k)) or date.min).year == y for k in ("kabul", "rg_tarih"))]
            if not dated:
                return None, "date_mismatch"
            cands = dated
        if act_type == "ANAYASA":
            cands = ["K-2709-5"] if "K-2709-5" in self.acts else []
        if not cands:
            known = [r for t in types for r in self.index_num.get((t, no), [])]
            if known:
                return None, "not_downloaded"
            if act_type in ("K",) and no in self.repealed:
                return None, "repealed"
            return None, "unknown"
        if len(cands) > 1:
            if name:
                st = stems(name)
                scored = sorted(((len(st & stems(self.acts[c]["title"])), c) for c in cands), reverse=True)
                if scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                    return scored[0][1], "ok"
            return None, "ambiguous"
        aid = cands[0]
        if name and act_type in ("K", "KHK", "CBK"):
            st = stems(name)
            if len(st) >= 2 and not (st & stems(self.acts[aid]["title"])):
                return aid, "name_mismatch"
        return aid, "ok"


def unit_provenance(act: dict, art: dict, unit: dict | None) -> dict:
    """Which act wrote this text: newest Ek/Değişik annotation or footnote, else the original."""
    events = []
    for ann in (art.get("annotations") or []) + ((unit or {}).get("annotations") or []):
        if ann["kind"] in ("ek", "degisik") and ann.get("law_no"):
            events.append({"by": f'{ann.get("law_type") or "K"} {ann["law_no"]}', "date": ann.get("date"), "how": ann["label"]})
        elif ann["kind"] in ("ek", "degisik") and ann.get("rg_no"):
            events.append({"by": f'amending regulation (RG {ann["rg_no"]})', "date": ann.get("date"), "how": ann["label"]})
    for n in (unit or {}).get("footnotes") or []:
        fn = act["footnotes"].get(str(n))
        if fn and fn.get("law_no") and fn.get("verb") in ("değiştirilmiş", "eklenmiş", "teselsül"):
            events.append({"by": f'{fn.get("law_type")} {fn["law_no"]}', "date": fn.get("date"), "how": "dipnot: " + fn["verb"]})
    if events:
        events.sort(key=lambda e: tdate(e["date"]) or date.min)
        e = events[-1]
        return {"introduced_by": e["by"], "date": e["date"], "how": e["how"]}
    return {"introduced_by": f'{act["type"]} {act["no"]} (original text)', "date": act.get("kabul") or act.get("rg_tarih"), "how": "asıl metin"}


def removed_label(ann: dict) -> str:
    if ann.get("law_type") == "AYM":
        return "AYM"
    if ann.get("law_type") == "RG":
        return f'amending regulation (RG {ann.get("rg_no")})'
    return f'{ann.get("law_type") or "K"} {ann.get("law_no")}'


def removal_provenance(act: dict, art: dict) -> dict | None:
    """The act that removed the text last. "(Mülga: 9/8/1991-KHK-443/43 md.;
    Yeniden düzenleme: 26/4/2006-5491/4 md.; Mülga: 2/7/2018-KHK-703/187 md.)"
    was removed by KHK 703, not KHK 443: it was in force from 2006 to 2018."""
    def last(anns: list) -> dict | None:
        hit = [a for a in anns or [] if a["kind"] in ("mulga", "iptal")]
        return hit[-1] if hit else None
    for u in art.get("units") or []:
        ann = last(u.get("annotations"))
        if ann:
            return {"removed_by": removed_label(ann),
                    "date": ann.get("date"), "how": ann["label"]}
    ann = last(art.get("annotations"))
    if ann:
        return {"removed_by": removed_label(ann),
                "date": ann.get("date"), "how": ann["label"]}
    return None


# --------------------------------------------------------------------------
# Outdated institutions. (term regex on tr_lower'd text, replacement, when, by)
OUTDATED = [
    (r"bakanlar\s+kurulu", "Cumhurbaşkanı", "2018", "Anayasa değişikliği 6771 (2017), yürürlük 9/7/2018"),
    (r"(?<!kapatılan\s)(?<!mülga\s)başbakanlı[kğ]", "Cumhurbaşkanlığı", "2018", "KHK 703 m.218 (Başbakanlık kapatıldı)"),
    (r"\bbaşbakan(?!lı)(?:\s+yardımcısı)?\w*", "Cumhurbaşkanı / Cumhurbaşkanı Yardımcısı", "2018", "Anayasa değişikliği 6771"),
    (r"\bdevlet\s+bakan(?:ı|lığı)\w*", "ilgili Bakan", "2018", "Anayasa değişikliği 6771"),
    (r"devlet\s+planlama\s+teşkilatı", "Strateji ve Bütçe Başkanlığı", "2011/2018", "KHK 641 (2011), CBK 1 (2018)"),
    (r"hakimler\s+ve\s+savcılar\s+yüksek\s+kurulu", "Hâkimler ve Savcılar Kurulu", "2017", "Anayasa değişikliği 6771"),
    (r"askeri\s+yargıtay", "(kaldırıldı)", "2017", "Anayasa değişikliği 6771"),
    (r"askeri\s+yüksek\s+idare\s+mahkemesi", "(kaldırıldı)", "2017", "Anayasa değişikliği 6771"),
    (r"devlet\s+güvenlik\s+mahkeme", "(kaldırıldı)", "2004", "Anayasa değişikliği 5170 / Kanun 5190"),
    (r"gümrük\s+ve\s+ticaret\s+bakanlığı", "Ticaret Bakanlığı", "2018", "CBK 1"),
    (r"bilim,?\s+sanayi\s+ve\s+teknoloji\s+bakanlığı", "Sanayi ve Teknoloji Bakanlığı", "2018", "CBK 1"),
    (r"kalkınma\s+bakanlığı", "Strateji ve Bütçe Başkanlığı / Sanayi ve Teknoloji Bakanlığı", "2018", "KHK 703 / CBK 1"),
    (r"(?<!sanayi ve teknoloji\s)\bekonomi\s+bakanlığı", "Ticaret Bakanlığı", "2018", "CBK 1"),
    (r"avrupa\s+birliği\s+bakanlığı", "Dışişleri Bakanlığı", "2018", "CBK 1"),
    (r"gıda,?\s+tarım\s+ve\s+hayvancılık\s+bakanlığı", "Tarım ve Orman Bakanlığı", "2018", "CBK 1"),
    (r"orman\s+ve\s+su\s+işleri\s+bakanlığı", "Tarım ve Orman Bakanlığı", "2018", "CBK 1"),
    (r"(?<!hazine ve\s)\bmaliye\s+bakanlığı", "Hazine ve Maliye Bakanlığı", "2018", "CBK 1"),
    (r"aile\s+ve\s+sosyal\s+politikalar\s+bakanlığı", "Aile ve Sosyal Hizmetler Bakanlığı", "2018", "CBK 1"),
    (r"aile,?\s+çalışma\s+ve\s+sosyal\s+hizmetler\s+bakanlığı", "Aile ve Sosyal Hizmetler / Çalışma ve Sosyal Güvenlik Bakanlığı", "2021", "CBK 76"),
    (r"(?<!iklim değişikliği\s)çevre\s+ve\s+şehircilik\s+bakanlığı", "Çevre, Şehircilik ve İklim Değişikliği Bakanlığı", "2021", "CBK 85"),
    (r"ulaştırma,?\s+denizcilik\s+ve\s+haberleşme\s+bakanlığı", "Ulaştırma ve Altyapı Bakanlığı", "2018", "CBK 1"),
    (r"sanayi\s+ve\s+ticaret\s+bakanlığı", "Sanayi ve Teknoloji / Ticaret Bakanlığı", "2011", "KHK 635/640"),
    (r"bayındırlık\s+ve\s+iskan\s+bakanlığı", "Çevre, Şehircilik ve İklim Değişikliği Bakanlığı", "2011", "KHK 644"),
    (r"çevre\s+ve\s+orman\s+bakanlığı", "(bölündü)", "2011", "KHK 644/645"),
    (r"(?<!ve\s)\bkültür\s+bakanlığı", "Kültür ve Turizm Bakanlığı", "2003", "Kanun 4848"),
    (r"(?<!kültür ve\s)\bturizm\s+bakanlığı", "Kültür ve Turizm Bakanlığı", "2003", "Kanun 4848"),
    (r"hazine\s+müsteşarlığı", "Hazine ve Maliye Bakanlığı", "2018", "CBK 1"),
    (r"dış\s+ticaret\s+müsteşarlığı", "Ticaret Bakanlığı", "2011/2018", "KHK 637 / CBK 1"),
]
OUTDATED_RE = [(re.compile(p), rep, when, by) for p, rep, when, by in OUTDATED]
ATIF = re.compile(r"yapılan\s+atıflar.{0,400}?yapılmış\s+sayılır|atıf\s+yapılmış\s+sayılır|yapılmış\s+sayılır")


def norm_hat(s: str) -> str:
    return s.replace("â", "a").replace("î", "i").replace("û", "u").replace("Â", "A").replace("Î", "İ").replace("Û", "U")


def run(verbose: bool = False):
    C = Corpus()
    OUT.mkdir(exist_ok=True)
    stats = Counter()
    findings: list[dict] = []
    resolved_refs: list[dict] = []  # every resolved reference, for the graph and exports
    atif_clauses: list[dict] = []

    # aliases ("Kanun: 5018 sayılı ... Kanununu") per act
    ALIAS = re.compile(r"^(?P<alias>[a-zçğıöşü]+(?:\s+[a-zçğıöşü]+)?)\s*:\s*[^;]{0,80}?(?P<no>\d+)\s+sayılı\s+(?P<name>[^;:]{0,200}?)(?P<noun>kanun|kararname)")

    for aid, act in C.acts.items():
        aliases = {}
        for art in act["articles"]:
            for u in art["units"]:
                m = ALIAS.match(tr_lower(u["text"]))
                if m and m.group("alias") in ("kanun", "ana kanun", "kararname"):
                    aliases[m.group("alias").split()[-1]] = (("KHK" if "hükmünde" in m.group("name") else "K") if m.group("noun") == "kanun" or "hükmünde" in m.group("name") else "CBK", m.group("no"), m.group("name"))
        is_amending_act = bool(AMENDING_TITLE.search(act["title"]))
        for art in act["articles"]:
            if art["status"] != "in_force":
                continue
            quote_open = False
            last_act_mention: tuple[str, str] | None = None
            title_l = tr_lower(art.get("title") or "")
            # repeal lists and renaming articles describe *other* acts as they
            # stood when amended: historical, not live references
            art_amendatory = bool(re.search(r"kaldırılan\s+hüküm|yürürlükten\s+kaldır|değiştirilen\s+ibare|atıf|değişiklik", title_l))
            fikra_amend = {}
            amend_from = None
            for ui, u in enumerate(art["units"]):
                if is_amendatory(u["text"]):
                    fikra_amend[u["fikra"]] = True
                    if amend_from is None and u["text"].rstrip().endswith(":"):
                        # "Aşağıdaki hükümler … yürürlükten kaldırılmıştır:" then
                        # "1) … 3201 sayılı Kanunun 55 inci maddesi …": each list
                        # item is part of the repeal, even as its own paragraph
                        amend_from = ui
            carry = None
            carry_key = None
            prev_fikra = object()
            for ui, u in enumerate(art["units"]):
                if u["fikra"] != prev_fikra:
                    carry = None
                    prev_fikra = u["fikra"]
                # a scope opened in bent (c) runs through (c)'s items, not into (ç)
                if carry is not None and carry_key is not None and carry_key[1] is not None and u["bent"] not in (None, carry_key[1]):
                    carry = None
                text = norm_hat(u["text"])
                if not text or u["status"] != "in_force":
                    continue
                L = tr_lower(text)
                # redirect clauses ("... yapılan atıflar ... yapılmış sayılır")
                if "atıf" in L and "sayılır" in L:
                    atif_clauses.append({"act": aid, "article": art["label"], "text": text[:600]})
                # outdated institutions (outside quotes)
                if not u.get("in_table"):
                    for rx, rep, when, by in OUTDATED_RE:
                        for m in rx.finditer(L):
                            pre = L[max(0, m.start() - 40):m.start()]
                            if re.search(r"(mülga|kapatılan|kaldırılan|eski|önceki)\s+$", pre):
                                continue
                            post = L[m.end():m.end() + 60]
                            if (re.search(r"sayılı\s+$", pre)
                                    or re.match(r"['’]?(?:n[ıi]n|[ıi]n)?\s+(?:teşkilat|kuruluş)\w*\s+ve\s+görev", post)
                                    or re.match(r"\s*karar[ıi](?:yla|\s+ile)\s+(?:yürürlüğe|kabul)", post)):
                                # the name of a numbered document ("178 sayılı Maliye
                                # Bakanlığının Teşkilat ve Görevleri Hakkında KHK") or how
                                # an old regulation was enacted: historical, not live
                                stats["outdated_term_historical_name"] += 1
                                continue
                            findings.append({
                                "kind": "outdated_term", "act": aid, "act_title": act["title"],
                                "article": art["label"], "article_title": art.get("title"),
                                "fikra": u["fikra"], "bent": u["bent"], "term": text[m.start():m.end()],
                                "replacement": rep, "abolished": when, "abolished_by": by,
                                "context": text[max(0, m.start() - 100):m.end() + 100],
                                "in_gecici": art["kind"] in (2, 4),
                                "provenance": unit_provenance(act, art, u),
                            })
                            stats["outdated_terms"] += 1
                amendatory = (art_amendatory or fikra_amend.get(u["fikra"], False) or is_amendatory(text)
                              or (amend_from is not None and ui > amend_from))
                before = carry
                refs, quote_open, carry = extract(text, quote_open, carry)
                if carry is not None and carry is not before:
                    carry_key = (u["fikra"], u["bent"])
                src_p = unit_provenance(act, art, u)
                src_date = tdate(src_p.get("date"))
                for r in refs:
                    stats["refs_total"] += 1
                    if amendatory and (r.scope != "relative" or is_amendatory(text)):
                        stats["refs_skipped_amendatory"] += 1
                        continue
                    # --- pick the target act
                    tgt_id, st = None, "ok"
                    if r.scope in ("self",):
                        tgt_id = aid
                    elif r.scope in ("num", "const") and r.act_no:
                        tgt_id, st = C.resolve_act(r.act_type or "K", r.act_no, r.act_name, r.act_date)
                    elif r.scope == "title" and r.act_name:
                        tgt_id, st = C.resolve_title(r.act_name, r.act_type)
                        if tgt_id == aid:
                            r.scope = "self"
                    elif r.scope == "bare" and r.act_type in ("K", "KHK", "CBK", "KARARNAME"):
                        key = "kanun" if r.act_type in ("K",) else "kararname"
                        if key in aliases:
                            t, no, nm = aliases[key]
                            # keep the defined act's number on the reference,
                            # so a repealed one is reported by number
                            r.act_no = r.act_no or no
                            tgt_id, st = C.resolve_act(t, no, nm, None)
                        else:
                            st = "bare_unresolved"
                    elif r.scope == "relative":
                        tgt_id = aid
                    else:
                        st = r.scope + "_skipped"
                    if r.scope == "self" and r.act_type and act["type"] not in SELF_NOUNS.get(r.act_type, ()):
                        # "bu Kanunun" inside a regulation means the parent law
                        # (sloppy drafting), not the regulation itself
                        tgt_id, st = None, "self_noun_mismatch"
                    ctx = text[max(0, r.start - 160):min(len(text), r.end + 80)]
                    base = {
                        "act": aid, "act_title": act["title"], "article": art["label"],
                        "article_title": art.get("title"), "fikra": u["fikra"], "bent": u["bent"],
                        "cited": text[r.start:r.end], "context": ctx, "scope_via": r.via,
                        "in_dayanak": "dayanak" in title_l, "in_yururluk": bool(re.match(r"yürürlük$|yürürlük\s*$", title_l.strip())),
                        "in_gecici": art["kind"] in (2, 4),
                    }
                    if st == "repealed" and not r.near_mulga:
                        rp = C.repealed.get(r.act_no, [{}])[0]
                        findings.append({**base, "kind": "ref_to_repealed_act", "target_act": f"K {r.act_no}",
                                         "target_title": rp.get("title"), "provenance": unit_provenance(act, art, u)})
                        stats["ref_to_repealed_act"] += 1
                        continue
                    if st == "name_mismatch":
                        td0 = tdate(C.acts[tgt_id].get("kabul")) or tdate(C.acts[tgt_id].get("rg_tarih"))
                        sd0 = src_date or tdate(act.get("kabul")) or tdate(act.get("rg_tarih"))
                        if td0 and sd0 and td0 > sd0:
                            # the number was reused by a later act (another Düstur series)
                            stats["refs_unresolved_anachronism"] += 1
                            continue
                        # acts get renamed (2018 restructuring renamed dozens);
                        # the editors record that in a footnote on the title
                        tgt0 = C.acts[tgt_id]
                        renames = [fn["text"] for fn in tgt0["footnotes"].values()
                                   if re.search(r"\b(adı|ismi|başlığı)\b", tr_lower(fn["text"])) and "değiştiril" in fn["text"]]
                        old = any(stems(r.act_name) & stems(t) for t in renames)
                        # no rename on record: the cited title fits no act with that
                        # number. Either name or number is wrong, or the number was
                        # reused in another Düstur series and the cited act is gone
                        k = "old_act_name" if (old or renames) else "name_number_conflict"
                        findings.append({**base, "kind": k, "target_act": tgt_id,
                                         "target_title": tgt0["title"], "cited_name": r.act_name,
                                         "rename_note": (renames[0][:300] if renames else None),
                                         "provenance": src_p})
                        stats[k] += 1
                        continue
                    if tgt_id is None:
                        stats["refs_unresolved_" + st] += 1
                        continue
                    if r.near_mulga:
                        # "mülga 12 nci madde", "bu Kanunla yürürlükten kaldırılan
                        # … maddesi": the text itself says the target is gone
                        stats["ok_intentional_mulga"] += 1
                        continue
                    tgt = C.acts[tgt_id]
                    # a text cannot cite an act enacted after it was written:
                    # the title or number then meant an older, different act
                    td = tdate(tgt.get("kabul")) or tdate(tgt.get("rg_tarih"))
                    if tgt_id != aid and src_date and td and td > src_date:
                        stats["refs_unresolved_anachronism"] += 1
                        continue
                    stats["refs_resolved_act"] += 1
                    tarts = C.arts[tgt_id]
                    if r.scope == "relative":
                        check_sub(findings, stats, base, act, art, u, art, r.fikra, r.bent, relative=True, refs=refs, r=r)
                        continue
                    for code in r.codes:
                        ta = tarts.get(code)
                        if code in r.range_inner and (ta is None or ta["status"] != "in_force"):
                            # "30 ila 54 üncü maddeler" still holds if a few
                            # articles inside the range are gone
                            stats["range_inner_gone"] += 1
                            continue
                        rec = {"src": aid, "src_art": art["code"], "tgt": tgt_id, "code": code}
                        if len(r.codes) == 1 and (r.fikra or r.bent):
                            # sub-article level, for bill impact analysis (trlaw.billcheck)
                            rec["fikra"], rec["bent"] = r.fikra, r.bent
                        rec["src_fikra"] = u["fikra"]
                        if ta is None:
                            if code in C.loose.get(tgt_id, set()):
                                stats["parse_suspect"] += 1
                                continue
                            kind_k, rest = divmod(code, 1_000_000)
                            num_k, suf_k = divmod(rest, 100)
                            if suf_k and tarts.get(code - suf_k):
                                # "6831 sayılı Kanunun 2/B maddesi": article 2,
                                # paragraph B — not an article 2/B
                                stats["suffix_as_subdivision"] += 1
                                continue
                            if code in r.carried_kind and tarts.get(num_k * 100 + suf_k):
                                # "geçici 2, 3 ve 82 ile 83 üncü": the ek/geçici
                                # reading was inferred; the plain article exists
                                stats["carried_kind_ambiguous"] += 1
                                continue
                            same_kind = [a["num"] for a in tgt["articles"] if a["kind"] == kind_k] + \
                                        [g // 100 % 10000 for a in tgt["articles"] for g in (a.get("group") or []) if g // 1_000_000 == kind_k]
                            kmax = max(same_kind, default=0)
                            tgt_amending = bool(AMENDING_TITLE.search(tgt["title"]))
                            if suf_k == 0 and num_k <= kmax and num_k not in same_kind:
                                # inside a numbering gap: consolidated texts drop
                                # articles already merged into other acts
                                stats["target_in_gap"] += 1
                                continue
                            if tgt_amending:
                                stats["target_amending_act_missing"] += 1
                                continue
                            if r.alts:
                                # "aynı Kanunun" grammatically means the nearest act
                                # named before it; if that act lacks the article but
                                # an earlier-named one has it, the drafting is ambiguous
                                hit = None
                                gone = False
                                for at, ano, aname, adate in reversed(r.alts):
                                    alt_id, ast = C.resolve_act(at or "K", ano, aname, adate)
                                    if alt_id and C.arts[alt_id].get(code):
                                        hit = alt_id
                                        break
                                    alt_max = max((a["num"] for a in C.acts[alt_id]["articles"] if a["kind"] == kind_k), default=0) if alt_id else 0
                                    if alt_id and not suf_k and num_k <= alt_max:
                                        # inside that act's numbering but no longer in its text
                                        hit, gone = alt_id, True
                                        break
                                if hit:
                                    findings.append({**base, "kind": "ambiguous_same", "target_act": tgt_id,
                                                     "target_title": tgt["title"], "target": code_label(code),
                                                     "likely_meant": hit, "likely_meant_title": C.acts[hit]["title"],
                                                     "likely_meant_gone": gone,
                                                     "provenance": src_p})
                                    stats["ambiguous_same"] += 1
                                    continue
                            if r.scope == "self" and r.via.split("+")[0] in ("default", "after-self", "carry", "sentence") and (kmax == 0 or num_k > kmax * 1.2 + 3):
                                # an unqualified number far past the end of this
                                # act is a reference to some other act we could
                                # not see ("1517 nci maddesi müstesna, Türk
                                # Ticaret Kanunu hükümleri"), not a dangling one
                                stats["implausible_self"] += 1
                                continue
                            if r.scope != "self" and not r.via.startswith("direct") and (kmax == 0 or num_k > kmax * 1.2 + 3):
                                # far past the end of an act reached only through
                                # sentence-level scope: the scope guess is wrong
                                stats["implausible_scope"] += 1
                                continue
                            if r.scope == "self" and act["type"] in ("CBY", "KY", "T") and r.via.split("+")[0] == "default" and num_k > kmax:
                                # implementing regulations cite their parent law's
                                # articles by bare number ("31 inci madde mucibince")
                                stats["regulation_bare_beyond_end"] += 1
                                continue
                            if code % 100 and re.search(
                                    r"\d\s*/\s*[a-zçğıöşü](?![a-zçğıöşü])", base["cited"]):
                                # "506 sayılı Kanunun değişik 3/c maddesine": article 3,
                                # bent (c), written the way "6/A" names an added article
                                stats["slash_means_bent"] += 1
                                continue
                            q = tgt["quality"]
                            conf = "high" if (q["n_gaps"] == 0 and not q["duplicate_codes"]) else "medium"
                            findings.append({**base, "kind": "dangling_ref", "target_act": tgt_id,
                                             "target_title": tgt["title"], "target": code_label(code),
                                             "target_max": max((a["num"] for a in tgt["articles"] if a["kind"] == code // 1_000_000), default=None),
                                             "confidence": conf, "provenance": unit_provenance(act, art, u)})
                            stats["dangling_ref"] += 1
                            rec["status"] = "missing"
                            resolved_refs.append(rec)
                            continue
                        rec["status"] = ta["status"]
                        resolved_refs.append(rec)
                        if ta["status"] in ("mulga", "iptal"):
                            if r.near_mulga:
                                stats["ok_intentional_mulga"] += 1
                                continue
                            if r.historical:
                                stats["ok_historical_mention"] += 1
                                continue
                            kind = "ref_to_repealed" if ta["status"] == "mulga" else "ref_to_annulled"
                            rem = removal_provenance(tgt, ta)
                            if rem and rem.get("removed_by", "").split(" ")[-1] == act["no"]:
                                # the citing act is the one that repealed it: this
                                # is the repeal list itself, not a stale reference
                                stats["repealed_by_citing_act"] += 1
                                continue
                            timeline = None
                            sd, rd = tdate(src_p.get("date")), tdate((rem or {}).get("date"))
                            if sd and rd:
                                timeline = "broke_later" if rd > sd else "born_broken"
                            findings.append({**base, "kind": kind, "target_act": tgt_id, "target_title": tgt["title"],
                                             "target": ta["label"], "provenance": src_p, "removal": rem,
                                             "timeline": timeline, "in_gecici": art["kind"] in (2, 4)})
                            stats[kind] += 1
                            continue
                        stats["ok"] += 1
                        if (r.fikra or r.bent) and len(r.codes) == 1 and ta["status"] == "in_force":
                            check_sub(findings, stats, {**base, "target_act": tgt_id, "target_title": tgt["title"], "target": ta["label"]},
                                      act, art, u, ta, r.fikra, r.bent, relative=False)

    # attach saving clauses to outdated terms
    for f in findings:
        if f["kind"] == "outdated_term":
            key = tr_lower(f["term"]).split()[0][:7]
            saves = [c for c in atif_clauses if key in tr_lower(c["text"])]
            f["saving_clauses"] = [f'{c["act"]} {c["article"]}' for c in saves[:5]]

    with (OUT / "findings.jsonl").open("w") as fh:
        for f in findings:
            fh.write(json.dumps(f, ensure_ascii=False) + "\n")
    (ROOT / "data" / "resolved_refs.json").write_text(json.dumps(resolved_refs))
    (OUT / "atif_clauses.json").write_text(json.dumps(atif_clauses, ensure_ascii=False, indent=1))
    kinds = Counter(f["kind"] for f in findings)
    summary = {"acts": len(C.acts), "articles": sum(len(a["articles"]) for a in C.acts.values()),
               "stats": dict(stats), "findings_by_kind": dict(kinds)}
    (OUT / "stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def check_sub(findings, stats, base, act, art, u, ta, fikra, bent, relative, refs=None, r=None):
    """fıkra / bent existence inside an article (only where numbering is printed)."""
    if relative and refs is not None:
        # "5 inci maddenin birinci fıkrasında ... ve ikinci fıkrasında": a relative
        # fıkra right after an article ref in the same sentence belongs to it
        for o in refs:
            if o is not r and o.scope != "relative" and o.end <= r.start and "." not in u["text"][o.end:r.start]:
                stats["relative_skipped_ambiguous"] += 1
                return
    if fikra is not None and ta.get("fikra_explicit"):
        fset = {x["fikra"] for x in ta["units"] if x["fikra"] is not None}
        if fikra not in fset and relative and str(fikra) in {x.get("alt") for x in ta["units"]}:
            # "dokuzuncu fıkrada" in an article whose only numbered items are
            # "b) … 9) Asgari Mesafe Eğrisi …": the drafter called item (9) a fıkra
            stats["fikra_means_item"] += 1
            return
        if fikra not in fset:
            findings.append({**base, "kind": "missing_fikra", "target_act": base.get("target_act", act["id"]),
                             "target": ta["label"], "fikra_cited": fikra, "fikra_max": max(fset) if fset else None,
                             "relative": relative, "provenance": unit_provenance(act, art, u)})
            stats["missing_fikra"] += 1
            return
        live = [x for x in ta["units"] if x["fikra"] == fikra and x["status"] == "in_force"]
        removers = [a.get("law_no") for x in ta["units"] if x["fikra"] == fikra for a in x.get("annotations") or [] if a["kind"] in ("mulga", "iptal")]
        if not live and act["no"] in removers:
            stats["repealed_by_citing_act"] += 1
            return
        if not live and not (relative and fikra == u["fikra"]):
            rem = next(({"removed_by": removed_label(a), "date": a.get("date"), "how": a["label"]}
                        for x in ta["units"] if x["fikra"] == fikra
                        for a in x.get("annotations") or [] if a["kind"] in ("mulga", "iptal")), None)
            findings.append({**base, "kind": "ref_to_repealed_fikra", "target_act": base.get("target_act", act["id"]),
                             "target": ta["label"], "fikra_cited": fikra, "relative": relative,
                             "provenance": unit_provenance(act, art, u), "removal": rem})
            stats["ref_to_repealed_fikra"] += 1
            return
    if bent and len(bent) == 2:
        return  # "(bb) bendi": past (z) or an alt bent; numbering style varies
    if bent and re.search(r"\(\s*[A-ZÇĞİÖŞÜ]\s*\)\s*bend", base.get("cited") or ""):
        # "(C) bendi": a capital-letter list ("A. … B. … C. …"), which the
        # parser does not model
        stats["capital_bent_skipped"] += 1
        return
    if bent and ta.get("fikra_explicit"):
        pool = [x for x in ta["units"] if (fikra is None or x["fikra"] == fikra)]
        if fikra is None and relative:
            pool = [x for x in ta["units"] if x["fikra"] == u["fikra"]]
        letters = {x["bent"] for x in pool if x["bent"]}
        if letters and bent not in letters:
            findings.append({**base, "kind": "missing_bent", "target_act": base.get("target_act", act["id"]),
                             "target": ta["label"], "fikra_cited": fikra, "bent_cited": bent,
                             "bents_present": "".join(sorted(letters)), "relative": relative,
                             "provenance": unit_provenance(act, art, u)})
            stats["missing_bent"] += 1


if __name__ == "__main__":
    run("-v" in sys.argv)
