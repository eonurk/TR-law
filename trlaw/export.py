"""Downloadable copies of the graph data: an Excel workbook for lawyers and a SQLite database.

Both are written from the same payload the page reads (graph.json), with the page's own
wording: act names, "Madde 7, fıkra 3", "6111 sayılı Kanun", dates as 12.07.2013.

    python3 -m trlaw.export        # after python3 -m trlaw.graph
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "graph"
DL = OUT / "indir"

TYPE_NAME = ["Kanun", "Kanun hükmünde kararname", "Cumhurbaşkanlığı kararnamesi", "Tüzük",
             "Cumhurbaşkanlığı / Bakanlar Kurulu yönetmeliği", "Kurum ve kuruluş yönetmeliği",
             "Yürürlükten kalkmış kanun"]
PROBLEM = {
    "ref_to_repealed": "Mülga maddeye atıf", "ref_to_repealed_fikra": "Mülga fıkraya atıf",
    "annulled": "AYM'nin iptal ettiği hükme atıf", "ref_to_repealed_act": "Mülga kanuna atıf",
    "dangling_ref": "Var olmayan maddeye atıf", "missing_fikra": "Var olmayan fıkraya atıf",
    "missing_bent": "Var olmayan bende atıf", "ambiguous_same": "Belirsiz “aynı Kanun” atfı",
    "old_act_name": "Eski kanun adıyla atıf", "name_number_conflict": "Ad ile numara çelişiyor",
}
SMALL = {"ve", "ile", "veya", "için"}


def tr_lower(s: str) -> str:
    return s.replace("I", "ı").replace("İ", "i").lower()


def tr_cap(w: str) -> str:
    if not w:
        return w
    first = {"i": "İ", "ı": "I"}.get(w[0], w[0].upper())
    return first + w[1:]


def tcase(s: str) -> str:
    words = tr_lower(str(s)).split()
    return " ".join(w if i and w in SMALL else tr_cap(w) for i, w in enumerate(words))


def act_name(n: list) -> str:
    t, no, title = n[1], n[2], tcase(n[3])
    if t == 0:
        return f"{no} sayılı {title}"
    if t == 1:
        return f"{no} sayılı KHK"
    if t == 2:
        return f"{no} sayılı CBK"
    if t == 6:
        return f"{no} sayılı Kanun (mülga)"
    return title


def act_link(n: list) -> str:
    if not n[13]:
        return ""
    return f"https://www.mevzuat.gov.tr/mevzuat?MevzuatNo={n[2]}&MevzuatTur={n[13]}&MevzuatTertip={n[14]}"


def place_long(v: str) -> str:
    t = str(v or "").strip()
    m = re.match(r"^(.*?madde [^/]+?(?:/[A-ZÇĞİÖŞÜ](?=/|$))?)(?:/(\d+))?(?:/(.+))?$", t)
    if not m:
        return tr_cap(t)
    out = tr_cap(m.group(1))
    if m.group(2):
        out += f", {m.group(2)}. paragraf" if int(m.group(2)) > 12 else f", fıkra {m.group(2)}"
    if m.group(3):
        out += f", bent ({m.group(3)})"
    return out


def act_label(v: str) -> str:
    v = str(v or "").strip()
    if not v or re.search(r"\bNone\b", v):
        return ""
    if v == "AYM":
        return "Anayasa Mahkemesi kararı"
    m = re.match(r"^amending regulation \(RG (\d+)\)$", v)
    if m:
        return f"değişiklik yönetmeliği ({m.group(1)} sayılı Resmî Gazete)"
    m = re.match(r"^(K|KHK|CBK|KY|CBY|T) (\d+)( \(original text\))?$", v)
    if not m:
        return v
    t, no, first = m.groups()
    word = {"K": "Kanun", "KHK": "KHK", "CBK": "CBK"}.get(t)
    if word:
        return f"{no} sayılı {word}" + (" (ilk metin)" if first else "")
    if first:
        return {"KY": "yönetmeliğin ilk metni", "CBY": "Cumhurbaşkanlığı yönetmeliğinin ilk metni",
                "T": "tüzüğün ilk metni"}[t]
    return {"KY": "yönetmelik", "CBY": "Cumhurbaşkanlığı yönetmeliği", "T": "tüzük"}[t]


def tr_date(v: str) -> str:
    m = re.match(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})$", str(v or ""))
    return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{m.group(3)}" if m else str(v or "")


def tables(d: dict) -> dict[str, tuple[list[str], list[list]]]:
    N, kinds, topics = d["nodes"], d["kinds"], d["meta"]["topics"]
    topic = lambda n: topics[n[15]]["name"] if n[15] >= 0 else ""
    acts = [[n[0], TYPE_NAME[n[1]], n[2], act_name(n), tcase(n[3]), topic(n), n[9], n[8], n[10], n[12], act_link(n)]
            for n in N]
    links = [[N[s][0], act_name(N[s]), N[t][0], act_name(N[t]), c, b] for s, t, c, b, *_ in d["edges"] if s != t]
    cites = [[N[s][0], act_name(N[s]), place_long(a), N[t][0], act_name(N[t]), place_long(b)]
             for s, t, c, br, cl in d["edges"] if s != t for a, b in cl]
    found = []
    for i, rows in d["findings"].items():
        n = N[int(i)]
        for f in rows:
            k, place, cited, tgt, tplace, author, authored, remover, removed, timeline, context = f[:11]
            target = "Aynı mevzuat" if tgt == int(i) else act_name(N[tgt]) if tgt >= 0 else (f[11] or {}).get("cited_name", "")
            found.append([PROBLEM[kinds[k]], act_name(n), n[0], place_long(place), cited, target,
                          N[tgt][0] if tgt >= 0 else "", place_long(tplace), act_label(remover), tr_date(removed),
                          act_label(author), tr_date(authored),
                          "Yazıldığında da geçersizdi" if timeline == "born_broken" else "",
                          context, topic(n), act_link(n)])
    found.sort(key=lambda r: (r[1], r[3]))
    tops = [[t["name"], t["size"], sum(N[j][10] for j in range(len(N)) if N[j][15] == k),
             "; ".join(act_name(N[j]) for j in t["top"][:5])] for k, t in enumerate(topics)]
    return {
        "bozuk_atiflar": (["Sorun", "Atfın geçtiği mevzuat", "Mevzuat kimliği", "Atfın yeri", "Atıf ifadesi",
                           "Atıf yapılan mevzuat", "Atıf yapılan mevzuat kimliği", "Atıf yapılan hüküm",
                           "Hükmü kaldıran", "Kaldırılma tarihi", "Atfı metne getiren", "Getirilme tarihi",
                           "Not", "Metinden alıntı", "Konu", "mevzuat.gov.tr bağlantısı"], found),
        "mevzuat": (["Kimlik", "Tür", "Numara", "Kısa ad", "Tam ad", "Konu", "Atıf yaptığı mevzuat sayısı",
                     "Ona atıf yapan mevzuat sayısı", "Metnindeki bozuk atıf", "Ona yapılan bozuk atıf",
                     "mevzuat.gov.tr bağlantısı"], acts),
        "atif_baglari": (["Atıf yapan kimlik", "Atıf yapan", "Atıf yapılan kimlik", "Atıf yapılan", "Atıf sayısı",
                          "Bozuk atıf sayısı"], links),
        "atiflar": (["Atıf yapan kimlik", "Atıf yapan", "Atfın yeri", "Atıf yapılan kimlik", "Atıf yapılan",
                     "Atıf yapılan hüküm"], cites),
        "konular": (["Konu", "Mevzuat sayısı", "Bozuk atıf", "Öne çıkan mevzuat"], tops),
    }


SHEETS = [("bozuk_atiflar", "Bozuk atıflar"), ("mevzuat", "Mevzuat"), ("konular", "Konular"),
          ("atif_baglari", "Atıf bağları"), ("atiflar", "Tüm atıflar")]


def write_xlsx(t: dict, meta: dict, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    info = wb.active
    info.title = "Okuyun"
    lines = [
        ("Mevzuat Atıf Kontrolü: Türk mevzuatında atıflar ve bozuk atıflar", True),
        (f"Kaynak: mevzuat.gov.tr'deki güncel metinler, {tr_date('.'.join(reversed(meta['as_of'].split('-'))))} itibarıyla. Kaynak kodu ve yöntem: https://github.com/eonurk/TR-law", False),
        ("", False),
        ("Önemli: bu sonuçlar tamamen doğru olmayabilir", True),
        ("Bulgular bir bilgisayar programının mevzuat metinlerini otomatik taramasıyla çıkarıldı; çoğu bir hukukçu tarafından tek tek kontrol edilmedi.", False),
        ("Bazı bulgular yanlış olabilir, bazı bozuk atıflar da gözden kaçmış olabilir.", False),
        ("Rastgele seçilen 150 bulgu kaynak metinle karşılaştırıldı: karar verilebilen 149 bulgunun 145'i doğru çıktı; doğruların beşte biri kadarı bilerek yapılmış atıflardı.", False),
        ("Bu karşılaştırmayı bir hukukçu değil, bir yapay zekâ modeli (Claude) yaptı.", False),
        ("mevzuat.gov.tr'deki metinler derlenmiş metinlerdir; bağlayıcı olan, Resmî Gazete'de yayımlanan metindir.", False),
        ("Bu dosya hukuki görüş ya da tavsiye değildir. Bir bulguya dayanmadan önce ilgili hükmü resmî metinden doğrulayın.", False),
        ("Mevzuat Atıf Kontrolü bağımsız bir projedir; mevzuat.gov.tr, Cumhurbaşkanlığı ya da herhangi bir kamu kurumuyla bağlantısı yoktur.", False),
        ("", False),
        ("Sayfalar", True),
        ("Bozuk atıflar: mülga, iptal edilmiş ya da hiç var olmayan bir hükme yapılan her atıf, satır satır.", False),
        ("Mevzuat: taranan her kanun, KHK, CBK, tüzük ve yönetmelik; atıf ve bozuk atıf sayılarıyla.", False),
        ("Konular: birbirine sık atıf yapan mevzuatın oluşturduğu konu grupları.", False),
        ("Atıf bağları: iki mevzuat arasındaki atıfların toplamı (bir satır = bir mevzuat çifti).", False),
        ("Tüm atıflar: mevzuat arasındaki her tek atıf, maddesiyle.", False),
        ("", False),
        ("Okurken", True),
        ("Fıkra numaraları paragraf sırasıyla sayılır. Harfli bölümlere ayrılmış uzun maddelerde 12'den büyük numaralar \"paragraf\" olarak yazıldı.", False),
        ("Konu adları, her grubun içindeki temel kanuna göre verildi.", False),
    ]
    for r, (text, bold) in enumerate(lines, 1):
        c = info.cell(row=r, column=1, value=text)
        c.font = Font(bold=bold, size=14 if r == 1 else 11)
    info.column_dimensions["A"].width = 120
    for key, title in SHEETS:
        head, rows = t[key]
        ws = wb.create_sheet(title)
        ws.append(head)
        for row in rows:
            ws.append(row)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.alignment = Alignment(vertical="top", wrap_text=True)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for j, h in enumerate(head, 1):
            sample = [len(str(r[j - 1])) for r in rows[:300]] or [0]
            ws.column_dimensions[get_column_letter(j)].width = max(12, min(60, max(len(h), sorted(sample)[int(len(sample) * .9)]) + 2))
    wb.save(path)


def write_sqlite(t: dict, path: Path) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    cols = {
        "bozuk_atiflar": "sorun, kaynak_mevzuat, kaynak_id, kaynak_yer, atif_ifadesi, hedef_mevzuat, hedef_id, hedef_hukum, kaldiran, kaldirilma_tarihi, getiren, getirilme_tarihi, notu, alinti, konu, baglanti",
        "mevzuat": "id PRIMARY KEY, tur, numara, kisa_ad, tam_ad, konu, atif_yaptigi_mevzuat, atif_alan_mevzuat, bozuk_atif, ona_bozuk_atif, baglanti",
        "atif_baglari": "kaynak_id, kaynak, hedef_id, hedef, atif_sayisi INTEGER, bozuk_atif INTEGER",
        "atiflar": "kaynak_id, kaynak, kaynak_yer, hedef_id, hedef, hedef_hukum",
        "konular": "konu, mevzuat_sayisi INTEGER, bozuk_atif INTEGER, one_cikan",
    }
    for key, (head, rows) in t.items():
        db.execute(f"CREATE TABLE {key} ({cols[key]})")
        db.executemany(f"INSERT INTO {key} VALUES ({','.join('?' * len(head))})", rows)
    db.execute("CREATE INDEX atiflar_kaynak ON atiflar(kaynak_id)")
    db.execute("CREATE INDEX atiflar_hedef ON atiflar(hedef_id)")
    db.execute("CREATE INDEX bozuk_kaynak ON bozuk_atiflar(kaynak_id)")
    db.commit()
    db.execute("VACUUM")
    db.close()


def main(d: dict | None = None) -> dict:
    d = d or json.loads((OUT / "graph.json").read_text(encoding="utf-8"))
    DL.mkdir(parents=True, exist_ok=True)
    t = tables(d)
    write_xlsx(t, d["meta"], DL / "trlaw-mevzuat-atiflari.xlsx")
    db = DL / "trlaw-mevzuat-atiflari.sqlite"
    write_sqlite(t, db)
    import zipfile
    with zipfile.ZipFile(DL / "trlaw-mevzuat-atiflari.sqlite.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(db, db.name)
    db.unlink()
    sizes = {p.name: p.stat().st_size for p in DL.iterdir() if p.is_file()}
    sizes["graph.json"] = (OUT / "graph.json").stat().st_size
    return {"rows": {k: len(v[1]) for k, v in t.items()}, "sizes": sizes}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=1))
