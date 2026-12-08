"""Download the in-force Turkish legislation corpus from mevzuat.gov.tr.

mevzuat.gov.tr (run by the Presidency's General Directorate of Law and
Legislation) has no bulk export. The site's own search page posts a
DataTables request to /Anasayfa/MevzuatDatatable; we use the same call to
list every act of a type, then fetch each act's consolidated text from the
iframe endpoint the site itself renders.

Everything is cached under data/: re-running only fetches what is missing.
Requests are spaced (default 1 s) to stay a polite single client.

Re-use of legislation text is free under FSEK (Law 5846) Art. 31.

    python -m trlaw.fetch list                 # refresh data/index/*.json
    python -m trlaw.fetch texts [--types ...]  # download missing texts
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

BASE = "https://www.mevzuat.gov.tr"
ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "data" / "index"
RAW = ROOT / "data" / "raw"
UA = "Mozilla/5.0 (compatible; TR-law reference checker; research)"

# Search-form value -> (short code used in our ids, numeric MevzuatTur)
TYPES = {
    "Kanun": ("K", 1),  # laws in force (incl. the Constitution, 2709)
    "MulgaKanun": ("MK", 5),  # repealed laws (partial list kept by the site)
    "KHK": ("KHK", 4),  # decree-laws (pre-2018 and emergency-rule)
    "CumhurbaskaniKararnameleri": ("CBK", 19),  # Presidential decrees (2018+)
    "Tuzuk": ("T", 2),  # bylaws (category abolished 2017, old ones remain)
    "CumhurbaskanligiVeBakanlarKuruluYonetmelik": ("CBY", 21),  # Presidential / Council of Ministers regulations
    "KurumVeKurulusYonetmeligi": ("KY", 7),  # agency & university regulations
}
DEFAULT_TEXT_TYPES = ["Kanun", "KHK", "CumhurbaskaniKararnameleri", "Tuzuk", "CumhurbaskanligiVeBakanlarKuruluYonetmelik"]


class Client:
    def __init__(self, delay: float = 1.0):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.delay = delay
        self._last = 0.0
        self._token: str | None = None

    def _wait(self):
        dt = time.monotonic() - self._last
        if dt < self.delay:
            time.sleep(self.delay - dt)
        self._last = time.monotonic()

    def _get(self, url: str, **kw) -> requests.Response:
        for attempt in range(5):
            self._wait()
            try:
                r = self.s.get(url, timeout=90, **kw)
                if r.status_code < 500:
                    return r
            except requests.RequestException as e:  # network blip
                print(f"  retry {attempt + 1}: {e}", file=sys.stderr)
            time.sleep(2 ** attempt)
        raise RuntimeError(f"GET failed: {url}")

    def token(self) -> str:
        if not self._token:
            h = self._get(BASE + "/").text
            m = re.search(r'name="antiforgerytoken"[^>]*value="([^"]+)"', h)
            if not m:
                raise RuntimeError("antiforgery token not found on home page")
            self._token = m.group(1)
        return self._token

    def list_page(self, form_type: str, start: int, length: int) -> dict:
        body = {
            "draw": 1, "columns": [], "order": [], "start": start, "length": length,
            "search": {"value": "", "regex": False},
            "parameters": {
                "MevzuatTur": form_type, "YonetmelikMevzuatTur": "OsmanliKanunu",
                "AranacakIfade": "", "TamCumle": "false", "AranacakYer": "2",
                "MevzuatNo": "", "BaslangicTarihi": "", "BitisTarihi": "",
                "antiforgerytoken": self.token(),
            },
        }
        for attempt in range(5):
            self._wait()
            try:
                r = self.s.post(
                    BASE + "/Anasayfa/MevzuatDatatable", data=json.dumps(body), timeout=120,
                    headers={"Content-Type": "application/json; charset=utf-8",
                             "X-Requested-With": "XMLHttpRequest"},
                )
                if r.status_code == 200:
                    return r.json()
            except (requests.RequestException, ValueError) as e:
                print(f"  retry {attempt + 1}: {e}", file=sys.stderr)
            time.sleep(2 ** attempt)
        raise RuntimeError(f"list failed: {form_type} @ {start}")

    def text_html(self, tur: int, no: str, tertip: str) -> bytes:
        url = f"{BASE}/anasayfa/MevzuatFihristDetayIframe?MevzuatTur={tur}&MevzuatNo={no}&MevzuatTertip={tertip}"
        return self._get(url).content


def act_id(code: str, no: str, tertip: str) -> str:
    """Stable id: K-5237-5 = Kanun no 5237, Düstur tertip 5."""
    return f"{code}-{no}-{tertip}"


def cmd_list(c: Client, types: list[str]):
    INDEX.mkdir(parents=True, exist_ok=True)
    for ft in types:
        code, tur = TYPES[ft]
        rows, start, page = [], 0, 100
        total = None
        while True:
            try:
                j = c.list_page(ft, start, page)
            except RuntimeError:
                # one page sometimes fails server-side: fetch it in small pieces
                data, j = [], {"recordsTotal": total or 0, "data": []}
                for sub in range(start, start + page, 10):
                    try:
                        jj = c.list_page(ft, sub, 10)
                        data.extend(jj.get("data") or [])
                    except RuntimeError:
                        print(f"  skipped rows {sub}-{sub + 9}", file=sys.stderr)
                j["data"] = data
            data = j.get("data") or []
            total = j.get("recordsTotal") or total
            rows.extend(data)
            start += page
            print(f"{ft}: {len(rows)}/{total}", file=sys.stderr)
            if start >= (total or 0):
                break
        out = []
        for d in rows:
            no, tertip = str(d["mevzuatNo"]).strip(), str(d.get("mevzuatTertip") or "5").strip()
            out.append({
                "id": act_id(code, no, tertip),
                "type": code,
                "tur": d.get("mevzuatTur", tur),
                "no": no,
                "tertip": tertip,
                "title": " ".join((d.get("mevAdi") or "").split()),
                "kabul": d.get("kabulTarih"),
                "rg_tarih": d.get("resmiGazeteTarihi"),
                "rg_sayi": d.get("resmiGazeteSayisi"),
                "mukerrer": d.get("mukerrer"),
            })
        # de-duplicate (the listing occasionally repeats a row across pages)
        seen, uniq = set(), []
        for r in out:
            if r["id"] not in seen:
                seen.add(r["id"])
                uniq.append(r)
        (INDEX / f"{code}.json").write_text(json.dumps(uniq, ensure_ascii=False, indent=1))
        print(f"wrote {code}.json ({len(uniq)})", file=sys.stderr)


def cmd_texts(c: Client, types: list[str], limit: int | None):
    n = 0
    for ft in types:
        code, tur = TYPES[ft]
        idx = INDEX / f"{code}.json"
        if not idx.exists():
            print(f"no index for {ft}; run `list` first", file=sys.stderr)
            continue
        rows = json.loads(idx.read_text())
        d = RAW / code
        d.mkdir(parents=True, exist_ok=True)
        for i, r in enumerate(rows):
            p = d / f"{r['id']}.html"
            if p.exists() and p.stat().st_size > 0:
                continue
            body = c.text_html(r["tur"], r["no"], r["tertip"])
            p.write_bytes(body)
            n += 1
            print(f"[{ft} {i + 1}/{len(rows)}] {r['id']} {len(body) // 1024} KB  {r['title'][:60]}", file=sys.stderr)
            if limit and n >= limit:
                return


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "texts"])
    ap.add_argument("--types", nargs="*", help="search-form type names (see TYPES)")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args(argv)
    c = Client(a.delay)
    if a.cmd == "list":
        cmd_list(c, a.types or list(TYPES))
    else:
        cmd_texts(c, a.types or DEFAULT_TEXT_TYPES, a.limit)


if __name__ == "__main__":
    main()
