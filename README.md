# TR-law: cross-reference checking for Turkish legislation

This tool reads the in-force Turkish legislation and resolves every reference one provision makes to another, at the level of
article (*madde*), paragraph (*fıkra*), clause (*bent*) and sub-clause. It reports references that point at nothing, at repealed
text or at repealed laws, and names of institutions that no longer exist. Each finding is traced to the amendment that wrote the citing
text and to the act that removed its target. Each reference verdict is then re-checked by the Lean 4 kernel.

The findings are in [`out/REPORT.md`](out/REPORT.md). The machine-readable list is in `out/findings.jsonl`.

This is step 1 of a larger plan:

1. **A proved reference layer** (this repository).
2. **Bill linting:** run the same checks on a draft law against the corpus before it is enacted.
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

Status comes from the inline annotations, read in order, so "Mülga …; Yeniden düzenleme …" counts as in force. The parser also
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
`Lean.ofReduceBool`, so the compiler is not trusted. The Lean side proves the verdicts follow from the article tables; it does not
prove the parser read the tables correctly from the HTML. That part rests on the hand checks in the report.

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
lean/TRLaw/Kernel.lean   hand-written kernel and soundness lemma
lean/TRLaw/Gen/          generated tables, claims, theorems
data/index/        listing snapshot (raw texts and parses are not committed)
out/               findings, stats, redirect clauses, report
```
