# Bill linting

Step 2 checks a law's amending operations against the corpus before they take effect. It reads the law text as
adopted by the Grand National Assembly, turns each amending sentence into operations, and checks them against the
consolidated corpus. Then it applies them to a model of the amended articles and checks the references in the new text
against that post-bill state. For laws with structural changes, the Lean kernel re-checks those verdicts against the same model.

## Parser coverage

153 laws fetched from tbmm.gov.tr (numbers 7447–7599); 65 amend other acts. They contain 2,706 operations, each a place in an act plus a verb:

| verb | operations |
|---|---:|
| amend (değiştirilmiş) | 1,308 |
| add (eklenmiş) | 1,075 |
| repeal (yürürlükten kaldırılmış) | 102 |
| strike (çıkarılmış) | 101 |
| re-enact (yeniden düzenlenmiş) | 94 |
| renumber (teselsül / olarak) | 26 |

0 operative lines produced no operation (`Parsed.unparsed`).

## Backtest on laws the corpus has absorbed

Once mevzuat.gov.tr consolidates a law, the amended provisions carry a mark that names the law and its article:
“(Değişik: 4/12/2025-7566/9 md.)” or a footnote. These marks are an independent record of what each article of the law did.
For the 40 laws of 2026 (7560–7599), each parsed operation is matched against them:

| | |
|---|---:|
| operations | 881 |
| traced to a mark from the same article of the law | 817 |
| traced to a mark from another article of the law | 3 |
| no mark | 44 |
| target has no article (tariff sections of 492) / outside the model | 11 / 6 |
| **precision** (operations confirmed by a mark) | **94.6%** |
| no mark, but the change is in the text (new wording present, struck wording gone) | 41 |
| **confirmed** by a mark or by the text | **99.3%** |
| marks in the corpus from these laws | 486 |
| **recall** (marks explained by an operation) | **97.7%** |

Most unmarked operations are ibare swaps that the editors applied without a “Değişik” mark: Law 7576 renamed
“Bakanlık” to “Genel Müdürlük” throughout 4915 and 2873, and mevzuat.gov.tr shows the new wording with no mark.
The operations confirmed neither way, read by hand:

- 7574 MADDE 28, K-2918-5 madde 103 / başlık: correct parse; the law puts this article into force on 1/1/2027, so the corpus does not show it yet
- 7574 MADDE 28, K-2918-5 madde 103 / fıkra 1: correct parse; the law puts this article into force on 1/1/2027, so the corpus does not show it yet
- 7576 MADDE 28 (3) a), K-4915-5 madde 4 / fıkra 2: correct parse; Law 7584 (art. 22) later rewrote the whole fıkra, so the wording 7576 put in is gone

## Laws not yet consolidated

A law that has left no mark anywhere in the corpus, and was adopted shortly before the corpus was fetched, has not
been consolidated yet. For such a law the corpus is still its pre-bill state, so it can be linted as a bill. Of the
92 fetched laws with no marks, most approve international agreements and amend nothing. These amend:

| law | accepted | title | operations | errors | warnings | Lean |
|---|---|---|---:|---:|---:|---|
| 7599 | 3/12/2026 | YENİLENEBİLİR ENERJİ KAYNAKLARININ ELEKTRİK ENERJİSİ ÜRETİMİ AMAÇLI KU | 18 | 0 | 0 | `TRLaw.Bills.L7599`: 26 claims |

Older laws with no marks were linted too, but against today's corpus rather than the one they amended, so their
findings describe what has changed since:

- **7457** (15/7/2023, 2023 YILI MERKEZİ YÖNETİM BÜTÇE KANUNU İLE BAĞLI CETVELLERİN): no findings; note: MADDE 1: no quoted text for “annex”
- **7512** (30/5/2024, DIŞİŞLERİ TEŞKİLATINI GÜÇLENDİRME VAKFI KANUNU): `target_missing` ek madde 20 fıkra 1 not in K-5510-5; `target_repealed` ek madde 20 (iptal): the bill amends text that is no longer in force; `anchor_missing` anchor “Türk Arkeoloji ve Kültürel Miras Vakfı,” not in the place named
- **7525** (28/7/2024, AVRUPA KONSEYİ İMTİYAZ VE MUAFİYETLERİ UMUMÎ ANLAŞMASINA EK ): no findings; note: 11/7/1972 tarihli ve 1608 sayılı Avrupa Konseyi İmtiyaz ve Muafiyetleri Umumî Anlaşmasına ek Üçüncü Protokolün onaylanmasına dair 29/8/1961 tarihli ve 358 sayılı Kanuna Ek Kanunun: not_in_corpus

### Law 7599: YENİLENEBİLİR ENERJİ KAYNAKLARININ ELEKTRİK ENERJİSİ ÜRETİMİ AMAÇLI KULLANIMINA İLİŞKİN KANUN İLE BAZI KANUNLARDA DEĞİŞİKLİK YAPILMASINA DAİR KANUN

| article | verb | act | place | steps |
|---|---|---|---|---|
| 1 | strike | K-2803-5 | madde 13/A / fıkra 12 / cümle 5 | touchFikra |
| 1 | add | K-2803-5 | madde 13/A | addFikras |
| 1 | amend | K-2803-5 | madde 13/A / mevcut fıkra 14 / cümle 1 | touchFikra |
| 1 | amend | K-2803-5 | madde 13/A / mevcut fıkra 14 / cümle 4 | touchFikra |
| 2 | amend | K-3308-5 | geçici madde 12 / fıkra 1 / cümle 3 | touchFikra |
| 2 | amend | K-3308-5 | geçici madde 12 / fıkra 4 | touchFikra |
| 3 | amend | K-4447-5 | geçici madde 10 / fıkra 12 | touchFikra |
| 3 | amend | K-4447-5 | geçici madde 10 / fıkra 12 | touchFikra |
| 4 | amend | K-4646-5 | madde 4 / fıkra 4 / bent (d) / alt bent (1) / paragraf 1 / cümle 4 | touchFikra |
| 5 | add | K-4646-5 | (whole act) | addArt |
| 6 | add | K-4652-5 | (whole act) | addArt |
| 7 | amend | K-5346-5 | madde 4 / fıkra 2 / cümle 2 | touchFikra |
| 7 | add | K-5346-5 | madde 4 / fıkra 2 | touchFikra |
| 8 | amend | K-5346-5 | madde 6 / fıkra 2 / cümle 1, 2 | touchFikra |
| 9 | add | K-5510-5 | (whole act) | addArt |
| 10 | add | K-5510-5 | (whole act) | addArt |
| 11 | add | K-5520-5 | madde 32 / fıkra 8 | touchFikra |
| 12 | add | K-6446-5 | madde 7 / fıkra 7 | touchFikra |

No findings.

References in the new text, looked up after the bill:

- “53 üncü maddesinde” → K-5237-5 5300: resolves
- “Bu maddenin ondördüncü fıkrasının” → K-2803-5 1301: resolves
- “onbeşinci fıkradaki” → K-2803-5 1301: resolves
- “35 inci maddesinde” → KHK-233-5 3500: resolves
- “53 üncü maddesinde” → K-5237-5 5300: resolves
- “60 ıncı maddesinin birinci fıkrasının (g) bendi” → K-5510-5 6000: resolves

## A bill with errors in it

Enacted laws are mostly clean, as they should be. To show what the linter catches, `examples/law-DEMO.htm` is a short
bill written for this repository: it is **not** a text submitted to the Assembly. It amends real provisions of the
Public Procurement Law (4734). Five of its articles each contain one drafting error of a kind that does reach
enacted texts: renumbering under existing references, wording that an earlier law already changed, a number
that is taken, a repeal of something already repealed, and a self-reference to an article the bill lacks.
Article 6 is a correct amendment, as a control.

| | article | finding |
|---|---|---|
| error | 5 | `impact_repealed`: 22 reference(s) in force cite madde 65 of K-4734-5: repealed after the bill |
| error | 5 | `impact_repealed`: 7 reference(s) in force cite madde 65 fıkra 1 of K-4734-5: repealed after the bill |
| error | 1 | `newtext_sub_missing`: new text cites madde 4 fıkra 1 (ç) of K-5510-5: missing after the bill |
| error | 2 | `ibare_not_found`: “Bakanlar Kurulunca” does not occur in the place named |
| error | 3 | `added_number_taken`: ek madde 13 already exists in K-4734-5 (in_force) |
| error | 4 | `already_repealed`: geçici madde 17 (mulga): already gone before this bill |
| error | 7 | `bill_self_ref`: entry-into-force article 7 names article 9, which the bill lacks |
| warning | 1 | `impact_shifted`: 26 reference(s) in force cite madde 10 fıkra 4 of K-4734-5: shifted after the bill |
| warning | 1 | `impact_shifted`: 2 reference(s) in force cite madde 10 fıkra 5 of K-4734-5: shifted after the bill |

No finding for article 6 (the control). The 28 shifted references keep
their numbers. After the bill, “10 uncu maddenin dördüncü fıkrası” in 26 provisions (18 other acts
among them, mostly procurement regulations) would name the fıkra the bill inserts, not the list of exclusion grounds
they mean. None of this is a syntax error, and nothing in the bill's own text shows it.

`lean/TRLaw/Bills/LDEMO.lean` proves these in the kernel: 2 pre-bill faults (`pre_faults_ok`),
the missing bent in the new text (`post_faults`), and 57 broken references, 28 of them moved
(`impact_ok`). Wording (`ibare_not_found`) and the bill's own article numbers are checked in Python only.

## Findings the linter can report

| kind | meaning |
|---|---|
| `act_unresolved` | a cited act is not in the corpus, or its number and date match no act |
| `act_name_mismatch` | the number names a different act than the title the bill gives |
| `target_missing` | the article, fıkra or bent the operation names does not exist |
| `already_repealed` | the bill repeals something already repealed or annulled |
| `target_repealed` | the bill amends text that is no longer in force (and does not say “mülga”) |
| `reenact_in_force` | “yeniden düzenlenmiş” on a provision that is in force |
| `mulga_claim_mismatch` | the bill calls a place repealed, the corpus has it in force |
| `sentence_out_of_range` | the bill names a sentence past the end of the provision |
| `ibare_not_found` | the quoted wording to replace or strike is not in the place named |
| `ibare_elsewhere` | the quoted wording is not in the place named, but is elsewhere in the article |
| `ibare_ambiguous` | “ibaresi” (one occurrence) but the wording occurs several times |
| `anchor_missing` | the “… sonra gelmek üzere” anchor is not there |
| `added_number_taken` | an added article's number already exists, or the bill adds it twice |
| `added_number_gap` | an added article skips numbers |
| `added_bent_letter` | an added bent's letter does not follow the fıkra's lettering |
| `added_bent_collision` | an added bent reuses a letter with no renumbering stated |
| `newtext_dangling` | the new text cites an article that does not exist after the bill |
| `newtext_ref_repealed` | the new text cites an article repealed (possibly by this bill) |
| `newtext_sub_missing` | the new text cites a fıkra or bent that does not exist after the bill |
| `newtext_outdated_term` | the new text names an abolished institution |
| `impact_repealed` | a reference in force elsewhere in the corpus cites what the bill repeals |
| `impact_shifted` | a reference in force cites a fıkra number that, after the bill, is a different fıkra |
| `bill_self_ref` | the entry-into-force article names an article the bill does not have |
| `conflicting_ops` | two articles of the bill repeal and amend the same place |

## Limits

- **Only enacted texts so far.** The law texts come from tbmm.gov.tr's list of adopted laws. Committee reports
  (*sıra sayısı*) can be fetched (`python -m trlaw.billfetch reports`), but they are PDFs with page furniture and
  are not parsed yet.
- **Consolidated laws can't be linted retroactively.** Once a law is merged, its old wording is gone from the corpus;
  there is no history of earlier versions to roll back to.
- **Sentence-level and wording changes** are checked against the text, but the post-bill model is structural:
  articles, fıkras and bents. A reference into a sentence the bill rewrites is checked only down to its fıkra.
- **Annexes and tariff sections** (cetvel, liste, 492's tariffs) are recognised but not modelled.
