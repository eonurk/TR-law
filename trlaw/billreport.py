"""out/BILLS.md: the bill linter's coverage, backtest and results.

    python -m trlaw.billreport
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .bill import load
from .parse import ROOT

OUT = ROOT / "out"
VERB = {"add": "add (eklenmiş)", "amend": "amend (değiştirilmiş)", "repeal": "repeal (yürürlükten kaldırılmış)",
        "strike": "strike (çıkarılmış)", "reenact": "re-enact (yeniden düzenlenmiş)", "renumber": "renumber (teselsül / olarak)"}


def coverage() -> dict:
    laws = sorted(p.stem[4:] for p in (ROOT / "data" / "bills").glob("law-*.htm"))
    verbs, ops, unparsed, amending = Counter(), 0, 0, 0
    for no in laws:
        P = load(no)
        ops += len(P.ops)
        unparsed += len(P.unparsed)
        amending += bool(P.ops)
        verbs.update(o.verb for o in P.ops)
    return {"laws": len(laws), "first": laws[0], "last": laws[-1], "amending": amending, "ops": ops,
            "unparsed": unparsed, "verbs": verbs}


def md_escape(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def main() -> None:
    cov = coverage()
    bt = json.loads((OUT / "bill_backtest.json").read_text())
    summ = json.loads((OUT / "bills" / "summary.json").read_text())
    lean = {s["law"]: s for s in json.loads((OUT / "bills" / "lean_summary.json").read_text())} \
        if (OUT / "bills" / "lean_summary.json").exists() else {}
    L: list[str] = []
    L.append("# Bill linting")
    L.append("")
    L.append("Step 2 checks a law's amending operations against the corpus before they take effect. It reads the law text as")
    L.append("adopted by the Grand National Assembly, turns each amending sentence into operations, and checks them against the")
    L.append("consolidated corpus. Then it applies them to a model of the amended articles and checks the references in the new text")
    L.append("against that post-bill state. For laws with structural changes, the Lean kernel re-checks those verdicts against the same model.")
    L.append("")
    L.append("## Parser coverage")
    L.append("")
    L.append(f"{cov['laws']} laws fetched from tbmm.gov.tr (numbers {cov['first']}–{cov['last']}); {cov['amending']} amend other acts. "
             f"They contain {cov['ops']:,} operations, each a place in an act plus a verb:")
    L.append("")
    L.append("| verb | operations |")
    L.append("|---|---:|")
    for v, n in cov["verbs"].most_common():
        L.append(f"| {VERB.get(v, v)} | {n:,} |")
    L.append("")
    L.append(f"{cov['unparsed']} operative lines produced no operation (`Parsed.unparsed`).")
    L.append("")
    t = bt["totals"]
    L.append("## Backtest on laws the corpus has absorbed")
    L.append("")
    L.append("Once mevzuat.gov.tr consolidates a law, the amended provisions carry a mark that names the law and its article:")
    L.append("“(Değişik: 4/12/2025-7566/9 md.)” or a footnote. These marks are an independent record of what each article of the law did.")
    L.append(f"For the {len(bt['laws'])} laws of 2026 ({bt['laws'][0]}–{bt['laws'][-1]}), each parsed operation is matched against them:")
    L.append("")
    L.append("| | |")
    L.append("|---|---:|")
    L.append(f"| operations | {t['ops']} |")
    L.append(f"| traced to a mark from the same article of the law | {t['traced']} |")
    L.append(f"| traced to a mark from another article of the law | {t.get('traced_other_article', 0)} |")
    L.append(f"| no mark | {t['untraced']} |")
    L.append(f"| target has no article (tariff sections of 492) / outside the model | {t['no_article']} / {t['out_of_model']} |")
    L.append(f"| **precision** (operations confirmed by a mark) | **{bt['precision']:.1%}** |")
    L.append(f"| no mark, but the change is in the text (new wording present, struck wording gone) | {t.get('untraced_applied', 0)} |")
    L.append(f"| **confirmed** by a mark or by the text | **{bt.get('confirmed', 0):.1%}** |")
    L.append(f"| marks in the corpus from these laws | {t['marks']} |")
    L.append(f"| **recall** (marks explained by an operation) | **{bt['recall']:.1%}** |")
    L.append("")
    L.append("Most unmarked operations are ibare swaps that the editors applied without a “Değişik” mark: Law 7576 renamed")
    L.append("“Bakanlık” to “Genel Müdürlük” throughout 4915 and 2873, and mevzuat.gov.tr shows the new wording with no mark.")
    unv = [r for r in bt["rows"] if r["verdict"] == "untraced" and not r.get("applied")]
    if unv:
        L.append("The operations confirmed neither way, read by hand:")
        L.append("")
        for r in unv:
            note = UNVERIFIED_NOTES.get((r["law"], r["art"], r["item"]), "not yet explained")
            L.append(f"- {r['law']} MADDE {r['art']}{(' ' + r['item']) if r['item'] else ''}, {r['act']} {md_escape(r['place'])}: {note}")
    L.append("")
    unmarked = [r for r in summ["laws"] if (r.get("stats") or {}).get("ops")]
    pending = [r for r in unmarked if r.get("state") == "pending"]
    stale = [r for r in unmarked if r.get("state") != "pending"]
    L.append("## Laws not yet consolidated")
    L.append("")
    L.append("A law that has left no mark anywhere in the corpus, and was adopted shortly before the corpus was fetched, has not")
    L.append("been consolidated yet. For such a law the corpus is still its pre-bill state, so it can be linted as a bill. Of the")
    L.append(f"{len(summ['laws'])} fetched laws with no marks, most approve international agreements and amend nothing. These amend:")
    L.append("")
    L.append("| law | accepted | title | operations | errors | warnings | Lean |")
    L.append("|---|---|---|---:|---:|---:|---|")
    for r in pending:
        s = r["by_severity"]
        lv = lean.get(r["law"])
        lcell = f"`TRLaw.Bills.L{r['law']}`: {lv['pre_claims'] + lv['post_claims'] + lv['impact']} claims" if lv else ""
        L.append(f"| {r['law']} | {r['accepted']} | {md_escape(r['title'][:70])} | {r['stats']['ops']} | "
                 f"{s.get('error', 0)} | {s.get('warning', 0)} | {lcell} |")
    L.append("")
    if stale:
        L.append("Older laws with no marks were linted too, but against today's corpus rather than the one they amended, so their")
        L.append("findings describe what has changed since:")
        L.append("")
        for r in stale:
            res = json.loads((OUT / "bills" / f"law-{r['law']}.json").read_text())
            fs = [f for f in res["findings"] if f["severity"] != "info"]
            notes = [f for f in res["findings"] if f["severity"] == "info"]
            what = ("; ".join(f"`{f['kind']}` {md_escape(f['message'])}" for f in fs[:3])
                    or ("no findings; note: " + "; ".join(md_escape(f["message"]) for f in notes[:2]) if notes else "no findings"))
            L.append(f"- **{r['law']}** ({r['accepted']}, {md_escape(r['title'][:60])}): {what}")
        L.append("")
    for r in pending:
        res = json.loads((OUT / "bills" / f"law-{r['law']}.json").read_text())
        L.append(f"### Law {r['law']}: {md_escape(res['title'])}")
        L.append("")
        L.append("| article | verb | act | place | steps |")
        L.append("|---|---|---|---|---|")
        for o, st in zip(res["ops"], res["steps"]):
            steps = ", ".join(s[0] for s in st["steps"]) or "-"
            L.append(f"| {o['bill_article']}{(' ' + o['item']) if o['item'] else ''} | {o['verb']} | {o['act'] or '?'} | "
                     f"{md_escape(o['place'])} | {steps} |")
        L.append("")
        if res["findings"]:
            L.append("Findings:")
            L.append("")
            for f in res["findings"]:
                L.append(f"- **{f['severity']}** `{f['kind']}`"
                         + (f" (MADDE {f['bill_article']})" if f.get("bill_article") else "") + f": {md_escape(f['message'])}")
                if f.get("clause"):
                    L.append(f"  > {md_escape(f['clause'][:300])}")
            L.append("")
        else:
            L.append("No findings.")
            L.append("")
        if res["newtext_refs"]:
            L.append("References in the new text, looked up after the bill:")
            L.append("")
            for x in res["newtext_refs"]:
                v = x.get("verdict_sub") or x["verdict"]
                L.append(f"- “{md_escape(x['cited'])}” → {x['tgt']} {x['code']}: {v}")
            L.append("")
    demo = OUT / "bills" / "law-DEMO.json"
    if demo.exists():
        res = json.loads(demo.read_text())
        lv = lean.get("DEMO", {})
        L.append("## A bill with errors in it")
        L.append("")
        L.append("Enacted laws are mostly clean, as they should be. To show what the linter catches, `examples/law-DEMO.htm` is a short")
        L.append("bill written for this repository: it is **not** a text submitted to the Assembly. It amends real provisions of the")
        L.append("Public Procurement Law (4734). Five of its articles each contain one drafting error of a kind that does reach")
        L.append("enacted texts: renumbering under existing references, wording that an earlier law already changed, a number")
        L.append("that is taken, a repeal of something already repealed, and a self-reference to an article the bill lacks.")
        L.append("Article 6 is a correct amendment, as a control.")
        L.append("")
        L.append("| | article | finding |")
        L.append("|---|---|---|")
        for f in res["findings"]:
            if f["severity"] == "info":
                continue
            arts = f.get("bill_article") or ", ".join(str(x) for x in f.get("bill_articles") or []) or "-"
            L.append(f"| {f['severity']} | {arts} | `{f['kind']}`: {md_escape(f['message'])} |")
        L.append("")
        ok = sorted({o["bill_article"] for o in res["ops"]} - {f.get("bill_article") for f in res["findings"]}
                    - {a for f in res["findings"] for a in (f.get("bill_articles") or [])})
        shifted = [x for x in res["impact"] if x["after"] == "shifted"]
        to4 = [x for x in shifted if x["article"] == "madde 10" and x["fikra"] == 4]
        outside = sorted({x["src"] for x in to4 if x["src"] != "K-4734-5"})
        L.append(f"No finding for article {', '.join(map(str, ok)) or '-'} (the control). The {len(shifted)} shifted references keep")
        L.append(f"their numbers. After the bill, “10 uncu maddenin dördüncü fıkrası” in {len(to4)} provisions ({len(outside)} other acts")
        L.append("among them, mostly procurement regulations) would name the fıkra the bill inserts, not the list of exclusion grounds")
        L.append("they mean. None of this is a syntax error, and nothing in the bill's own text shows it.")
        L.append("")
        if lv:
            L.append(f"`lean/TRLaw/Bills/LDEMO.lean` proves these in the kernel: {lv['pre_faults']} pre-bill faults (`pre_faults_ok`),")
            L.append(f"the missing bent in the new text (`post_faults`), and {lv['impact']} broken references, {lv['moved']} of them moved")
            L.append("(`impact_ok`). Wording (`ibare_not_found`) and the bill's own article numbers are checked in Python only.")
            L.append("")
    L.append("## Findings the linter can report")
    L.append("")
    L.append("| kind | meaning |")
    L.append("|---|---|")
    for k, m in KINDS:
        L.append(f"| `{k}` | {m} |")
    L.append("")
    L.append("## Limits")
    L.append("")
    L.append("- **Only enacted texts so far.** The law texts come from tbmm.gov.tr's list of adopted laws. Committee reports")
    L.append("  (*sıra sayısı*) can be fetched (`python -m trlaw.billfetch reports`), but they are PDFs with page furniture and")
    L.append("  are not parsed yet.")
    L.append("- **Consolidated laws can't be linted retroactively.** Once a law is merged, its old wording is gone from the corpus;")
    L.append("  there is no history of earlier versions to roll back to.")
    L.append("- **Sentence-level and wording changes** are checked against the text, but the post-bill model is structural:")
    L.append("  articles, fıkras and bents. A reference into a sentence the bill rewrites is checked only down to its fıkra.")
    L.append("- **Annexes and tariff sections** (cetvel, liste, 492's tariffs) are recognised but not modelled.")
    (OUT / "BILLS.md").write_text("\n".join(L) + "\n")
    print("wrote", OUT / "BILLS.md")


# operations the backtest can confirm neither by a mark nor by the text, checked by hand
UNVERIFIED_NOTES = {
    ("7574", 28, ""): "correct parse; the law puts this article into force on 1/1/2027, so the corpus does not show it yet",
    ("7576", 28, "(3) a)"): "correct parse; Law 7584 (art. 22) later rewrote the whole fıkra, so the wording 7576 put in is gone",
}

KINDS = [
    ("act_unresolved", "a cited act is not in the corpus, or its number and date match no act"),
    ("act_name_mismatch", "the number names a different act than the title the bill gives"),
    ("target_missing", "the article, fıkra or bent the operation names does not exist"),
    ("already_repealed", "the bill repeals something already repealed or annulled"),
    ("target_repealed", "the bill amends text that is no longer in force (and does not say “mülga”)"),
    ("reenact_in_force", "“yeniden düzenlenmiş” on a provision that is in force"),
    ("mulga_claim_mismatch", "the bill calls a place repealed, the corpus has it in force"),
    ("sentence_out_of_range", "the bill names a sentence past the end of the provision"),
    ("ibare_not_found", "the quoted wording to replace or strike is not in the place named"),
    ("ibare_elsewhere", "the quoted wording is not in the place named, but is elsewhere in the article"),
    ("ibare_ambiguous", "“ibaresi” (one occurrence) but the wording occurs several times"),
    ("anchor_missing", "the “… sonra gelmek üzere” anchor is not there"),
    ("added_number_taken", "an added article's number already exists, or the bill adds it twice"),
    ("added_number_gap", "an added article skips numbers"),
    ("added_bent_letter", "an added bent's letter does not follow the fıkra's lettering"),
    ("added_bent_collision", "an added bent reuses a letter with no renumbering stated"),
    ("newtext_dangling", "the new text cites an article that does not exist after the bill"),
    ("newtext_ref_repealed", "the new text cites an article repealed (possibly by this bill)"),
    ("newtext_sub_missing", "the new text cites a fıkra or bent that does not exist after the bill"),
    ("newtext_outdated_term", "the new text names an abolished institution"),
    ("impact_repealed", "a reference in force elsewhere in the corpus cites what the bill repeals"),
    ("impact_shifted", "a reference in force cites a fıkra number that, after the bill, is a different fıkra"),
    ("bill_self_ref", "the entry-into-force article names an article the bill does not have"),
    ("conflicting_ops", "two articles of the bill repeal and amend the same place"),
]


if __name__ == "__main__":
    main()
