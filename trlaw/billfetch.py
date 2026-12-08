"""Download bill and law texts from the Grand National Assembly (tbmm.gov.tr).

Two sources, both public:

* the law listing (/Yasama/Kanunlar): every enacted law links to a detail
  page, which links the law's text as adopted ("KanunMetni", HTML). Used to
  backtest the bill parser against laws already merged into the corpus, and
  to lint a law that mevzuat.gov.tr has not consolidated yet.
* committee reports (/Yasama/Komisyon-Raporlari): the "sıra sayısı" PDF of a
  bill reported to the plenary, with the text the committee adopted.

Requests are spaced (default 1 s) and cached under data/bills/.

    python -m trlaw.billfetch laws --since 01.01.2026     # data/bills/law-NNNN.{htm,json}
    python -m trlaw.billfetch reports --last 20           # data/bills/ss-NNN.{pdf,txt,json}
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import time
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
BILLS = ROOT / "data" / "bills"
BASE = "https://www.tbmm.gov.tr"
UA = "Mozilla/5.0 (compatible; TR-law reference checker; research)"
TOKEN = "X-CSRF-TOKEN-TBMM-WEB-Mvc-Prod"
TERM_28 = "134155F0-C3D6-4D24-893B-F3A2EF695AE7"  # 28th parliamentary term


class Client:
    def __init__(self, delay: float = 1.0):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.delay = delay
        self._last = 0.0

    def get(self, url: str, **kw) -> requests.Response:
        dt = time.monotonic() - self._last
        if dt < self.delay:
            time.sleep(self.delay - dt)
        self._last = time.monotonic()
        r = self.s.get(url, timeout=60, **kw)
        r.raise_for_status()
        return r

    def post(self, url: str, data: dict) -> requests.Response:
        dt = time.monotonic() - self._last
        if dt < self.delay:
            time.sleep(self.delay - dt)
        self._last = time.monotonic()
        r = self.s.post(url, data=data, timeout=60)
        r.raise_for_status()
        return r

    def token(self, page: str) -> str:
        m = re.search(r'name="' + TOKEN + r'" type="hidden" value="([^"]+)"', self.get(BASE + page).text)
        if not m:
            raise RuntimeError(f"no form token on {page}")
        return m.group(1)


def strip(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def decode(raw: bytes) -> str:
    for enc in ("utf-8", "windows-1254"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


def list_laws(c: Client, since: str, until: str) -> list[dict]:
    """Laws accepted between two dates (dd.mm.yyyy), newest first."""
    tok = c.token("/Yasama/Kanunlar")
    c.post(BASE + "/Yasama/Kanun-Sorgu-Sonuc", {TOKEN: tok, "KanunKabuluBaslangicTarihi": since,
                                                "KanunKabuluBitisTarihi": until})
    r = c.get(BASE + "/Yasama/Kanun-Sorgu-Sonuc-Sayfa", params={
        "KanunKabuluBaslangicTarihi": since, "KanunKabuluBitisTarihi": until, "GecmisDonemdeArama": "false",
        "draw": 1, "start": 0, "length": 1000}, headers={"X-Requested-With": "XMLHttpRequest"})
    def day(s: str) -> date:
        d, m, y = (int(x) for x in re.split(r"[./]", s))
        return date(y, m, d)

    lo, hi = day(since), day(until)
    out = []
    for row in r.json()["data"]:
        # the endpoint ignores the date filter; apply it here
        if not (lo <= day(row["kabulTarihi"]) <= hi):
            continue
        m = re.search(r'href="([^"]+)"', row["kanunlarNoLink"])
        out.append({"no": strip(row["kanunlarNoLink"]), "kabul": row["kabulTarihi"], "title": strip(row["basligi"]),
                    "detail": BASE + m.group(1) if m else None})
    return out


def fetch_law(c: Client, law: dict) -> bool:
    BILLS.mkdir(parents=True, exist_ok=True)
    out = BILLS / f"law-{law['no']}.htm"
    if out.exists():
        return False
    page = c.get(law["detail"]).text
    m = re.search(r'href="(https://cdn\.tbmm\.gov\.tr/[^"]+/KanunMetni/[^"]+\.html?)"', page)
    if not m:
        print(f"  {law['no']}: no text link")
        return False
    text = decode(c.get(m.group(1)).content)
    out.write_text(text)
    (BILLS / f"law-{law['no']}.json").write_text(json.dumps({**law, "text_url": m.group(1)}, ensure_ascii=False, indent=1))
    return True


def list_reports(c: Client, last: int) -> list[dict]:
    tok = c.token("/yasama/komisyon-raporlari")
    c.post(BASE + "/Yasama/KomisyonRaporlari-Sonuc", {TOKEN: tok, "OrtakDonemId": TERM_28})
    r = c.get(BASE + "/Yasama/KomisyonRaporlari-Sonuc-Sayfa", params={
        "OrtakDonemId": TERM_28, "draw": 1, "start": 0, "length": last},
        headers={"X-Requested-With": "XMLHttpRequest"})
    out = []
    for row in r.json()["data"]:
        pdf = re.search(r'href="([^"]+\.pdf)"', row["siraSayisi"])
        law = re.search(r'href="(/Yasama/Kanun/[^"]+)"', row["baslik"])
        out.append({"ss": strip(row["siraSayisi"]), "date": row["dagitimTarihi"], "title": strip(row["baslik"]),
                    "pdf": pdf.group(1) if pdf else None, "law_detail": BASE + law.group(1) if law else None})
    return out


def fetch_report(c: Client, rep: dict) -> bool:
    BILLS.mkdir(parents=True, exist_ok=True)
    pdf = BILLS / f"ss-{rep['ss']}.pdf"
    if pdf.exists() or not rep["pdf"]:
        return False
    pdf.write_bytes(c.get(rep["pdf"]).content)
    txt = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
    (BILLS / f"ss-{rep['ss']}.txt").write_text(txt)
    (BILLS / f"ss-{rep['ss']}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("laws")
    a.add_argument("--since", default="01.01.2026")
    a.add_argument("--until", default=date.today().strftime("%d.%m.%Y"))
    a.add_argument("--delay", type=float, default=1.0)
    b = sub.add_parser("reports")
    b.add_argument("--last", type=int, default=20)
    b.add_argument("--delay", type=float, default=1.0)
    args = ap.parse_args(argv)
    c = Client(args.delay)
    if args.cmd == "laws":
        laws = list_laws(c, args.since, args.until)
        print(f"{len(laws)} laws")
        for law in laws:
            if law["detail"] and fetch_law(c, law):
                print(f"  {law['no']} {law['title'][:80]}")
    else:
        reps = list_reports(c, args.last)
        print(f"{len(reps)} reports")
        for rep in reps:
            if fetch_report(c, rep):
                print(f"  {rep['ss']} {rep['title'][:80]}")


if __name__ == "__main__":
    main()
