"""Generate a Lean module that proves a bill's lint verdicts.

For law/bill NNNN this writes lean/TRLaw/Bills/LNNNN.lean with:

* `pre : World`: every act the bill touches or its claims look into, as the
  corpus has it before the bill: all article codes with their status, and the
  fıkra/bent structure of the articles that matter (touched or looked into);
* `ops : List Op`: the bill's structural steps, in order (from `lint`);
* `post := applyAll pre ops`;
* claims, each proved by kernel evaluation (`decide +kernel`):
  - `preClaims`: what the operations take for granted (targets in force,
    anchors there, new article numbers free), on `pre`;
  - `postClaims`: references written in the bill's new text, on `post`;
  - `impactBefore`/`impactAfter`/`impactMoved`: references already in the
    corpus into provisions the bill changes: in force before, and repealed,
    missing or pointing at a different (moved) fıkra after.

Positions, not letters, are claimed: `lint` turns bent letters into positions
with each fıkra's own letter scheme. Before writing, the steps are replayed in
a Python mirror of `Op.apply`/`Art.lookup`, so a disagreement between the
linter and the kernel shows up here with a readable message.

    python -m trlaw.billlean 7599 [more numbers]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .billcheck import ST, Resolver, lint, pre_article
from .parse import ROOT, code_label

BILLS_DIR = ROOT / "lean" / "TRLaw" / "Bills"


def rows_with_comments(rows: list[tuple[str, str | None]]) -> str:
    """List elements, one per line; the separating comma goes before any
    trailing comment, or the comment would swallow it."""
    out = []
    for k, (lit, com) in enumerate(rows):
        sep = "," if k < len(rows) - 1 else ""
        out.append(f"  {lit}{sep}" + (f"  -- {com}" if com else ""))
    return "\n".join(out)


def lean_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def comment(s: str) -> str:
    return " ".join(str(s).replace("-/", "- /").replace("/-", "/ -").split())


# --------------------------------------------------------------------------
# Python mirror of lean/TRLaw/BillKernel.lean

def m_newfk(n):
    return [0, "resolves", ["resolves"] * n]


def m_apply(world, step):
    kind, i, c = step[0], step[1], step[2]
    arts = world[i]
    art = next((a for a in arts if a[0] == c), None)
    if kind == "setArt":
        new = [c, "resolves", [m_newfk(n) for n in step[3]]]
        if art is not None:
            arts[arts.index(art)] = new
        else:
            arts.append(new)
        return
    if art is None:
        return
    if kind == "repealArt":
        art[1] = "repealed"
        return
    fks = art[2]
    if fks is None:
        return
    if kind == "addFikras":
        p = step[3]
        fks[p:p] = [m_newfk(n) for n in step[4]]
        return
    k = step[3]
    if not (1 <= k <= len(fks)):
        return
    f = fks[k - 1]
    if kind == "replaceFikra":
        f[1], f[2] = "resolves", ["resolves"] * step[4]
    elif kind == "repealFikra":
        f[1] = "repealed"
    elif kind == "addBents":
        p, n = step[4], step[5]
        f[2][p:p] = ["resolves"] * n
    elif kind == "repealBent":
        b = step[4]
        if 1 <= b <= len(f[2]):
            f[2][b - 1] = "repealed"


def m_lookup(world, i, c, fk, b):
    art = next((a for a in world[i] if a[0] == c), None)
    if art is None:
        return "missing"
    if fk == 0 or art[1] != "resolves":
        return art[1]
    if art[2] is None:
        return None
    if not (1 <= fk <= len(art[2])):
        return "missing"
    f = art[2][fk - 1]
    if b == 0 or f[1] != "resolves":
        return f[1]
    return f[2][b - 1] if 1 <= b <= len(f[2]) else "missing"


def m_origin(world, i, c, fk):
    art = next((a for a in world[i] if a[0] == c), None)
    if art is None or art[2] is None or not (1 <= fk <= len(art[2])):
        return None
    return art[2][fk - 1][0]


# --------------------------------------------------------------------------

LEAN_STEP = {"addArt": "setArt", "replaceArt": "setArt", "repealArt": "repealArt", "addFikras": "addFikras",
             "replaceFikra": "replaceFikra", "repealFikra": "repealFikra", "addBents": "addBents",
             "repealBent": "repealBent"}


def build(no: str, R: Resolver | None = None) -> tuple[str, dict]:
    R = R or Resolver()
    C = R.C
    res = lint(no, R)
    no = res["law"]

    # the acts in the world, in first-use order
    order: list[str] = []

    def use(aid):
        if aid and aid not in order:
            order.append(aid)

    for s in res["steps"]:
        use(s["act"])
    for c in res["pre_claims"]:
        use(c["act"])
    for r in res["newtext_refs"]:
        use(r["tgt"])
    for r in res["impact"]:
        use(r["tgt"])
    idx = {aid: i for i, aid in enumerate(order)}

    # articles whose structure is encoded
    detail: dict[str, set[int]] = {aid: set() for aid in order}
    steps: list[tuple] = []
    for s in res["steps"]:
        for st in s["steps"]:
            if st[0] in LEAN_STEP:
                detail[s["act"]].add(st[1])
                steps.append((LEAN_STEP[st[0]], idx[s["act"]], *st[1:], s["op"]))
    pre_claims = [(idx[c["act"]], c["code"], c["fk"], c["bent"], c["verdict"],
                   f'MADDE {c["bill_article"]} {c["what"]}: {code_label(c["code"])}') for c in res["pre_claims"]]
    pre_faults = [(idx[c["act"]], c["code"], c["fk"], c["bent"], c["verdict"],
                   f'MADDE {c["bill_article"]} {c["verb"]} expects {"/".join(c["expected"])} at {c["what"]} '
                   f'{code_label(c["code"])}') for c in res["pre_claims"] if c["verdict"] not in c["expected"]]
    post_claims = []
    for r in res["newtext_refs"]:
        fk, b = r.get("pos") or [0, 0]
        v = r.get("verdict_sub") or r["verdict"] if (fk or b) else r["verdict"]
        post_claims.append((idx[r["tgt"]], r["code"], fk, b, v, f'MADDE {r["bill_article"]} new text: {r["cited"]}'))
    imp_before, imp_after, imp_moved = [], [], []
    for r in res["impact"]:
        i = idx[r["tgt"]]
        what = f'{r["src"]} {r["src_art"]} cites {r["article"]}' + (f' fıkra {r["fikra"]}' if r["fikra"] else "")
        imp_before.append((i, r["code"], r["pos"], 0, "resolves", what))
        if r["after"] == "shifted":
            imp_after.append((i, r["code"], r["pos"], 0, "resolves", what))
            imp_moved.append((i, r["code"], r["pos"], r["orig_after"], what))
        else:
            imp_after.append((i, r["code"], r["pos"], 0, r["after"], what))
    for (i, c, fk, b, v, _) in pre_claims + post_claims + imp_before + imp_after:
        if fk:
            detail[order[i]].add(c)
    for (i, c, fk, o, _) in imp_moved:
        detail[order[i]].add(c)

    # the pre-state, from the corpus
    world = []
    for aid in order:
        arts = []
        for code, art in sorted(C.arts[aid].items()):
            if code in detail[aid]:
                pa = pre_article(art)
                fks = [[f.orig or 0, f.st, [x[1] for x in f.bents]] for f in pa.fikras]
                arts.append([code, pa.st, fks])
            else:
                arts.append([code, ST.get(art["status"], "resolves"), None])
        world.append(arts)
    pre_json = json.loads(json.dumps(world))

    # replay in the mirror and compare with the linter's verdicts
    post = json.loads(json.dumps(world))
    for st in steps:
        m_apply(post, st[:-1])
    bad = []
    for name, w, cl in (("pre", pre_json, pre_claims), ("post", post, post_claims),
                        ("impact before", pre_json, imp_before), ("impact after", post, imp_after)):
        for (i, c, fk, b, v, what) in cl:
            got = m_lookup(w, i, c, fk, b)
            if got != v:
                bad.append(f"{name}: {order[i]} {code_label(c)} [{fk},{b}] linter={v} kernel-mirror={got} ({what})")
    for (i, c, fk, o, what) in imp_moved:
        got = m_origin(post, i, c, fk)
        if got != o:
            bad.append(f"moved: {order[i]} {code_label(c)} fıkra {fk} linter={o} kernel-mirror={got} ({what})")
    if bad:
        raise SystemExit("linter and kernel mirror disagree:\n  " + "\n  ".join(bad))

    # -- Lean text
    L: list[str] = []
    title = res["title"]
    L.append("import TRLaw.BillKernel")
    L.append("")
    L.append(f"/-! # Law {no}: {comment(title)}")
    L.append("")
    L.append(f"Accepted {res['accepted']}. Generated by `trlaw/billlean.py` from `out/bills/law-{no}.json`;")
    L.append("do not edit. See `TRLaw.Bill` for the model.")
    L.append("")
    nf = len(pre_faults) + sum(1 for x in post_claims if x[4] != "resolves") + len(imp_after) \
        - sum(1 for x in imp_after if x[4] == "resolves") + len(imp_moved)
    L.append(f"{len(steps)} structural steps; {len(pre_claims)} claims before the bill, {len(post_claims)} on its new")
    L.append(f"text, {len(imp_after)} on references the bill breaks; {nf} fault(s). -/")
    L.append("")
    L.append(f"namespace TRLaw.Bills.L{no}")
    L.append("set_option maxRecDepth 100000")
    L.append("")

    def fk_lit(f):
        return f'⟨{f[0]}, .{f[1]}, [{", ".join("." + x for x in f[2])}]⟩'

    for i, aid in enumerate(order):
        L.append(f"/-- {aid}: {comment(C.acts[aid]['title'])[:160]} -/")
        L.append(f"def a{i} : Bill.ActS := [")
        rows = []
        for code, st, fks in world[i]:
            if fks is None:
                rows.append((f"⟨{code}, .{st}, none⟩", None))
            else:
                rows.append((f"⟨{code}, .{st}, some [{', '.join(fk_lit(f) for f in fks)}]⟩", code_label(code)))
        L.append(rows_with_comments(rows))
        L.append("]")
        L.append("")
    L.append(f"def pre : Bill.World := [{', '.join(f'a{i}' for i in range(len(order)))}]")
    L.append("")
    L.append("def ops : List Bill.Op := [")
    rows = []
    for st in steps:
        kind, i, *args, oi = st
        lit = []
        for a in args:
            lit.append("[" + ", ".join(str(x) for x in a) + "]" if isinstance(a, list) else str(a))
        o = res["ops"][oi]
        rows.append((f".{kind} {i} {' '.join(lit)}", f"MADDE {o['bill_article']}{(' ' + o['item']) if o['item'] else ''}: "
                     f"{o['verb']} {comment(o['place'])}"))
    L.append(rows_with_comments(rows))
    L.append("]")
    L.append("")
    L.append("def post : Bill.World := Bill.applyAll pre ops")
    L.append("")

    def claims(name, cl, doc):
        L.append(f"/-- {doc} -/")
        L.append(f"def {name} : List Bill.Claim := [")
        L.append(rows_with_comments([(f"⟨{i}, {c}, {fk}, {b}, .{v}⟩", comment(w)[:150]) for (i, c, fk, b, v, w) in cl]))
        L.append("]")
        L.append("")

    claims("preClaims", pre_claims, "What the operations take for granted before the bill: targets, anchors, free numbers.")
    L.append("theorem pre_ok : Bill.check pre preClaims = true := by decide +kernel")
    L.append("")
    claims("preFaults", pre_faults, "Of those, the ones that contradict what the operation expects (a free number, a place in force).")
    L.append("theorem pre_faults_ok : Bill.check pre preFaults = true := by decide +kernel")
    L.append("")
    claims("postClaims", post_claims, "References written in the bill's new text, looked up after it.")
    L.append("theorem post_ok : Bill.check post postClaims = true := by decide +kernel")
    L.append("")
    claims("impactBefore", imp_before, "References in the corpus into provisions the bill changes: in force before it.")
    claims("impactAfter", imp_after, "The same references after the bill.")
    L.append("/-- Those that keep their number but now land on another fıkra (0: one the bill added). -/")
    L.append("def impactMoved : List Bill.Moved := [")
    L.append(rows_with_comments([(f"⟨{i}, {c}, {fk}, {o}⟩", comment(w)[:150]) for (i, c, fk, o, w) in imp_moved]))
    L.append("]")
    L.append("")
    L.append("theorem impact_ok : Bill.check pre impactBefore = true ∧ Bill.check post impactAfter = true ∧")
    L.append("    Bill.checkMoved post impactMoved = true := by decide +kernel")
    L.append("")
    L.append(f"/-- The bill's faults: new-text references that do not resolve after it. -/")
    L.append(f"theorem post_faults : (Bill.faults postClaims).length = {sum(1 for x in post_claims if x[4] != 'resolves')} := by decide +kernel")
    L.append("")
    L.append(f"end TRLaw.Bills.L{no}")
    summary = {"law": no, "acts": order, "steps": len(steps), "pre_claims": len(pre_claims),
               "post_claims": len(post_claims), "impact": len(imp_after), "moved": len(imp_moved),
               "pre_faults": len(pre_faults), "faults": nf}
    return "\n".join(L) + "\n", summary


def write_root() -> None:
    mods = sorted(p.stem for p in BILLS_DIR.glob("L*.lean"))
    (ROOT / "lean" / "TRLaw" / "Bills.lean").write_text(
        "import TRLaw.BillKernel\n" + "".join(f"import TRLaw.Bills.{m}\n" for m in mods))


def main(argv: list[str]) -> None:
    R = Resolver()
    BILLS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for arg in argv:
        text, summary = build(arg, R)
        no = summary["law"]
        (BILLS_DIR / f"L{no}.lean").write_text(text)
        out.append(summary)
        print(json.dumps(summary, ensure_ascii=False))
    write_root()
    sumf = ROOT / "out" / "bills" / "lean_summary.json"
    old = {s["law"]: s for s in (json.loads(sumf.read_text()) if sumf.exists() else [])}
    old.update({s["law"]: s for s in out})
    sumf.write_text(json.dumps(sorted(old.values(), key=lambda s: s["law"]), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
