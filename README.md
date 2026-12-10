# TR-law: cross-reference checking for Turkish legislation

This tool reads the in-force Turkish legislation and resolves every reference one provision makes to another, at the level of
article (*madde*), paragraph (*fıkra*), clause (*bent*) and sub-clause. It reports references that point at nothing, at repealed
or annulled text or at repealed laws, and names of institutions that no longer exist. Each finding is traced to the amendment that wrote the citing
text and to the act that removed its target.

The checker is ordinary rule-based Python (regular expressions, scope rules, lookups); no language model finds or judges
anything. How many of its findings are right is measured afterwards, against the source texts: a random sample was read
closely, and then every published finding was given a second reading by language models (Claude Haiku, with Claude Opus
re-reading the ones Haiku doubted). Of the 1,174 published broken citations, the models judged 3 wrong, and about
three in ten deliberate references that need no fixing (see [Measured precision](#measured-precision)). These checks were
done by AI models, not by a lawyer.

**Browse the findings:** [Mevzuat Atıf Kontrolü](https://claude.ai/artifact/Qe6jtPZNaDfkU13EAhkkq3), a page in Turkish for lawyers.
Check one law's broken citations, explore the legislation by topic, or download the data as Excel or SQLite. It is built from
this repository with `python -m trlaw.graph`.

The findings are in [`out/REPORT.md`](out/REPORT.md). The machine-readable list is in `out/findings.jsonl`.

The plan has three steps:

1. **A reference layer:** done; see below.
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

The current download has every text mevzuat.gov.tr lists in force in these categories: 918 laws, 63 decree-laws, 33
presidential decrees, 107 bylaws, 327 presidential and Council of Ministers regulations, 3,664 agency and university
regulations, and 168 repealed laws by title. It does not include communiqués (*tebliğ*), circulars, presidential decisions,
international agreements or court decisions; references to them are recognised but not checked.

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
python -m trlaw.report              # out/REPORT.md
python -m trlaw.graph               # out/graph/: the browsing page for lawyers (index.html) and its downloads
python -m trlaw.precision sample    # out/precision/isabet-ornegi.xlsx: random findings for a lawyer to mark
python -m trlaw.precision score out/precision/isabet-ornegi.xlsx --by "Name"   # out/precision/sonuc-*.md
python -m trlaw.llmcheck packets     # out/llm/packets.jsonl: each finding with its citing passage and target text
python -m trlaw.llmcheck run --model claude-haiku-5-5   # a model's verdict on every finding (needs Anthropic API access)
python -m trlaw.llmcheck merge --second claude-opus-5-5 # out/llm/combined.*: one verdict per finding
python -m trlaw.llmcheck compare out/precision/isabet-ornegi-claude.xlsx --model combined   # agreement with a marked sample
```

`llmcheck batches` and `llmcheck ingest` do the same without the API: they write the packets to text files for any reader
(this run used Claude Code sub-agents) and read the answers back. `trlaw.graph` puts the merged verdicts on the page and in
the downloads.

Bill linting (step 2):

```bash
python -m trlaw.billfetch laws --since 01.01.2024   # data/bills/law-NNNN.htm from tbmm.gov.tr
python -m trlaw.billcheck backtest                  # out/bill_backtest.json: parser vs the corpus's amendment marks
python -m trlaw.billcheck pending                   # lint every law the corpus has not absorbed: out/bills/
python -m trlaw.billcheck lint 7599                 # one law: out/bills/law-7599.json
python -m trlaw.billreport                          # out/BILLS.md
```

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

## Measured precision

Whether a finding is right is measured, not assumed. `python -m trlaw.precision sample` draws a stratified random sample of
the published broken-citation findings (150 by default, at least 6 of each kind, fixed seed) into a workbook: each row has
the citing text, the quoted passage, the target, what removed it, links to both texts on mevzuat.gov.tr, and columns for a
verdict and the reason for a wrong one. The verdicts are *Doğru* (right), *Doğru ama tarihsel ya da kasıtlı* (right, but the
reference is deliberate: a transitional provision naming the law it replaced, an entry-into-force clause listing articles,
a text that itself calls the target *mülga*), *Yanlış* (wrong) and *Emin değilim* (unsure).
`python -m trlaw.precision score <file> --by <reviewer>` reports precision per kind with 95% Wilson intervals, an overall
figure weighted by each kind's share of all findings, and the rows judged wrong. Each row carries a stable key, so a marked
sample still scores after the data is regenerated.

**First review** (Dec 10, 2026; [`out/precision/sonuc-isabet-ornegi-claude.md`](out/precision/sonuc-isabet-ornegi-claude.md)).
The 150-row sample (seed 2026) was read by Claude, an AI model, against the raw texts downloaded from mevzuat.gov.tr, not
against the parser's output. **It is not a lawyer's review**; the blank workbook, `out/precision/isabet-ornegi.xlsx`, is
there for one.

- 145 of 149 judged findings are right (one unsure: whether Law 2981 is in fact repealed). Weighted by kind: 98.8%.
- 29 of the 145 are deliberate references: the target is gone, but the citing text meant it that way, and nothing needs
  fixing. Leaving those out, 77% of findings are live problems: a regulation whose legal basis article was repealed, a
  law that still points at a repealed article, a clause that cites a bent the article never had.
- 4 are wrong. Two read mevzuat.gov.tr's table of amending acts, appended after the last article, as if it were that
  article's text. That was a whole class of about 20 findings; the parser now recognises the table and they are gone.
  One tied a reference to another regulation's article 8 to the citing regulation's own article 8. One misread the
  structure of Law 2547's article 7.
- Some are drafting errors no amendment caused: Law 5510 temporary art. 60 cites a bent (e) its fourth paragraph never had;
  a regulation's article 16 letters its bents ğ, ı, i, skipping h, and then cites (h); Labour Law art. 30 says "aynı Kanun"
  after naming Law 5378 but means Law 506.

The sample has 82 repealed-article findings and only 5–12 of each smaller kind, so the per-kind figures for the small
kinds have wide intervals; the report gives them.

**Second reading of every finding** (Dec 10, 2026; [`out/llm/combined.md`](out/llm/combined.md)). `trlaw.llmcheck` gives a
model each finding with the citing passage and the whole target article, taken from the raw downloaded text, and asks for
one of the four verdicts and a one-sentence reason. Claude Haiku read all of them. The 62 it called wrong or could not
decide were read again by Claude Opus, and its wrong verdicts were checked by hand against the texts (two were overruled).

- Of 1,174 published broken citations (1,065 distinct), the merged reading calls 829 right and live, 342 right but
  deliberate, and 3 wrong. The 3 are known one-offs: Military Penal Code art. 193 naming article 169 of the old 1286
  code, a regulation citing article 8 of another regulation named just before, and Law 2547 art. 7(e).
- On the 142 sampled findings both readings could decide, the merged reading and the close reading agree on right vs wrong
  for 141. The models call more references deliberate than the close reading did (46 against 29), so the split between
  live and deliberate is the softer number.
- The models' wrong verdicts found program errors, which were fixed rather than just labelled: a repealed article whose
  part was later written again (5434 ek madde 70) counted as wholly repealed; the editors' table of amending acts with its
  heading in a table cell; an amending law's own transitional text copied into the act it amended, where "bu Kanunun 53
  üncü maddesi ile kaldırılan" means the amending law; and a removal credited to the first repeal of an article that was
  re-enacted and repealed again.
- Many of Haiku's doubts were about the material it was shown, not the finding: "MADDE 2" matched inside "EK MADDE 2", the
  citing passage was found in the purpose article instead of the citing one, and long articles were cut. Those were
  fixed before the second reading.

The verdicts are a model's, not a lawyer's. The page shows them under the findings the models doubted, and the Excel and
SQLite downloads carry them in two columns.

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

## Limits

- **Editorial texts.** The consolidated texts are the editors' rendering, not the Resmî Gazete originals. A missing provision can
  be an editing artefact; for each core finding the report quotes the text so it can be checked against the source.
- **Uncovered citations.** References to other kinds of documents are recognised but not resolved: regulations cited from laws,
  communiqués, EU acts, international agreements.
- **Precision first.** The scope rules prefer to skip doubtful references, and the skip counters are in the report. Every
  dangling/missing candidate was read by hand, in the core legislation and in the agency regulations. The others are measured
  on a random sample (see [Measured precision](#measured-precision)).
- **Editors' tables.** mevzuat.gov.tr appends a table of amending acts to many texts. Where the parser does not recognise its
  heading, the table is read as the last article's text and its entries become false findings (about 20 at present).
- **Deliberate references.** About a fifth of the findings point at a repealed provision on purpose (transitional
  provisions, entry-into-force clauses). They are reported, because a reader still cannot find the target, but they are
  not errors in the law.
- **Repealed-law list.** mevzuat.gov.tr's list is partial, so some citations of repealed laws show up only as unresolved.
- **Abolished institutions.** The list (`OUTDATED` in `check.py`) is curated by hand and incomplete.

## Layout

```
trlaw/fetch.py     download index + texts
trlaw/textify.py   Word HTML -> paragraphs + footnotes
trlaw/parse.py     paragraphs -> article tree with status and provenance
trlaw/refs.py      reference extraction and scope rules
trlaw/check.py     resolution and findings
trlaw/report.py    out/REPORT.md
trlaw/graph.py     act-to-act citation graph, topic groups, out/graph/index.html
trlaw/graph_page.html the page template (Turkish UI: Keşfet, Kanun kontrolü, Veriyi indir)
trlaw/export.py    out/graph/indir/: Excel workbook and SQLite database of the same data
trlaw/precision.py random sample of findings for hand review, and its scoring
trlaw/llmcheck.py  second reading of every finding by a language model (packets, batches, merge, agreement)
trlaw/billfetch.py law texts and committee reports from tbmm.gov.tr
trlaw/bill.py      law text -> amending operations
trlaw/billcheck.py backtest, lint, post-bill model
trlaw/billreport.py out/BILLS.md
data/index/        listing snapshot (raw texts and parses are not committed)
data/bills/        law texts from tbmm.gov.tr
out/               findings, stats, redirect clauses, report; bill results in out/bills/ and out/BILLS.md
out/precision/     the random sample (blank), marked copies, and their scores
out/llm/           packets, each model's verdicts (*.jsonl), summaries (*.md), the merged verdicts (combined.*)
```
