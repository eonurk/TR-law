# TR-law: cross-reference checking for Turkish legislation

This tool reads the in-force Turkish legislation and resolves every reference one provision makes to another, at the level of
article (*madde*), paragraph (*fıkra*), clause (*bent*) and sub-clause. It reports references that point at nothing, at repealed
or annulled text or at repealed laws, and names of institutions that no longer exist. Each finding is traced to the amendment that wrote the citing
text and to the act that removed its target. The Lean 4 kernel re-checks that each article-level verdict agrees with the
article table it was read from. That is a consistency check, not a proof that a finding is right: how many findings are right
is measured by reading a random sample against the source (see [Measured precision](#measured-precision)).

**Browse the findings:** [Mevzuat Atıf Kontrolü](https://claude.ai/artifact/Qe6jtPZNaDfkU13EAhkkq3), a page in Turkish for lawyers.
Check one law's broken citations, explore the legislation by topic, or download the data as Excel or SQLite. It is built from
this repository with `python -m trlaw.graph`.

The findings are in [`out/REPORT.md`](out/REPORT.md). The machine-readable list is in `out/findings.jsonl`.

The plan has three steps:

1. **A reference layer, its article-level verdicts re-checked in Lean:** done; see below.
2. **Bill linting:** run the same checks on a law's amendments against the corpus before they take effect. Done for
   laws adopted by the Assembly; see [`out/BILLS.md`](out/BILLS.md) and [Bill linting](#bill-linting).
3. **A rules layer:** read the obligations and conditions in each provision and look for logical conflicts.

## Corpus

The texts come from [mevzuat.gov.tr](https://www.mevzuat.gov.tr), the consolidated legislation service run by the Presidency's
General Directorate of Law and Legislation. The site has no bulk export. `trlaw.fetch` uses the same two endpoints the site's own
pages call: the search listing (`/Anasayfa/MevzuatDatatable`) and the document view (`/anasayfa/MevzuatFihristDetayIframe`).
It sends one request per second and caches everything, so a re-run only fetches what is missing.

Under FSEK (Law 5846) Art. 31, legislation and court decisions are free to reproduce.

| Code | Type |
|---|---|
| K | Laws (*Kanun*), including the Constitution (2709) |
| KHK | Decree-laws |
| CBK | Presidential decrees (2018+) |
| T | Bylaws (*Tüzük*) |
| CBY | Presidential and Council of Ministers regulations |
| KY | Agency and university regulations |
| MK | List of repealed laws (titles only) |

Act ids are `TYPE-NUMBER-TERTIP`; for example `K-5237-5` is Law 5237 in the fifth Düstur series. The series matters because law numbers
were reused across series.

## Running it

```bash
pip install -r requirements.txt
python -m trlaw.fetch list          # data/index/*.json (a few minutes)
python -m trlaw.fetch texts         # data/raw/ (about 1.5 h for core types at 1 req/s)
python -m trlaw.fetch texts --types KurumVeKurulusYonetmeligi   # agency regulations (about 1 h more)
python -m trlaw.parse               # data/parsed/*.json
python -m trlaw.check               # out/findings.jsonl, out/stats.json
python -m trlaw.leangen             # lean/TRLaw/Gen/*.lean
(cd lean && lake build)             # kernel-checks every verdict (a few minutes)
python -m trlaw.report              # out/REPORT.md
python -m trlaw.graph               # out/graph/: the browsing page for lawyers (index.html) and its downloads
python -m trlaw.precision sample    # out/precision/isabet-ornegi.xlsx: random findings for a lawyer to mark
python -m trlaw.precision score out/precision/isabet-ornegi.xlsx   # out/precision/sonuc.md
```

Bill linting (step 2):

```bash
python -m trlaw.billfetch laws --since 01.01.2024   # data/bills/law-NNNN.htm from tbmm.gov.tr
python -m trlaw.billcheck backtest                  # out/bill_backtest.json: parser vs the corpus's amendment marks
python -m trlaw.billcheck pending                   # lint every law the corpus has not absorbed: out/bills/
python -m trlaw.billcheck lint 7599                 # one law: out/bills/law-7599.json
python -m trlaw.billlean 7599                       # lean/TRLaw/Bills/L7599.lean
(cd lean && lake build)
python -m trlaw.billreport                          # out/BILLS.md
```

Lean 4.36 is pinned in `lean/lean-toolchain`; there are no Lean dependencies beyond core.

## How it works

**Structure** (`trlaw/textify.py`, `trlaw/parse.py`). The consolidated texts are Word-exported HTML. The parser rebuilds the
madde → fıkra → bent → alt bent tree. It handles several numbering styles: `(1)`, `1.`, editors' notes such as "(Mülga üçüncü fıkra: …)",
and unnumbered paragraphs. Article kinds are *ek*, *geçici*, *mükerrer* and *ek geçici*, with suffixes such as 6/A. It also reads
grouped headers ("MADDE 38 – 43 – (Mülga …)", "MADDE 4 ila 12 – (… yerine işlenmiştir)"). Each provision gets a status:

- in force;
- repealed (*mülga*);
- annulled by the Constitutional Court (*iptal*);
- merged into another act (*işlenmiştir*).

Status comes from the inline annotations, read in order, so "Mülga …; Yeniden düzenleme …" (or "İptal: …, Yeniden
düzenleme: …") counts as in force. An annotation that names a part ("İptal birinci fıkra: …", "Mülga ibare: …") removes only that
part. An article with nothing left in force is gone, whatever its header names. The parser also
separates out text that belongs to other acts or to no article:

- appendices of provisions that could not be merged ("… İŞLENEMEYEN HÜKÜMLER");
- repeal tables;
- entry-into-force tables;
- annexes after the last article ("Ek-1", forms, model contracts).

Older agency regulations follow each annotation with the row of the amending regulation in the editors' table
("(Değişik:RG-17/4/2015-29329) (11)"); the parser recognises those markers so they are not read as paragraph numbers.

**Provenance.** Inline annotations ("Değişik: 2/7/2018-KHK-703/41 md.") and footnotes record which act wrote or removed each piece
of text, with its date. Every finding carries both sides: when its own text was written, and when its target was removed. It is
labelled `born_broken` or `broke_later` accordingly.

**References** (`trlaw/refs.py`). Turkish names the owner of an article in the genitive case: "5510 sayılı Kanunun **4 üncü maddesi**".
A bare "12 nci madde" means this act's own article. In "5510 sayılı Kanuna göre 12 nci madde", the dative "Kanuna" is not a genitive,
so it does not own "12 nci madde". The extractor:

- finds article runs ("7, 9 ve 12 nci maddeleri", "30 ila 54 üncü maddeler", "geçici 3 üncü madde") with any fıkra/bent tail;
- assigns each run an owner:
  - the nearest genitive naming of a document in the same sentence, by number, title, "bu Kanun", "aynı Kanun" (the latest act
    of the same kind) or a statute abbreviation;
  - or the scope carried from a list introduction ("506 sayılı Kanunun; a) 24 üncü maddesi …");
  - or the previous reference, through list glue.
- skips a reference rather than guess when:
  - another document is mentioned in another case;
  - the genitive was already taken by another noun ("Kanununun … hükümlerine tabi");
  - the text is an anaphor ("anılan madde");
- masks quoted text (wording inserted into or removed from another act) and skips articles whose job is to amend or repeal
  other acts;
- resolves a regulation's "Kanun" or "Kararname" through its own definitions article.

**Checks** (`trlaw/check.py`). Each reference is resolved to an act, using its number, cited date and title, then to an article,
fıkra and bent. The cited date has to match: law numbers repeat across Düstur series, and a text cannot cite an act enacted after it
was written. A reference fails if its target does not exist or is not in force. Mismatched act names are checked against the rename
footnotes. Abolished institutions are matched against a curated list, together with the blanket redirect clauses
("… yapılan atıflar … yapılmış sayılır") that keep them working.

**Lean** (`lean/`). `TRLaw/Kernel.lean` defines an act as three lists of provision codes (in force, repealed, annulled) and a
claim as a reference with its verdict. `Act.check` recomputes every verdict, and `Act.check_sound` proves that a passing check means
each verdict is what the table gives. `trlaw/leangen.py` writes one table, one claim list and one theorem per cited act:

```lean
theorem a_K_5510_5_refs_checked : a_K_5510_5.check a_K_5510_5_claims = true := by decide +kernel
```

`lake build` evaluates all of them in the kernel. `#print axioms` on a generated theorem lists only `propext`: no `sorry` and no
`Lean.ofReduceBool`, so the compiler is not trusted.

What this buys is narrow, and it should be quoted that way. The tables and the verdicts both come from the same parse, so the
kernel checks that two parts of the pipeline agree; it caught one real disagreement (an agency regulation that embeds a second
document numbered from "MADDE 1", see the report, section 7). It does not check that the parser read the tables or the references
correctly: a misread table is accepted as it is. And only article-level verdicts (in force, repealed, annulled) are encoded:
references to repealed laws, paragraph- and clause-level findings, old act names and outdated institution names have no Lean
counterpart. Say "re-checked in Lean", not "proved correct".

## Measured precision

Whether a finding is right is measured, not proved. `python -m trlaw.precision sample` draws a stratified random sample of
the published broken-citation findings (150 by default, at least 6 of each kind, fixed seed) into a workbook: each row has
the citing text, the quoted passage, the target, what removed it, links to both texts on mevzuat.gov.tr, and columns for a
verdict (Doğru / Yanlış / Emin değilim) and the reason for a wrong one. A lawyer marks it against the source;
`python -m trlaw.precision score <file>` then reports precision per kind with 95% Wilson intervals and an overall figure
weighted by each kind's share of all findings, plus the reasons and rows judged wrong. Each row carries a stable key, so a
marked sample still scores after the data is regenerated.

No sample has been marked yet, so no precision figure is published. Until one is, the findings are candidates for review,
not verdicts.

## Bill linting

**Reading a law** (`trlaw/bill.py`). An amending law is a list of articles, and each sentence of an amending article names a
place and a verb:

> 5510 sayılı Kanunun 60 ıncı maddesinin birinci fıkrasının (g) bendinde yer alan “…” ibaresi “…” şeklinde değiştirilmiştir.

The parser masks quoted wording and act namings, then reads the rest as tokens. Places are act, madde, fıkra, bent, alt bent, a
definition named by its term, paragraph, sentence, title, section and annex. Verbs are *eklenmiş*, *değiştirilmiş*,
*yürürlükten kaldırılmış*, *çıkarılmış*, *yeniden düzenlenmiş* and *teselsül ettirilmiş*. Positions are "… sonra gelmek üzere",
*başına* and *sonuna*. The parser also handles:

- coordination ("(c) bendi ile yedinci cümlesi") and relabelling ("mevcut (f) bendi (g) bendi olarak");
- anaphors ("aynı fıkranın", "bu cümleden sonra");
- list scopes ("… Kanununun; a) … b) …");
- verbs shared by the items of a list.

Each operation gets the quoted blocks that are its new text, matched by their printed labels ("GEÇİCİ MADDE 114-", "(3)", "ğ)").

**Backtest.** Consolidated amendments carry a mark naming the law and its article ("Değişik: …-7566/9 md."). For the 2026 laws
the corpus has absorbed, `billcheck backtest` checks the parsed operations against those marks, both ways.

**Checks** (`trlaw/billcheck.py`). Before the bill, every operation is checked against the corpus. Its target must exist and be in
force, or be repealed if it says so. Its quoted wording must occur in the place named, and its anchor must be there. Added article
numbers must be free and follow on, and added bent letters must follow the fıkra's own lettering: older acts skip ç, ğ, ı, ö, ş and ü.
The operations are then applied to a positional model of the amended articles. Inserting a fıkra moves the later ones down, and
repealing one keeps its place. Two things are checked against the model:

- references in the bill's new text;
- every reference already in the corpus into what the bill changes. One that now points at a repealed provision, or at a
  different fıkra under the same number, is reported.

A law that has left no mark in the corpus has not been consolidated, so the corpus is still its pre-bill state; those are the laws
`billcheck pending` lints.

**Lean** (`lean/TRLaw/BillKernel.lean`). An act is a list of articles, an article a list of fıkras, a fıkra a list of bents, each with
a status. Places are positions. `Op` is the set of structural steps, `applyAll` runs them, `check` recomputes claimed verdicts and
`check_sound` proves what a passing check means. `Op.frame` proves that a step on one act leaves the others alone. For each law,
`trlaw/billlean.py` writes the acts as the corpus has them (`pre`), the bill's steps (`ops`) and three theorems, all proved with
`decide +kernel`:

- the claims the operations rest on hold before the bill;
- the claims about the new text hold after it;
- the claims about existing references hold before and after it.

The steps are first replayed in a Python mirror of the kernel, so a disagreement with the linter is reported with names, not
as a failed `decide`.

## Limits

- **Editorial texts.** The consolidated texts are the editors' rendering, not the Resmî Gazete originals. A missing provision can
  be an editing artefact; for each core finding the report quotes the text so it can be checked against the source.
- **Uncovered citations.** References to other kinds of documents are recognised but not resolved: regulations cited from laws,
  communiqués, EU acts, international agreements.
- **Precision first.** The scope rules prefer to skip doubtful references, and the skip counters are in the report. Every
  dangling/missing candidate was read by hand, in the core legislation and in the agency regulations. The repealed-provision
  and outdated-name findings are too many for that; the report quotes samples.
- **Repealed-law list.** mevzuat.gov.tr's list is partial, so some citations of repealed laws show up only as unresolved.
- **Abolished institutions.** The list (`OUTDATED` in `check.py`) is curated by hand and incomplete.

## Layout

```
trlaw/fetch.py     download index + texts
trlaw/textify.py   Word HTML -> paragraphs + footnotes
trlaw/parse.py     paragraphs -> article tree with status and provenance
trlaw/refs.py      reference extraction and scope rules
trlaw/check.py     resolution and findings
trlaw/leangen.py   Lean module generator
trlaw/report.py    out/REPORT.md
trlaw/graph.py     act-to-act citation graph, topic groups, out/graph/index.html
trlaw/graph_page.html the page template (Turkish UI: Keşfet, Kanun kontrolü, Veriyi indir)
trlaw/export.py    out/graph/indir/: Excel workbook and SQLite database of the same data
trlaw/precision.py random sample of findings for hand review, and its scoring
trlaw/billfetch.py law texts and committee reports from tbmm.gov.tr
trlaw/bill.py      law text -> amending operations
trlaw/billcheck.py backtest, lint, post-bill model
trlaw/billlean.py  Lean module generator for one law
trlaw/billreport.py out/BILLS.md
lean/TRLaw/Kernel.lean      hand-written kernel and soundness lemma
lean/TRLaw/BillKernel.lean  hand-written bill kernel: structure, steps, lookups, soundness
lean/TRLaw/Gen/             generated tables, claims, theorems
lean/TRLaw/Bills/           generated per-law modules
data/index/        listing snapshot (raw texts and parses are not committed)
data/bills/        law texts from tbmm.gov.tr
out/               findings, stats, redirect clauses, report; bill results in out/bills/ and out/BILLS.md
```
