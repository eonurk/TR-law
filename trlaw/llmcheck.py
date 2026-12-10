"""Second reading of every broken-citation finding by a language model.

The checker itself is rule-based. This module gives each published finding to
a model together with the raw text it rests on (read from the mevzuat.gov.tr
HTML, not from the parser's output) and asks for one of the verdicts used in
the hand-review workbook. Its job is triage: to point a human at the findings
most likely to be wrong, not to certify the rest.

    python -m trlaw.llmcheck packets                 # out/llm/packets.jsonl
    python -m trlaw.llmcheck run --sample            # only the 150-row precision sample
    python -m trlaw.llmcheck run                     # every finding
    python -m trlaw.llmcheck compare out/precision/isabet-ornegi-claude.xlsx
    python -m trlaw.llmcheck batches --sample        # out/llm/batches/: the same packets as text files,
    python -m trlaw.llmcheck ingest out/llm/batches/*.jsonl   # for a model run outside the API

Answers are cached per finding and model in out/llm/<model>.jsonl, so a rerun
only asks about findings that are new or whose packet changed. Credentials come
from ANTHROPIC_API_KEY or an `ant auth login` profile.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from bs4 import BeautifulSoup

from . import export, precision

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "llm"
DEFAULT_MODEL = "claude-haiku-5-5"
TARGET_CHARS = 16000

VERDICTS = {
    "dogru": "Doğru",
    "tarihsel": precision.HIST,
    "yanlis": "Yanlış",
    "emin_degil": "Emin değilim",
}

SYSTEM = """You check findings produced by a rule-based program that reads Turkish legislation and reports broken cross-references.

Each finding says that a provision (the citing text) refers to another provision or act (the target) that is repealed (mülga), annulled by the Constitutional Court (iptal), does not exist, or is named by an outdated title. You get the citing passage and the target text as published by mevzuat.gov.tr, plus what the program believes removed the target.

Decide one verdict:
- "dogru": the citing text really refers to the target the program names, and that target really is gone, absent, or misnamed as the finding says. Someone reading the law today cannot follow the reference.
- "tarihsel": the finding is factually right, but the reference is deliberate and needs no fixing: a transitional provision (geçici madde) about the law it replaced, an entry-into-force or repeal clause that lists articles, a one-off provision whose time has passed, or a text that itself calls the target repealed.
- "yanlis": the finding is wrong. For example: the passage is not a citation in the law (an editors' table, a footnote, quoted wording); the reference belongs to a different act than the one the program tied it to; the target paragraph or clause does exist; the target is in force; the law itself redirects the reference elsewhere.
- "emin_degil": the material given is not enough to decide.

About the material:
- The target text is the whole article as published, from its heading to the next article's heading (capped at 16,000 characters, which very few articles reach; a cap is marked "[…cut]"). If a paragraph or clause is not in it, the article does not have it; that is not truncation.
- "(mülga)" after a target act's name means mevzuat.gov.tr lists that act among repealed laws. Such acts have no text to show; take the repeal as given and judge whether the citation really names that act.
- A bare "Kanun" or "Kanunun" in a regulation means the law its definitions article names (e.g. "Kanun: 4817 sayılı …"); the program resolved such references that way, and the target line shows the result.

- "Eski kanun adıyla atıf" (old title) findings do not claim the target is gone. They say the citation names the act by a title it no longer carries (after a KHK or CBK renamed it); the number still leads to it, and the target line and text show the act under its current title. That mismatch is the finding itself. Choose "dogru" if the cited title is really an earlier name of that act, "yanlis" only if the cited title is in fact the current one or belongs to another act. Whether the cited article exists is not part of this finding.
- The citing text is the passage around the citation, taken from the citing article when its heading can be found.

Judge only from the texts given. Be strict about "yanlis": choose it when you can point to the specific reason in the text. Write the reason in one short English sentence."""

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}

ARTICLE_HEAD = {
    # "MADDE 2" must not match inside "EK MADDE 2" or "GEÇİCİ MADDE 2": they are other articles
    "madde": r"(?<![A-ZÇĞİÖŞÜa-zçğıöşü])(?<!EK )(?<!Ek )(?<!ek )(?<!GEÇİCİ )(?<!Geçici )(?<!geçici )"
             r"(?<!MÜKERRER )(?<!Mükerrer )(?<!mükerrer )(?:MADDE|Madde)",
    "ek madde": r"(?:EK MADDE|Ek Madde|Ek madde)",
    "geçici madde": r"(?<!EK )(?<!Ek )(?<!ek )(?:GEÇİCİ MADDE|Geçici Madde|Geçici madde)",
    "ek geçici madde": r"(?:EK GEÇİCİ MADDE|Ek Geçici Madde|Ek geçici madde)",
    "mükerrer madde": r"(?:MÜKERRER MADDE|Mükerrer Madde|Mükerrer madde)",
}
ANY_HEAD = re.compile(r"(?:(?:EK |GEÇİCİ |EK GEÇİCİ |MÜKERRER )?MADDE|(?:Ek |Geçici |Ek Geçici |Mükerrer )?[Mm]adde)\s*\d+(?:/[A-Z])?\s*[-–—(]")


class Texts:
    """Plain text of each act, from the raw HTML."""

    def __init__(self) -> None:
        self.paths = {p.stem: p for p in (ROOT / "data" / "raw").glob("*/*.html")}
        self.cache: dict[str, str | None] = {}

    def __call__(self, aid: str) -> str | None:
        if aid not in self.cache:
            p = self.paths.get(aid)
            self.cache[aid] = (re.sub(r"\s+", " ", BeautifulSoup(p.read_text(errors="ignore"), "lxml").get_text(" "))
                               if p else None)
        return self.cache[aid]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def article_text(t: str, place: str) -> list[str]:
    """The text of the cited article: from its heading to the next article heading."""
    m = re.match(r"(ek geçici madde|geçici madde|ek madde|mükerrer madde|madde)\s+([0-9]+(?:/[A-Za-zÇĞİÖŞÜ])?)", place.lower())
    if not m:
        return []
    kind, no = m.group(1), m.group(2).upper()
    num = re.escape(no).replace("/", r"\s*/\s*")
    out = []
    for h in re.finditer(ARTICLE_HEAD[kind] + r"\s*" + num + r"\s*(?:[-–—]|\()", t):
        nxt = ANY_HEAD.search(t, h.end() + 5)
        end = nxt.start() if nxt else len(t)
        out.append(t[h.start(): min(end, h.start() + TARGET_CHARS)] + (" […cut]" if end - h.start() > TARGET_CHARS else ""))
        if len(out) == 2:
            break
    return out


def citing_text(t: str, where: str, quote: str, cited: str) -> str:
    """The passage around the citation. Look inside the citing article first:
    "26 ncı maddesi" turns up in the purpose article long before Madde 10."""
    def window(hay: str, base: int) -> int:
        for probe in (quote[:60], quote[:30], cited):
            j = hay.find(probe) if probe else -1
            if j >= 0:
                return base + j
        return -1
    i = -1
    arts = article_spans(t, where)
    for s0, e0 in arts:
        i = window(t[s0:e0], s0)
        if i >= 0:
            break
    if i < 0 and not arts:
        i = window(t, 0)
    if i >= 0:
        return t[max(0, i - 600): i + 900]
    if arts:
        s0, e0 = arts[0]
        return t[s0: min(e0, s0 + TARGET_CHARS)]
    return f"(passage not found in the raw text; the program's quote: {quote})"


def article_spans(t: str, place: str) -> list[tuple[int, int]]:
    m = re.match(r"(ek geçici madde|geçici madde|ek madde|mükerrer madde|madde)\s+([0-9]+(?:/[A-Za-zÇĞİÖŞÜ])?)", place.lower())
    if not m:
        return []
    kind, no = m.group(1), m.group(2).upper()
    num = re.escape(no).replace("/", r"\s*/\s*")
    out = []
    for h in re.finditer(ARTICLE_HEAD[kind] + r"\s*" + num + r"\s*(?:[-–—]|\()", t):
        nxt = ANY_HEAD.search(t, h.end() + 5)
        out.append((h.start(), nxt.start() if nxt else len(t)))
    return out


def packet(row: list, texts: Texts) -> str:
    h = HEADER
    r = dict(zip(h, row))
    src, tgt = r["Mevzuat kimliği"], r["Atıf yapılan mevzuat kimliği"]
    t = texts(src) or ""
    citing = citing_text(t, r["Atfın yeri"] or "", norm(r["Metinden alıntı"]), norm(r["Atıf ifadesi"]))
    place = r["Atıf yapılan hüküm"] or ""
    tt = texts(tgt) if tgt else None
    if tt and place:
        arts = article_text(tt, place)
        target = "\n---\n".join(arts) if arts else f"(no heading for {place} found in the target's text)"
    elif tt:
        target = tt[:1500]
    elif tgt and tgt.startswith("MK-"):
        target = "(mevzuat.gov.tr lists this act only by title, among repealed laws; there is no text)"
    else:
        target = "(no target text)"
    lines = [
        f"Finding: {r['Sorun']}",
        f"Citing act: {r['Atfın geçtiği mevzuat']} ({src}), at {r['Atfın yeri']}",
        f"Citation as read: {r['Atıf ifadesi']}",
        f"Target: {r['Atıf yapılan mevzuat']} ({tgt or '-'}), {place or 'whole act'}",
        f"Removed by: {r['Hükmü kaldıran'] or '-'} {r['Kaldırılma tarihi'] or ''}".rstrip(),
    ]
    if r["Not"]:
        lines.append(f"Program's note: {r['Not']}")
    lines += ["", "CITING TEXT (raw, around the citation):", citing, "", "TARGET TEXT (raw):", target]
    return "\n".join(lines)


HEADER: list[str] = []


def build_packets() -> list[dict]:
    global HEADER
    d = json.loads((export.OUT / "graph.json").read_text())
    HEADER, rows = export.tables(d)["bozuk_atiflar"]
    texts = Texts()
    out = []
    for row in rows:
        p = packet(row, texts)
        out.append({"key": precision.key(row), "kind": row[0], "act": row[2], "place": row[3], "cited": row[4],
                    "packet": p, "sha": hashlib.sha1(p.encode()).hexdigest()[:12]})
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "packets.jsonl").open("w") as f:
        for p in out:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    return out


def load_packets(unique: bool = False) -> list[dict]:
    """All packets; with unique, one per key (findings that repeat the same
    citation at the same place share a key and an answer)."""
    p = OUT / "packets.jsonl"
    ps = [json.loads(l) for l in p.open()] if p.exists() else build_packets()
    return list({q["key"]: q for q in reversed(ps)}.values())[::-1] if unique else ps


def ask(client, model: str, effort: str, p: dict) -> dict:
    import anthropic
    try:
        resp = client.messages.create(
            model=model,
            max_tokens=4000,
            system=SYSTEM,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": p["packet"]}],
        )
    except anthropic.APIStatusError as e:
        return {"key": p["key"], "sha": p["sha"], "error": f"{e.status_code}: {e.message}"}
    except anthropic.APIConnectionError as e:
        return {"key": p["key"], "sha": p["sha"], "error": f"connection: {e}"}
    rec = {"key": p["key"], "sha": p["sha"], "model": model, "effort": effort,
           "in": resp.usage.input_tokens, "out": resp.usage.output_tokens}
    if resp.stop_reason == "refusal":
        rec["error"] = "refusal"
        return rec
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        rec.update(json.loads(text))
    except json.JSONDecodeError:
        rec["error"] = f"bad json ({resp.stop_reason}): {text[:200]}"
    return rec


def answers(model: str) -> dict[str, dict]:
    p = OUT / f"{model}.jsonl"
    got: dict[str, dict] = {}
    if p.exists():
        for l in p.open():
            r = json.loads(l)
            got[r["key"]] = r
    return got


def run(model: str, effort: str, sample: bool, limit: int | None, workers: int) -> None:
    import anthropic
    packets = load_packets(unique=True)
    if sample:
        keys = {r["Anahtar"] for r in json.loads((precision.OUT / "isabet-ornegi.json").read_text())["rows"]}
        packets = [p for p in packets if p["key"] in keys]
    got = answers(model)
    todo = [p for p in packets if not (p["key"] in got and got[p["key"]].get("sha") == p["sha"] and "error" not in got[p["key"]])]
    if limit:
        todo = todo[:limit]
    print(f"{len(packets)} findings, {len(packets) - len(todo)} already answered, asking {len(todo)} ({model}, effort {effort})")
    client = anthropic.Anthropic()
    tin = tout = errs = 0
    with (OUT / f"{model}.jsonl").open("a") as f, ThreadPoolExecutor(workers) as ex:
        futs = [ex.submit(ask, client, model, effort, p) for p in todo]
        for n, fu in enumerate(as_completed(futs), 1):
            rec = fu.result()
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            tin += rec.get("in", 0)
            tout += rec.get("out", 0)
            errs += "error" in rec
            if n % 50 == 0 or n == len(todo):
                print(f"  {n}/{len(todo)}  tokens in {tin:,} out {tout:,}  errors {errs}", flush=True)
    summarize(model)


def summarize(model: str) -> Path:
    packets = {p["key"]: p for p in load_packets()}
    got = {k: v for k, v in answers(model).items() if k in packets and "verdict" in v}
    by_kind: dict[str, Counter] = {}
    for k, v in got.items():
        by_kind.setdefault(packets[k]["kind"], Counter())[v["verdict"]] += 1
    L = [f"# {model}: second reading of the broken-citation findings", "",
         f"{len(got)} of {len(packets)} findings answered. Verdicts are the model's, not a lawyer's: use them to decide what to read first.", "",
         "| kind | answered | " + " | ".join(VERDICTS.values()) + " |", "|---|---:|" + "---:|" * len(VERDICTS)]
    for kind, c in sorted(by_kind.items(), key=lambda x: -sum(x[1].values())):
        L.append(f"| {kind} | {sum(c.values())} | " + " | ".join(str(c[v]) for v in VERDICTS) + " |")
    flagged = [(packets[k], v) for k, v in got.items() if v["verdict"] in ("yanlis", "emin_degil")]
    L += ["", f"## Marked wrong or unsure ({len(flagged)})", "", "| verdict | kind | act | place | citation | reason |", "|---|---|---|---|---|---|"]
    for p, v in sorted(flagged, key=lambda x: (x[1]["verdict"], x[0]["kind"], x[0]["act"])):
        cell = lambda s: str(s).replace("|", "/").replace("\n", " ")
        L.append(f"| {VERDICTS[v['verdict']]} | {p['kind']} | {p['act']} | {cell(p['place'])} | {cell(p['cited'])[:60]} | {cell(v['reason'])} |")
    out = OUT / f"{model}.md"
    out.write_text("\n".join(L) + "\n")
    print(f"wrote {out.relative_to(ROOT)}")
    return out


def merge(first: str, second: str, name: str = "combined") -> Path:
    """One verdict per finding: the second reading where there is one (the
    findings the first model called wrong or was unsure about), otherwise the
    first model's. Each line says which model gave it."""
    a, b = answers(first), answers(second)
    out = OUT / f"{name}.jsonl"
    with out.open("w") as f:
        for k, v in a.items():
            w = b.get(k, v)
            f.write(json.dumps({**w, "key": k, "by": second if k in b else first,
                                "first": v.get("verdict")}, ensure_ascii=False) + "\n")
        for k in b.keys() - a.keys():
            f.write(json.dumps({**b[k], "key": k, "by": second}, ensure_ascii=False) + "\n")
    print(f"wrote {out.relative_to(ROOT)}")
    return summarize(name)


def compare(model: str, marked: Path) -> None:
    """Agreement between the model and a hand-marked precision workbook."""
    from openpyxl import load_workbook
    ws = load_workbook(marked, data_only=True)["Örnek"]
    h = [c.value for c in ws[1]]
    ref = {r[h.index("Anahtar")]: (r[h.index("No")], r[h.index("Karar")]) for r in ws.iter_rows(min_row=2, values_only=True)}
    got = answers(model)
    back = {v: k for k, v in VERDICTS.items()}
    pairs = [(no, back.get(k_ref), got[k]["verdict"], got[k].get("reason", ""))
             for k, (no, k_ref) in ref.items() if k in got and "verdict" in got[k] and k_ref in back]
    m = Counter((a, b) for _, a, b, _ in pairs)
    cols = list(VERDICTS)
    print(f"{len(pairs)} rows compared; rows = {marked.name}, columns = {model}\n")
    print(f"{'':12}" + "".join(f"{c:>12}" for c in cols))
    for a in cols:
        print(f"{a:12}" + "".join(f"{m[(a, b)]:>12}" for b in cols))
    right = {"dogru", "tarihsel"}
    agree = sum(1 for _, a, b, _ in pairs if (a in right) == (b in right) and a != "emin_degil" and b != "emin_degil")
    print(f"\nright-vs-wrong agreement: {agree}/{len(pairs)}")
    print("\nrows where they differ on right vs wrong:")
    for no, a, b, why in sorted(pairs):
        if (a in right) != (b in right):
            print(f"  #{no}: reference {a}, model {b}: {why}")


def write_batches(sample: bool, size: int, model: str) -> list[Path]:
    """Packets as plain-text batch files, for a model run outside the API
    (e.g. sub-agents of a Claude Code session); read the answers back with
    `ingest`."""
    packets = load_packets(unique=True)
    if sample:
        keys = {r["Anahtar"] for r in json.loads((precision.OUT / "isabet-ornegi.json").read_text())["rows"]}
        packets = [p for p in packets if p["key"] in keys]
    got = answers(model)
    packets = [p for p in packets if not (p["key"] in got and got[p["key"]].get("sha") == p["sha"] and "verdict" in got[p["key"]])]
    d = OUT / "batches"
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("batch-*"):
        old.unlink()
    files = []
    for i in range(0, len(packets), size):
        f = d / f"batch-{i // size:03d}.txt"
        f.write_text("\n\n".join(f"===== FINDING {p['key']} =====\n{p['packet']}" for p in packets[i:i + size]) + "\n")
        files.append(f)
    print(f"{len(packets)} findings in {len(files)} batches under {d.relative_to(ROOT)}")
    return files


def ingest(files: list[Path], model: str) -> None:
    packets = {p["key"]: p for p in load_packets()}
    n = bad = 0
    with (OUT / f"{model}.jsonl").open("a") as out:
        for f in files:
            for line in f.read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if r.get("key") not in packets or r.get("verdict") not in VERDICTS:
                    bad += 1
                    continue
                out.write(json.dumps({"key": r["key"], "sha": packets[r["key"]]["sha"], "model": model, "via": "session",
                                      "verdict": r["verdict"], "reason": r.get("reason", "")}, ensure_ascii=False) + "\n")
                n += 1
    print(f"ingested {n} answers, skipped {bad} lines")
    summarize(model)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("packets")
    r = sub.add_parser("run")
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    r.add_argument("--sample", action="store_true", help="only the rows of the precision sample")
    r.add_argument("--limit", type=int)
    r.add_argument("--workers", type=int, default=8)
    s = sub.add_parser("summary")
    s.add_argument("--model", default=DEFAULT_MODEL)
    w = sub.add_parser("batches")
    w.add_argument("--sample", action="store_true")
    w.add_argument("--size", type=int, default=15)
    w.add_argument("--model", default=DEFAULT_MODEL)
    g = sub.add_parser("ingest")
    g.add_argument("files", type=Path, nargs="+")
    g.add_argument("--model", default=DEFAULT_MODEL)
    mg = sub.add_parser("merge")
    mg.add_argument("--first", default=DEFAULT_MODEL)
    mg.add_argument("--second", required=True)
    mg.add_argument("--name", default="combined")
    c = sub.add_parser("compare")
    c.add_argument("marked", type=Path)
    c.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args()
    if a.cmd == "packets":
        ps = build_packets()
        miss = sum("not found" in p["packet"] or "no heading" in p["packet"] for p in ps)
        print(f"{len(ps)} packets, {miss} with a passage or article not located in the raw text")
    elif a.cmd == "run":
        run(a.model, a.effort, a.sample, a.limit, a.workers)
    elif a.cmd == "batches":
        write_batches(a.sample, a.size, a.model)
    elif a.cmd == "ingest":
        ingest(a.files, a.model)
    elif a.cmd == "merge":
        merge(a.first, a.second, a.name)
    elif a.cmd == "summary":
        summarize(a.model)
    else:
        compare(a.model, a.marked)


if __name__ == "__main__":
    sys.exit(main())
