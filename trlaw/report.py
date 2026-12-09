"""Write out/REPORT.md from the checker's output.

    python -m trlaw.report
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date

from .parse import ROOT

OUT = ROOT / "out"
TUR = {"K": 1, "KHK": 4, "CBK": 19, "T": 2, "CBY": 21, "KY": 7, "MK": 5}
TYPE_NAME = {
    "K": "Laws (Kanun)", "KHK": "Decree-laws (KHK)", "CBK": "Presidential decrees (CBK)",
    "T": "Bylaws (Tüzük)", "CBY": "Presidential / Council of Ministers regulations",
    "KY": "Agency & university regulations",
}
CORE = ("K", "KHK", "CBK", "T", "CBY")


def link(aid: str | None, label: str | None = None) -> str:
    if not aid or aid.count("-") != 2:
        return label or aid or "?"
    t, no, ter = aid.split("-")
    url = f"https://www.mevzuat.gov.tr/mevzuat?MevzuatNo={no}&MevzuatTur={TUR.get(t, 1)}&MevzuatTertip={ter}"
    return f"[{label or aid}]({url})"


def short(s: str | None, n: int = 70) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def md(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def quote(ctx: str, cited: str, n: int = 260) -> str:
    ctx = " ".join(ctx.split())
    i = ctx.find(cited)
    if i >= 0 and len(ctx) > n:
        lo = max(0, i - n // 2)
        ctx = ("…" if lo else "") + ctx[lo:lo + n] + ("…" if lo + n < len(ctx) else "")
    if i >= 0:
        ctx = ctx.replace(cited, f"**{cited}**", 1)
    return md(ctx)


def where(f: dict) -> str:
    s = f["article"]
    if f.get("fikra"):
        s += f" ({f['fikra']})"
    if f.get("bent"):
        s += f" ({f['bent']})"
    return s


def prov(f: dict) -> str:
    p = f.get("provenance") or {}
    return md(f"{p.get('introduced_by', '?')}, {p.get('date') or '?'}")


def repealer(r: dict | None) -> str:
    v = (r or {}).get("removed_by") or ""
    return "not recorded" if (not v or "None" in v) else v


def annulled(f: dict) -> bool:
    """Annulled by the Constitutional Court (İptal), not repealed (Mülga)."""
    if f["kind"] == "ref_to_annulled":
        return True
    return f["kind"] == "ref_to_repealed_fikra" and ((f.get("removal") or {}).get("how") or "").startswith("İptal")


def kind_shown(f: dict) -> str:
    return "annulled" if annulled(f) else f["kind"]


def bucket(f: dict) -> str:
    if f.get("in_dayanak"):
        return "legal basis (dayanak)"
    if f.get("in_yururluk"):
        return "entry into force (yürürlük)"
    if f.get("in_gecici"):
        return "transitional (geçici)"
    return "operative"


# Agency-regulation candidates read by hand against mevzuat.gov.tr (see README)
KY_REVIEW = {
    ("KY-10434-5", "madde 12"): "Holds. Art. 10 has one fıkra listing three inspections; the renewal inspection meant is bent (b).",
    ("KY-10676-5", "madde 47"): "Broke later. Art. 11 was rewritten with its title on 6/9/2019 and now has two fıkras.",
    ("KY-12875-5", "madde 12"): "Holds. Art. 6's list runs a, b, c, ç; the convictions meant are in (ç). The drafters skipped ç.",
    ("KY-13574-5", "madde 55"): "Broke later. Art. 2 was rewritten on 31/12/2025 and now lists two agreements, (a) and (b).",
    ("KY-13833-5", "geçici madde 7"): "Broke later. Added on 10/5/2015; Art. 38 was rewritten as a single fıkra on 24/12/2016.",
    ("KY-13948-5", "madde 3"): "Repealed rather than missing. The consolidated 2547 prints Art. 7's bents after (d) as “(1)”, “(2)”; "
                              "the first of them, (e), was repealed by KHK 703 in 2018. This legal-basis article cites it.",
    ("KY-15376-5", "madde 31"): "Holds. Art. 30 has one fıkra.",
    ("KY-21337-5", "madde 12"): "Holds. Art. 8 has one fıkra.",
    ("KY-34455-5", "madde 11"): "Holds. Art. 78 has three fıkras.",
}


def main():
    F = [json.loads(line) for line in (OUT / "findings.jsonl").read_text().splitlines() if line.strip()]
    S = json.loads((OUT / "stats.json").read_text())
    st = S["stats"]
    lean = json.loads((OUT / "lean_summary.json").read_text()) if (OUT / "lean_summary.json").exists() else {}
    acts_by_type = Counter()
    for p in (ROOT / "data" / "parsed").glob("*.json"):
        acts_by_type[p.name.split("-")[0]] += 1

    core = [f for f in F if f["act"].split("-")[0] in CORE]
    agency = [f for f in F if f["act"].split("-")[0] == "KY"]
    by_kind = Counter(kind_shown(f) for f in core)
    by_kind_ky = Counter(kind_shown(f) for f in agency)

    L: list[str] = []
    w = L.append
    w("# Cross-reference check of Turkish legislation")
    w("")
    w(f"Generated {date.today().isoformat()} from the consolidated texts on mevzuat.gov.tr. "
      "Every reference below links to the act on mevzuat.gov.tr, so each finding can be checked against the source.")
    w("")
    w("## Headline")
    w("")
    w("| | |")
    w("|---|---|")
    w(f"| Acts parsed | {sum(acts_by_type.values()):,} ({', '.join(f'{acts_by_type[t]:,} {t}' for t in ('K', 'KHK', 'CBK', 'T', 'CBY', 'KY') if acts_by_type[t])}) |")
    w(f"| Articles | {S['articles']:,} |")
    w(f"| Article references extracted | {st['refs_total']:,} |")
    w(f"| …resolved to a specific act and checked | {st['refs_resolved_act']:,} |")
    if lean:
        w(f"| …article-level verdicts re-checked in Lean against the article tables | {lean['claims_total']:,} claims over {lean['acts']:,} cited acts |")
    w("")
    w("Findings, core legislation (laws, decree-laws, presidential decrees, bylaws, presidential and Council of Ministers regulations) "
      "and agency regulations shown separately because their texts are less carefully consolidated:")
    w("")
    w("| Finding | Core | Agency regs |")
    w("|---|---:|---:|")
    labels = [
        ("dangling_ref", "Cites an article that does not exist"),
        ("missing_fikra", "Cites a paragraph (fıkra) that does not exist"),
        ("missing_bent", "Cites a clause (bent) that does not exist"),
        ("ambiguous_same", "“aynı Kanun” points at the wrong act"),
        ("ref_to_repealed", "Cites a repealed article"),
        ("ref_to_repealed_fikra", "Cites a repealed paragraph"),
        ("annulled", "Cites an article or paragraph annulled by the Constitutional Court"),
        ("ref_to_repealed_act", "Cites a repealed law"),
        ("old_act_name", "Cites an act under a superseded name"),
        ("name_number_conflict", "Cited number and title belong to different acts"),
        ("outdated_term", "Names an institution that no longer exists"),
    ]
    for k, lab in labels:
        w(f"| {lab} | {by_kind[k]:,} | {by_kind_ky[k]:,} |")
    w("")

    # ---------------------------------------------------------------- 1
    w("## 1. References to provisions that do not exist")
    w("")
    w("After the scope rules below (Section 8), the consolidated corpus has very few references to provisions "
      "that never existed. Every candidate in the core legislation was checked by hand against the source text. "
      "The ones listed here hold.")
    w("")
    hard, seen = [], {}
    for f in core:
        if f["kind"] in ("dangling_ref", "missing_fikra", "missing_bent", "ambiguous_same"):
            k = (f["act"], f["article"], f.get("fikra"), f["cited"], f["kind"])
            if k in seen:
                seen[k]["_targets"].append(f.get("target"))
                continue
            f = dict(f, _targets=[f.get("target")])
            seen[k] = f
            hard.append(f)
    for f in sorted(hard, key=lambda f: (f["kind"], f["act"])):
        w(f"### {link(f['act'])} {where(f)} → {' and '.join(f['_targets'])} of {link(f.get('target_act'))}")
        w("")
        w(f"*{md(short(f['act_title'], 140))}*")
        w("")
        w(f"> {quote(f['context'], f['cited'])}")
        w("")
        if f["kind"] == "missing_fikra":
            w(f"Cites fıkra {f.get('fikra_cited')}; the article has {f.get('fikra_max')}.")
        elif f["kind"] == "missing_bent":
            w(f"Cites bent ({f.get('bent_cited')}); fıkra {f.get('fikra_cited') or 1} has bents "
              f"{', '.join(sorted(f.get('bents_present') or '', key=lambda c: 'abcçdefgğhıijklmnoöprsştuüvyz'.find(c)))}.")
        elif f["kind"] == "ambiguous_same":
            gone = (" Those articles are no longer in the consolidated text of that act either, so under both readings "
                    "the provision points at nothing.") if f.get("likely_meant_gone") else ""
            w(f"“aynı Kanun” (“the same Law”) grammatically means the act named just before, {link(f['target_act'])}, which has no "
              f"{' or '.join(f['_targets'])}. The articles meant are {link(f['likely_meant'])}'s ({md(short(f.get('likely_meant_title'), 60))}), "
              f"named earlier in the same sentence.{gone}")
        elif f["kind"] == "dangling_ref":
            w(f"{link(f['target_act'])} has no {f['target']} (highest {f.get('target_max')}).")
        w(f"Text written by: {prov(f)}.")
        w("")
    ky_hard = [f for f in agency if f["kind"] in ("dangling_ref", "missing_fikra", "missing_bent")]
    if ky_hard:
        w("### Agency and university regulations")
        w("")
        w(f"The {len(ky_hard)} candidates in agency regulations were also read against the source text. "
          "“Broke later” means the citing text was right when written and a later amendment to its target removed what it cites.")
        w("")
        w("| Regulation | Provision | Cites | Verdict |")
        w("|---|---|---|---|")
        for f in sorted(ky_hard, key=lambda f: f["act"]):
            v = KY_REVIEW.get((f["act"], f["article"]), "not reviewed")
            w(f"| {link(f['act'], short(f['act_title'], 60))} | {f['article']}({f.get('fikra') or 1}) | "
              f"{md(f['cited'])} → {link(f['target_act'], f['target_act'])} {f['target']} | {md(v)} |")
        w("")

    # ---------------------------------------------------------------- 2
    rep = [f for f in core if f["kind"] in ("ref_to_repealed", "ref_to_repealed_fikra") and not annulled(f)]
    w("## 2. References to repealed provisions")
    w("")
    w(f"{len(rep):,} references in the core legislation point at an article or paragraph marked *Mülga* (repealed). "
      "Some are harmless: a transitional or entry-into-force clause naming an article that has since been repealed. "
      "Others leave an operative rule, or a regulation's stated legal basis, hanging.")
    w("")
    bc = Counter(bucket(f) for f in rep)
    tl = Counter(f.get("timeline") or "unknown" for f in rep)
    w("| Where the reference sits | Count |")
    w("|---|---:|")
    for b in ("operative", "legal basis (dayanak)", "transitional (geçici)", "entry into force (yürürlük)"):
        w(f"| {b} | {bc[b]:,} |")
    w("")
    w(f"Timeline: **{tl['broke_later']:,}** were valid when written and broke when the target was later repealed; "
      f"**{tl['born_broken']:,}** were already broken on the day they were written (the target had been repealed earlier); "
      f"{tl['unknown']:,} lack a date on one side.")
    w("")
    rb = Counter(repealer(f.get("removal")) for f in rep)
    w("Acts whose repeals left the most references behind:")
    w("")
    w("| Repealing act | References left pointing at repealed text |")
    w("|---|---:|")
    for k, n in rb.most_common(12):
        w(f"| {md(k)} | {n:,} |")
    w("")
    ib = Counter((f.get("provenance") or {}).get("introduced_by") for f in rep if f.get("timeline") == "born_broken")
    w("Acts that wrote references to provisions already repealed at the time (born broken):")
    w("")
    w("| Introducing act | Born-broken references |")
    w("|---|---:|")
    for k, n in ib.most_common(12):
        w(f"| {md(k)} | {n:,} |")
    w("")
    basis = [f for f in rep if f.get("in_dayanak")]
    if basis:
        w("### Legal basis (dayanak) clauses citing repealed provisions")
        w("")
        w("A regulation must rest on a provision in force. These state their basis as a provision that is gone.")
        w("")
        w("| Act | Article | Cites | Repealed by | Context |")
        w("|---|---|---|---|---|")
        for f in sorted(basis, key=lambda f: f["act"]):
            r = f.get("removal") or {}
            w(f"| {link(f['act'], short(f['act_title'], 50))} | {where(f)} | {f['target']} of {link(f['target_act'])} | "
              f"{md(repealer(r))} {md(r.get('date') or '')} | {quote(f['context'], f['cited'], 160)} |")
        w("")
    w("### Examples in operative provisions")
    w("")
    ops = [f for f in rep if bucket(f) == "operative"]

    def d(s):
        try:
            p = s.replace(".", "/").split("/")
            return (int(p[2]), int(p[1]), int(p[0]))
        except Exception:
            return (0, 0, 0)

    ops.sort(key=lambda f: (f.get("timeline") != "born_broken", -d((f.get("provenance") or {}).get("date") or "")[0]))
    w("| Act | Article | Cites | Repealed by | Written by | Context |")
    w("|---|---|---|---|---|---|")
    for f in ops[:40]:
        r = f.get("removal") or {}
        tgt = f["target"] + (f" ({f['fikra_cited']})" if f.get("fikra_cited") else "")
        w(f"| {link(f['act'], short(f['act_title'], 45))} | {where(f)} | {tgt} of {link(f['target_act'])} | "
          f"{md(repealer(r))} {md(r.get('date') or '')} | {prov(f)} | {quote(f['context'], f['cited'], 150)} |")
    w("")
    w(f"All {len(rep):,} are in `out/findings.jsonl`.")
    w("")

    # ---------------------------------------------------------------- 3
    an = [f for f in core if annulled(f)]
    an_ky = [f for f in agency if annulled(f)]
    w("## 3. References to provisions the Constitutional Court annulled")
    w("")
    w(f"{len(an):,} references in the core legislation (and {len(an_ky):,} in agency regulations) point at an article or paragraph "
      "the Anayasa Mahkemesi annulled (*İptal*). An annulled provision is void; unless the legislature writes a replacement, "
      "a reference to it points at nothing. The date given is the one in the annotation, normally the Court's decision; "
      "many annulments take effect months after the decision is published, so some of these were still live when the text was checked.")
    w("")
    bc = Counter(bucket(f) for f in an)
    tl = Counter(f.get("timeline") or "unknown" for f in an)
    w("| Where the reference sits | Count |")
    w("|---|---:|")
    for b in ("operative", "legal basis (dayanak)", "transitional (geçici)", "entry into force (yürürlük)"):
        w(f"| {b} | {bc[b]:,} |")
    w("")
    if tl["born_broken"] or tl["broke_later"]:
        w(f"Timeline: **{tl['broke_later']:,}** were written before the annulment; **{tl['born_broken']:,}** after it; "
          f"{tl['unknown']:,} lack a date on one side.")
        w("")
    w("| Act | Article | Cites | Annulled | Written by | Context |")
    w("|---|---|---|---|---|---|")
    for f in sorted(an, key=lambda f: (bucket(f) != "operative", f["act"], f["article"])):
        r = f.get("removal") or {}
        tgt = f["target"] + (f" ({f['fikra_cited']})" if f.get("fikra_cited") else "")
        w(f"| {link(f['act'], short(f['act_title'], 45))} | {where(f)} | {tgt} of {link(f['target_act'])} | "
          f"{md(r.get('date') or '')} | {prov(f)} | {quote(f['context'], f['cited'], 150)} |")
    w("")

    # ---------------------------------------------------------------- 4
    ra = [f for f in core if f["kind"] == "ref_to_repealed_act"]
    w("## 4. References to repealed laws")
    w("")
    w(f"{len(ra):,} references cite a law by number where that number is on mevzuat.gov.tr's list of repealed laws "
      "and no law in force has the same number.")
    w("")
    tc = Counter((f["target_act"], f.get("target_title")) for f in ra)
    w("| Repealed law | Times cited |")
    w("|---|---:|")
    for (t, title), n in tc.most_common(15):
        w(f"| {md(t)} {md(short(title, 70))} | {n} |")
    w("")
    w("| Act | Article | Context |")
    w("|---|---|---|")
    for f in sorted(ra, key=lambda f: -d((f.get("provenance") or {}).get("date") or "")[0])[:20]:
        w(f"| {link(f['act'], short(f['act_title'], 50))} | {where(f)} | {quote(f['context'], f['cited'], 170)} |")
    w("")

    # ---------------------------------------------------------------- 5
    nm = [f for f in core if f["kind"] in ("old_act_name", "name_number_conflict")]
    if nm:
        w("## 5. Acts cited under another name")
        w("")
        w("`old_act_name`: the act was renamed and the citing text kept the old title (the rename is recorded in a footnote on the act). "
          "`name_number_conflict`: the cited number belongs to a different act and no rename is on record. Usually the number was reused "
          "in another Düstur series and the act meant is no longer listed.")
        w("")
        w("| Kind | Act | Article | Cited as | Number belongs to |")
        w("|---|---|---|---|---|")
        for f in nm:
            w(f"| {f['kind']} | {link(f['act'])} | {where(f)} | {md(short(f.get('cited_name'), 60))} | "
              f"{link(f['target_act'], short(f.get('target_title'), 60))} |")
        w("")

    # ---------------------------------------------------------------- 6
    ot = [f for f in core if f["kind"] == "outdated_term"]
    w("## 6. Institutions that no longer exist")
    w("")
    w(f"{len(ot):,} mentions of abolished or renamed institutions remain in force in the core legislation: the Council of Ministers "
      "and the Prime Ministry (abolished 2018), the State Planning Organisation, the State Security Courts, renamed ministries and so on. "
      "Most of these are kept working by blanket redirect clauses ('… yapılan atıflar … yapılmış sayılır'), e.g. KHK 703 Art. 218 "
      "redirecting references to the Council of Ministers. Such a clause makes the text work, but it is still out of date. "
      f"The checker found {len(json.loads((OUT / 'atif_clauses.json').read_text())):,} redirect clauses (`out/atif_clauses.json`).")
    w("")
    tt = Counter(f["term"] for f in ot)
    clauses = {}
    for f in ot:
        if f.get("saving_clauses") and f["term"] not in clauses:
            clauses[f["term"]] = f["saving_clauses"]
    w("| Term | Mentions in force | Abolished / renamed | Redirect clause found |")
    w("|---|---:|---|---|")
    info = {}
    for f in ot:
        info.setdefault(f["term"], (f.get("abolished"), f.get("abolished_by"), f.get("replacement")))
    for t, n in tt.most_common(20):
        a, ab, repl = info[t]
        cl = clauses.get(t) or []
        cl_s = (", ".join(link(c.split(" ", 1)[0], c) for c in cl[:2]) + (f" +{len(cl) - 2}" if len(cl) > 2 else "")) if cl else "none found"
        w(f"| {md(t)} | {n:,} | {md(str(a or ''))} {md(ab or '')} → {md(repl or '')} | {cl_s} |")
    w("")
    oa = Counter(f["act"] for f in ot)
    w("Acts with the most mentions: " + ", ".join(f"{link(a)} ({n})" for a, n in oa.most_common(10)) + ".")
    w("")

    # ---------------------------------------------------------------- 7
    w("## 7. What the Lean layer checks, and what it does not")
    w("")
    if lean:
        w(f"For each of the {lean['acts']:,} acts that is cited, `lean/TRLaw/Gen/` holds the act's table of articles (in force, repealed, annulled) "
          f"and the list of every resolved reference into it with its verdict ({', '.join(f'{v:,} {k}' for k, v in lean['claims'].items())}). "
          "A theorem per act, `a_<id>_refs_checked : a_<id>.check a_<id>_claims = true`, is closed by `decide +kernel`. "
          "The kernel itself re-checks every verdict against the table, so a verdict that disagrees with the table fails the build. "
          "`Act.check_sound` (TRLaw/Kernel.lean) proves that a passing check means each claim's verdict is the one the table gives. "
          "`#print axioms` on these theorems lists only `propext`: no `sorry`, and no `Lean.ofReduceBool`, so the compiled evaluator is not trusted.")
    w("")
    w("The check has caught real inconsistencies. When the agency regulations were added, the build failed on "
      "one table: an agency regulation (KY-8182) embeds a second document numbered from “MADDE 1” again. The extractor "
      "had resolved references against the first copy of each article number, while the table marked a number in force "
      "if any copy was. The parser now treats a restart of the numbering as an embedded document, and both sides read the same table.")
    w("")
    w("What this does *not* prove. The tables and the claims both come from the same Python parse of the same texts, so the "
      "check is a consistency check between two parts of the pipeline, not a proof that a finding is right. In particular:")
    w("")
    w("- that the parser read the article tables correctly from the HTML (a misread table is accepted as it is);")
    w("- that a reference was read correctly and tied to the right act and article;")
    shown = Counter(f["kind"] for f in F)
    outside = [(k, shown[k]) for k in ("ref_to_repealed_act", "ref_to_repealed_fikra", "missing_fikra", "missing_bent",
                                       "old_act_name", "ambiguous_same", "name_number_conflict", "outdated_term") if shown[k]]
    w("- the findings that are not article-level verdicts, which have no Lean counterpart: "
      + ", ".join(f"`{k}` ({n:,})" for k, n in outside) + ".")
    w("")
    w("How many findings are right is a separate question, answered by reading a random sample against the source: "
      "`python -m trlaw.precision sample` draws it, `python -m trlaw.precision score` scores it (see the README, Measured precision).")
    w("")

    # ---------------------------------------------------------------- 8
    w("## 8. How references were resolved, and what was skipped")
    w("")
    w("Turkish legislation names the owner of an article through the genitive case: “5510 sayılı Kanunun **4 üncü maddesi**”. "
      "A bare “12 nci madde” is this act's own article, but “5510 sayılı Kanuna göre 12 nci madde” is not. Rules applied:")
    w("")
    w("* The owner is the nearest genitive naming in the same sentence (within 100 characters), or the one carried from a "
      "list introduction (“506 sayılı Kanunun; a) 24 üncü maddesi …”), or chained through list glue from the previous reference.")
    w("* A non-genitive mention of another act, or a genitive already taken by another noun (“Kanununun … hükümlerine tabi”), "
      "blocks the default; such references are skipped, not guessed.")
    w("* “aynı Kanun” is the latest act of the same kind; anaphora (“anılan 359 uncu madde”) is skipped.")
    w("* Quoted text (wording inserted into or removed from another act) is masked. Articles whose job is to amend or repeal "
      "other acts are skipped.")
    w("* Statute abbreviations (TCK, TTK, VUK, …) resolve to their acts; a regulation's “Kanun” resolves through its "
      "definitions article.")
    w("* A text cannot cite an act enacted after it was written; a cited “tarihli ve N sayılı” date must match the act "
      "(law numbers repeat across Düstur series).")
    w("* A reference that names something done under a provision (“… maddesi ile ihdas edilen kadrolar”, “… kapsamında ilan edilen "
      "olağanüstü hal”) is a historical mention and is not reported when the provision is later repealed.")
    w("* Articles marked “Mülga …; Yeniden düzenleme …” are in force. References inside “30 ila 54 üncü maddeler” do not fail "
      "for a gap inside the range. Numbering gaps that come from articles merged into other acts are not reported.")
    w("* “3/c maddesi” is article 3, bent (c), not an added article 3/C. Citations of capital-letter lists (“(C) bendi”) "
      "are not checked. A list that follows “Aşağıdaki hükümler … yürürlükten kaldırılmıştır:” is part of the repeal.")
    w("* An institution's old name inside the name of a numbered document (“178 sayılı Maliye Bakanlığının Teşkilat ve "
      "Görevleri Hakkında KHK”, “2005/9913 sayılı Bakanlar Kurulu Kararı”) is historical and not counted as outdated.")
    w("")
    skipped = {k: v for k, v in st.items() if k.startswith("refs_unresolved_") or k in (
        "refs_skipped_amendatory", "implausible_self", "implausible_scope", "target_in_gap", "parse_suspect",
        "range_inner_gone", "repealed_by_citing_act", "suffix_as_subdivision", "ok_intentional_mulga",
        "relative_skipped_ambiguous", "target_amending_act_missing", "regulation_bare_beyond_end", "carried_kind_ambiguous",
        "ok_historical_mention", "slash_means_bent", "capital_bent_skipped", "fikra_means_item",
        "outdated_term_historical_name")}
    w("| Skipped / not reported | Count |")
    w("|---|---:|")
    for k, v in sorted(skipped.items(), key=lambda kv: -kv[1]):
        w(f"| `{k}` | {v:,} |")
    w("")
    (OUT / "REPORT.md").write_text("\n".join(L) + "\n")
    print(f"wrote {OUT / 'REPORT.md'} ({len(L)} lines)")


if __name__ == "__main__":
    main()
