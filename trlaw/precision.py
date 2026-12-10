"""Measure how many published broken-citation findings are right.

    python -m trlaw.precision sample [--n 150] [--seed 2026]
        -> out/precision/isabet-ornegi.xlsx   (for a lawyer to mark)
           out/precision/isabet-ornegi.json   (the drawn rows, for reproducing the draw)
    python -m trlaw.precision score out/precision/isabet-ornegi.xlsx
        -> out/precision/sonuc.md, out/precision/sonuc.json

The draw is stratified by finding kind: every kind gets at least MIN_PER_KIND rows (all of
them if it has fewer), and the rest of the sample is shared out in proportion to the kind's
size. The overall precision is the per-kind precision weighted by each kind's share of all
findings, so the small kinds that are oversampled do not skew it. Rows marked "Emin değilim"
are reported but left out of the rate.

Each row carries a stable key (kind, act, place, citation text), so a marked sample can still
be scored after the data is regenerated; rows whose finding no longer exists are reported.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import export

OUT = export.ROOT / "out" / "precision"
MIN_PER_KIND = 6
HIST = "Doğru ama tarihsel ya da kasıtlı"
VERDICTS = ["Doğru", HIST, "Yanlış", "Emin değilim"]
REASONS = [
    "Atıf yanlış okundu",
    "Yanlış mevzuata bağlandı",
    "Atıf yapılan hüküm aslında yürürlükte",
    "Atıf, değişiklik ya da yeniden düzenleme ile geçerli hale gelmiş",
    "mevzuat.gov.tr metni eksik ya da hatalı derlenmiş",
    "Diğer (nota yazın)",
]
COLS = ["No", "Sorun", "Atfın geçtiği mevzuat", "Atfın yeri", "Atıf ifadesi", "Metinden alıntı",
        "Atıf yapılan mevzuat", "Atıf yapılan hüküm", "Hükmü kaldıran", "Kaldırılma tarihi", "Not",
        "Atfın geçtiği metin (mevzuat.gov.tr)", "Atıf yapılan metin (mevzuat.gov.tr)",
        "Karar", "Yanlışsa neden", "Açıklama", "Anahtar"]


def key(row: list) -> str:
    # kind, act id, place, citation text: what identifies a finding across rebuilds
    return hashlib.sha1("\x1f".join(map(str, (row[0], row[2], row[3], row[4]))).encode()).hexdigest()[:12]


def allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    take = {k: min(s, MIN_PER_KIND) for k, s in sizes.items()}
    rest = n - sum(take.values())
    pool = {k: s - take[k] for k, s in sizes.items() if s > take[k]}
    total = sum(pool.values())
    if rest > 0 and total:
        share = {k: rest * v / total for k, v in pool.items()}
        for k, v in share.items():
            take[k] += int(v)
        # largest remainders get the leftover rows
        left = rest - sum(int(v) for v in share.values())
        for k in sorted(share, key=lambda k: share[k] - int(share[k]), reverse=True)[:left]:
            take[k] += 1
    return {k: min(v, sizes[k]) for k, v in take.items()}


def draw(n: int, seed: int) -> tuple[list[list], dict[str, int], dict]:
    d = json.loads((export.OUT / "graph.json").read_text())
    head, rows = export.tables(d)["bozuk_atiflar"]
    link = {nd[0]: export.act_link(nd) for nd in d["nodes"]}
    by_kind = defaultdict(list)
    for r in rows:
        by_kind[r[0]].append(r)
    sizes = {k: len(v) for k, v in by_kind.items()}
    take = allocate(sizes, n)
    rng = random.Random(seed)
    picked = []
    for k in sorted(by_kind):
        picked += rng.sample(sorted(by_kind[k], key=key), take[k])
    rng.shuffle(picked)  # mixed order, so the reader is not primed by a run of one kind
    out = []
    for i, r in enumerate(picked, 1):
        (kind, act, act_id, place, cited, target, target_id, tplace, remover, removed,
         _author, _authored, note, context, _topic, act_url) = r
        out.append([i, kind, act, place, cited, context, target, tplace, remover, removed, note,
                    act_url, link.get(target_id, ""), "", "", "", key(r)])
    return out, sizes, d["meta"]


def write_sample(rows: list[list], sizes: dict[str, int], meta: dict, seed: int, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    info = wb.active
    info.title = "Nasıl"
    taken = Counter(r[1] for r in rows)
    lines = [
        ("Bozuk atıf bulgularının isabet kontrolü", 14),
        (f"Sitedeki {sum(sizes.values()):,} bulgudan {len(rows)} tanesi rastgele seçildi (veri: {meta['as_of']}, tohum {seed}).".replace(",", "."), 0),
        ("", 0),
        ("Her satır için", 12),
        ("1. \"Atfın geçtiği metin\" bağlantısını açın ve \"Atfın yeri\"ndeki maddeyi bulun.", 0),
        ("2. Atıf ifadesinin gerçekten \"Atıf yapılan mevzuat\" ve \"Atıf yapılan hüküm\"e yöneldiğini kontrol edin.", 0),
        ("3. \"Atıf yapılan metin\" bağlantısını açın: hüküm gerçekten mülga mı, iptal mi, ya da hiç yok mu?", 0),
        ("4. \"Karar\" sütununda listeden seçin: Doğru, Doğru ama tarihsel ya da kasıtlı, Yanlış ya da Emin değilim.", 0),
        ("5. Yanlışsa \"Yanlışsa neden\" sütunundan bir neden seçin; gerekirse \"Açıklama\"ya kısa bir not yazın.", 0),
        ("", 0),
        ("Bir bulgu ne zaman doğrudur?", 12),
        ("Metindeki atıf, bugün yürürlükte olmayan (ya da hiç var olmayan) bir hükmü gösteriyorsa ve bunu okuyan biri", 0),
        ("hükmü metinden bulamayacaksa, bulgu doğrudur. Kaldırılan hükmün yerine başka bir hüküm konmuş ve atıf ona", 0),
        ("kendiliğinden yönelmişse (ör. \"yapılan atıflar … yapılmış sayılır\" hükmü varsa) bulgu yanlıştır.", 0),
        ("Atıf gerçekten yürürlükte olmayan bir hükmü gösteriyor ama bu bilerek yapılmışsa \"Doğru ama tarihsel ya da kasıtlı\" seçin:", 0),
        ("geçiş hükmünün eski kanuna atfı, bir yürürlük maddesinin madde listesi, metnin kendisinin \"mülga\" dediği hüküm gibi.", 0),
        ("", 0),
        ("Örnekteki bulgu türleri (türü az olanlardan daha fazla seçildi; sonuç türlerin gerçek oranına göre tartılır)", 12),
    ] + [(f"{k}: {taken[k]} satır (toplam {sizes[k]:,})".replace(",", "."), 0) for k in sorted(sizes, key=sizes.get, reverse=True)] + [
        ("", 0),
        ("\"Anahtar\" sütununu değiştirmeyin: sonuçlar veriyle bu sütun üzerinden eşleşir.", 0),
        ("Bitince dosyayı kaydedip geri gönderin; isabet oranı şu komutla hesaplanır: python -m trlaw.precision score <dosya> --by \"<inceleyen>\"", 0),
    ]
    for r, (text, size) in enumerate(lines, 1):
        c = info.cell(row=r, column=1, value=text)
        if size:
            c.font = Font(bold=True, size=size)
    info.column_dimensions["A"].width = 120

    ws = wb.create_sheet("Örnek")
    ws.append(COLS)
    for r in rows:
        ws.append(r)
    mark = PatternFill("solid", fgColor="FFF4D6")
    vk, vr, vn = (COLS.index(c) + 1 for c in ("Karar", "Yanlışsa neden", "Açıklama"))
    for c in ws[1]:
        c.font = Font(bold=True)
        c.alignment = Alignment(vertical="top", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
        for j in (vk, vr, vn):
            row[j - 1].fill = mark
        for j in (COLS.index("Atfın geçtiği metin (mevzuat.gov.tr)"), COLS.index("Atıf yapılan metin (mevzuat.gov.tr)")):
            if row[j].value:
                row[j].hyperlink = row[j].value
                row[j].value = "Aç"
                row[j].font = Font(color="1D4ED8", underline="single")
    last = len(rows) + 1
    dv1 = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
    lists = wb.create_sheet("Listeler")
    for i, reason in enumerate(REASONS, 1):
        lists.cell(row=i, column=1, value=reason)
    lists.sheet_state = "hidden"
    dv2 = DataValidation(type="list", formula1=f"Listeler!$A$1:$A${len(REASONS)}", allow_blank=True)
    for dv, j in ((dv1, vk), (dv2, vr)):
        ws.add_data_validation(dv)
        dv.add(f"{get_column_letter(j)}2:{get_column_letter(j)}{last}")
    widths = {"No": 5, "Sorun": 18, "Atfın geçtiği mevzuat": 26, "Atfın yeri": 16, "Atıf ifadesi": 30,
              "Metinden alıntı": 60, "Atıf yapılan mevzuat": 26, "Atıf yapılan hüküm": 16, "Hükmü kaldıran": 18,
              "Kaldırılma tarihi": 12, "Not": 14, "Karar": 14, "Yanlışsa neden": 30, "Açıklama": 30, "Anahtar": 14}
    for j, h in enumerate(COLS, 1):
        ws.column_dimensions[get_column_letter(j)].width = widths.get(h, 12)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLS))}{last}"
    wb.active = 1
    wb.save(path)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 1.0)
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, c - h), min(1.0, c + h))


def score(path: Path, by: str = "") -> dict:
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True)["Örnek"]
    it = ws.iter_rows(values_only=True)
    head = list(next(it))
    ix = {h: head.index(h) for h in ("Sorun", "Karar", "Yanlışsa neden", "Açıklama", "Anahtar", "No")}
    rows = [r for r in it if r and r[ix["Anahtar"]]]
    d = json.loads((export.OUT / "graph.json").read_text())
    found = export.tables(d)["bozuk_atiflar"][1]
    live = {key(r) for r in found}
    # weights: the kind sizes at the time of the draw (the marked file may have been renamed)
    drawn = OUT / "isabet-ornegi.json"
    sizes = json.loads(drawn.read_text())["sizes"] if drawn.exists() else Counter(r[0] for r in found)

    per = defaultdict(lambda: Counter())
    reasons, gone, wrong = Counter(), [], []
    for r in rows:
        v = (r[ix["Karar"]] or "").strip()
        kind = r[ix["Sorun"]]
        per[kind][v or "boş"] += 1
        if r[ix["Anahtar"]] not in live:
            gone.append(r[ix["No"]])
        if v == "Yanlış":
            reasons[r[ix["Yanlışsa neden"]] or "neden yok"] += 1
            wrong.append((r[ix["No"]], kind, r[ix["Yanlışsa neden"]] or "", r[ix["Açıklama"]] or ""))
    total = sum(sizes.values())
    kinds = []
    est, est_live, judged_all, right_all, hist_all = 0.0, 0.0, 0, 0, 0
    for k in sorted(sizes, key=sizes.get, reverse=True):
        c = per.get(k, Counter())
        live, hist, bad = c["Doğru"], c[HIST], c["Yanlış"]
        right = live + hist
        n = right + bad
        lo, hi = wilson(right, n)
        p = right / n if n else None
        kinds.append({"kind": k, "population": sizes[k], "judged": n, "right": right, "historical": hist, "wrong": bad,
                      "unsure": c["Emin değilim"], "blank": c["boş"], "precision": p, "ci95": [lo, hi]})
        if p is not None:
            est += sizes[k] / total * p
            est_live += sizes[k] / total * live / n
        hist_all += hist
        judged_all += n
        right_all += right
    covered = sum(sizes[k["kind"]] for k in kinds if k["judged"]) / total
    # weighted Wilson-style interval is overkill here; report the stratified point estimate and,
    # for reference, the unweighted interval over all judged rows
    res = {"file": path.name, "by": by, "scored": date.today().isoformat(), "rows": len(rows), "judged": judged_all,
           "right": right_all, "historical": hist_all, "weighted_precision": est / covered if covered else None,
           "weighted_live": est_live / covered if covered else None,
           "population_covered": covered, "unweighted_ci95": wilson(right_all, judged_all),
           "kinds": kinds, "wrong_reasons": dict(reasons), "wrong_rows": wrong, "no_longer_in_data": gone}
    return res


def write_score(res: dict) -> Path:
    pct = lambda x: "–" if x is None else f"%{x * 100:.1f}".replace(".", ",")
    stem = Path(res["file"]).stem
    L = ["# Bozuk atıf bulgularının isabeti", "",
         f"Dosya: `{res['file']}`" + (f", inceleyen: {res['by']}" if res["by"] else "") + f", hesaplandı: {res['scored']}.", "",
         f"İşaretlenen {res['judged']} satırın {res['right']}'i doğru; bunların {res['historical']}'i tarihsel ya da kasıtlı bir atıf "
         "(atıf gerçekten yürürlükte olmayan bir hükmü gösteriyor ama bu bilerek yapılmış). "
         f"Türlerin gerçek oranına göre tartılmış isabet **{pct(res['weighted_precision'])}** "
         f"(tartısız %95 aralık: {pct(res['unweighted_ci95'][0])}–{pct(res['unweighted_ci95'][1])}); "
         f"tarihsel ve kasıtlı atıflar dışarıda bırakılırsa, düzeltilmesi gereken gerçek sorunların payı **{pct(res['weighted_live'])}**.", "",
         "| Bulgu türü | Toplam | İşaretlenen | Doğru | …tarihsel/kasıtlı | Yanlış | Emin değil | Boş | İsabet | %95 aralık |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for k in res["kinds"]:
        L.append(f"| {k['kind']} | {k['population']} | {k['judged']} | {k['right']} | {k['historical']} | {k['wrong']} | {k['unsure']} | "
                 f"{k['blank']} | {pct(k['precision'])} | {pct(k['ci95'][0])}–{pct(k['ci95'][1])} |")
    if res["wrong_reasons"]:
        L += ["", "## Yanlış bulguların nedenleri", ""] + [f"- {r}: {n}" for r, n in Counter(res["wrong_reasons"]).most_common()]
        L += ["", "| No | Tür | Neden | Açıklama |", "|---:|---|---|---|"] + [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in res["wrong_rows"]]
    if res["no_longer_in_data"]:
        L += ["", f"Güncel veride artık bulunmayan satırlar: {', '.join(map(str, res['no_longer_in_data']))}."]
    out = OUT / f"sonuc-{stem}.md"
    out.write_text("\n".join(L) + "\n")
    out.with_suffix(".json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--n", type=int, default=150)
    s.add_argument("--seed", type=int, default=2026)
    c = sub.add_parser("score")
    c.add_argument("file", type=Path)
    c.add_argument("--by", default="", help="who marked the file, recorded in the result")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.cmd == "sample":
        rows, sizes, meta = draw(a.n, a.seed)
        path = OUT / "isabet-ornegi.xlsx"
        write_sample(rows, sizes, meta, a.seed, path)
        path.with_suffix(".json").write_text(json.dumps(
            {"seed": a.seed, "n": len(rows), "as_of": meta["as_of"], "sizes": sizes,
             "rows": [dict(zip(COLS, r)) for r in rows]}, ensure_ascii=False, indent=1))
        print(f"{len(rows)} satır -> {path}")
        for k, v in sorted(Counter(r[1] for r in rows).items(), key=lambda x: -x[1]):
            print(f"  {v:4}  {k}  (toplam {sizes[k]})")
    else:
        res = score(a.file, a.by)
        print(write_score(res).read_text())


if __name__ == "__main__":
    main()
