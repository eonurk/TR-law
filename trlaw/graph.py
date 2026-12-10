"""The whole corpus as one graph: every act a node, every act-to-act citation an
edge, the findings (broken references) marked on the edges and nodes.

Writes out/graph/graph.json (data) and out/graph/index.html (the page, copied
from trlaw/graph_page.html). Node positions are laid out here with igraph so the
page opens on a finished picture.

    python -m trlaw.graph
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from .parse import code_label

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "graph"
TYPES = ["K", "KHK", "CBK", "T", "CBY", "KY", "X"]  # X: a repealed law cited, not in the corpus
KINDS = ["ref_to_repealed", "ref_to_repealed_fikra", "annulled", "ref_to_repealed_act", "dangling_ref",
         "missing_fikra", "missing_bent", "ambiguous_same", "old_act_name", "name_number_conflict"]
EVIDENCE_FIELDS = ("in_dayanak", "fikra_max", "bents_present", "likely_meant",
                   "likely_meant_title", "cited_name", "rename_note")


def annulled(f: dict) -> bool:
    if f["kind"] == "ref_to_annulled":
        return True
    return f["kind"] == "ref_to_repealed_fikra" and ((f.get("removal") or {}).get("how") or "").startswith("İptal")


def kind_of(f: dict) -> str:
    return "annulled" if annulled(f) else f["kind"]


def place(article: str | None, fikra: int | str | None, bent: str | None) -> str:
    return "/".join(str(part) for part in (article, fikra, bent) if part not in (None, "None", ""))


def layout(ids: list[str], edges: list, pair: Counter, broken: Counter, typ: dict) -> tuple[dict, dict]:
    """ForceAtlas2 for the largest connected part (cached in out/graph/layout.json,
    about two minutes to recompute), small parts in a row under it, acts with no
    link to any other act in a sunflower disc beside it."""
    import networkx as nx

    G = nx.Graph()
    G.add_nodes_from(ids)
    for e in edges:
        w = 1 + math.log1p(pair[e] + broken[e])
        s, t = e
        G.add_edge(s, t, weight=G[s][t]["weight"] + w if G.has_edge(s, t) else w)
    comps = sorted((c for c in nx.connected_components(G) if len(c) > 1), key=len, reverse=True)
    giant = comps[0]
    cache = OUT / "layout.json"
    old = json.loads(cache.read_text()) if cache.exists() else {}
    if not giant <= old.keys():
        init = {a: old[a] for a in giant if a in old} or None
        if init and len(init) < len(giant):
            init = None
        raw = nx.forceatlas2_layout(G.subgraph(giant), pos=init, max_iter=400, scaling_ratio=2.0, gravity=1.0,
                                    distributed_action=True, weight="weight", seed=7)
        old = {a: [float(v[0]), float(v[1])] for a, v in raw.items()}
        cache.write_text(json.dumps(old))
    xs = sorted(old[a][0] for a in giant)
    ys = sorted(old[a][1] for a in giant)
    cx, cy = xs[len(xs) // 2], ys[len(ys) // 2]
    rads = sorted(math.hypot(old[a][0] - cx, old[a][1] - cy) for a in giant)
    k = 1000 / (rads[int(len(rads) * 0.98)] or 1)
    pos = {a: ((old[a][0] - cx) * k, (old[a][1] - cy) * k) for a in giant}
    gx = [p[0] for p in pos.values()]
    gy = [p[1] for p in pos.values()]
    x0, x1, y0 = min(gx), max(gx), min(gy)
    # small parts: a row under the giant
    x = x0
    row_y = y0 - 220
    for c in comps[1:]:
        sp = nx.spring_layout(G.subgraph(c), seed=7, scale=25 + 12 * math.sqrt(len(c)))
        w = 2 * (25 + 12 * math.sqrt(len(c)))
        for a, v in sp.items():
            pos[a] = (x + w / 2 + v[0], row_y + v[1])
        x += w + 40
    small = {"x0": x0, "x1": x, "y": row_y, "n": sum(len(c) for c in comps[1:])}
    # isolated acts: a sunflower disc to the right, grouped by type
    alone = sorted((a for a in ids if G.degree(a) == 0), key=lambda a: (TYPES.index(typ[a]), a))
    step = 15.0
    r = step * math.sqrt(len(alone))
    dx, dy = x1 + 220 + r, (min(gy) + max(gy)) / 2
    golden = math.pi * (3 - math.sqrt(5))
    for i, a in enumerate(alone):
        rr = step * math.sqrt(i + 0.5)
        pos[a] = (dx + rr * math.cos(i * golden), dy + rr * math.sin(i * golden))
    disc = {"x": dx, "y": dy, "r": r, "n": len(alone)}
    return pos, {"small": small, "disc": disc}


# Topic names for citation communities, keyed by the act that anchors them. A community
# takes the name of the first anchor it contains; one without an anchor is named after its
# most-cited act. Communities come from Louvain on the undirected citation graph.
TOPIC_ANCHORS = [
    ("K-5237-5", "Ceza ve ceza muhakemesi"), ("K-5271-5", "Ceza ve ceza muhakemesi"),
    ("K-213-4", "Vergi"), ("K-193-4", "Vergi"),
    ("K-5510-5", "Sosyal güvenlik ve iş"), ("K-4857-5", "Sosyal güvenlik ve iş"),
    ("K-4734-5", "Kamu ihale"), ("K-3194-5", "İmar, kamulaştırma ve enerji"),
    ("K-6831-3", "Orman, kadastro ve turizm"), ("K-6102-5", "Ticaret ve borçlar"),
    ("K-2918-5", "Trafik ve ürün güvenliği"), ("K-2709-5", "Anayasa ve anayasal kurumlar"),
    ("K-6235-3", "Meslek odaları ve kat mülkiyeti"), ("K-2872-5", "Çevre ve halk sağlığı"),
    ("K-5684-5", "Sigortacılık, odalar ve borsalar"), ("K-2802-5", "Yargı mensupları ve avukatlık"),
    ("K-5362-5", "Esnaf ve meslek kuruluşları"), ("K-5809-5", "Elektronik haberleşme ve internet"),
    ("K-4458-5", "Gümrük ve kaçakçılık"), ("K-6331-5", "İş sağlığı ve güvenliği"),
    ("K-2886-5", "Devlet ihale, rekabet ve vakıflar"), ("K-5901-5", "Vatandaşlık, yabancılar ve nüfus"),
    ("K-5996-5", "Tarım, veteriner ve gıda"), ("K-5018-5", "Kamu maliyesi ve yerel yönetimler"),
    ("K-5411-5", "Bankacılık, icra-iflas ve sermaye piyasası"), ("K-2547-5", "Yükseköğretim ve askeri personel"),
    ("K-657-5", "Devlet memurları"), ("CBK-1-5", "Cumhurbaşkanlığı teşkilatı"),
    ("CBK-4-5", "Bakanlıklara bağlı kurumlar"), ("K-3359-5", "Sağlık hizmetleri"),
    ("K-3628-5", "Kamu yöneticileri ve mal bildirimi"), ("K-4046-5", "Özelleştirme ve kamu iktisadi teşebbüsleri"),
    ("K-2920-5", "Sivil havacılık"), ("KHK-655-5", "Ulaştırma ve altyapı"),
    ("K-6245-3", "Harcırah ve kamu kurumları"), ("K-6284-5", "Aileyi koruma"),
    ("K-6698-5", "Kişisel veriler ve dilekçe hakkı"), ("K-7381-5", "Nükleer düzenleme"),
    ("K-6112-5", "Radyo ve televizyon"), ("K-1163-5", "Kooperatifler"),
    ("K-3568-5", "Mali müşavirlik"), ("K-6643-3", "Eczacılık ve optisyenlik"), ("K-195-4", "Resmî ilanlar"),
    ("KHK-399-5", "Kamu iktisadi teşebbüsleri personeli"), ("K-1262-3", "İlaç ve kan ürünleri"),
    ("K-2690-5", "Enerji ve nükleer araştırma"), ("KHK-652-5", "Eğitim kurumları, yurtlar ve sınavlar"),
    ("K-6253-5", "TBMM idari teşkilatı"),
]
MIN_TOPIC = 8


def topics(ids: list[str], pair: Counter, in_acts: Counter) -> tuple[dict[str, int], list]:
    """Group acts into citation communities; split any giant one again at a finer resolution."""
    import networkx as nx

    # Integer labels: string hashes change per process and would reorder Louvain's sets.
    num = {a: i for i, a in enumerate(ids)}
    g = nx.Graph()
    g.add_nodes_from(range(len(ids)))
    for (s, t), n in sorted(pair.items()):
        if s != t and n:
            u, v = num[s], num[t]
            g.add_edge(u, v, weight=g[u][v]["weight"] + n if g.has_edge(u, v) else n)
    groups = []
    for c in nx.community.louvain_communities(g, weight="weight", seed=7):
        if len(c) > 400:
            groups += nx.community.louvain_communities(g.subgraph(sorted(c)).copy(), weight="weight", resolution=1.5, seed=7)
        else:
            groups.append(c)
    groups = [{ids[i] for i in c} for c in groups]
    groups = sorted((c for c in groups if len(c) >= MIN_TOPIC), key=lambda c: (-len(c), min(c)))
    of, out, used = {}, [], set()
    for k, c in enumerate(groups):
        top = sorted(c, key=lambda a: (-in_acts[a], a))
        name = next((n for a, n in TOPIC_ANCHORS if a in c and n not in used), None)
        if name:
            used.add(name)
        for a in c:
            of[a] = k
        out.append({"name": name, "size": len(c), "top": top[:8]})
    return of, out


def fetched_on() -> str:
    """The day the texts were downloaded: the newest file in data/raw (the build day if absent)."""
    import datetime
    import os
    raw = ROOT / "data" / "raw"
    stamps = [e.stat().st_mtime for d in os.scandir(raw) if d.is_dir() for e in os.scandir(d) if e.is_file()] if raw.is_dir() else []
    return datetime.date.fromtimestamp(max(stamps)).isoformat() if stamps else datetime.date.today().isoformat()


def build() -> dict:
    acts: dict[str, dict] = {}
    for t in TYPES[:-1]:
        p = ROOT / "data" / "index" / f"{t}.json"
        for a in json.loads(p.read_text(encoding="utf-8")):
            if (ROOT / "data" / "parsed" / f"{a['id']}.json").exists():
                acts[a["id"]] = a
    ids = sorted(acts, key=lambda i: (TYPES.index(acts[i]["type"]), i))

    refs = json.loads((ROOT / "data" / "resolved_refs.json").read_text())
    pair = Counter()
    citations = defaultdict(list)
    intra = 0
    for r in refs:
        if r["src"] not in acts or r["tgt"] not in acts:
            continue
        if r["src"] == r["tgt"]:
            intra += 1
            continue
        edge = (r["src"], r["tgt"])
        pair[edge] += 1
        citations[edge].append([
            place(code_label(r["src_art"]), r.get("src_fikra"), None),
            place(code_label(r["code"]), r.get("fikra"), r.get("bent")),
        ])

    findings = [json.loads(l) for l in (ROOT / "out" / "findings.jsonl").open(encoding="utf-8")]
    ghosts: dict[str, str] = {}
    broken = Counter()
    by_act: dict[str, list] = defaultdict(list)
    outdated: dict[str, Counter] = defaultdict(Counter)
    kinds = Counter()
    for f in findings:
        if f["act"] not in acts:
            continue
        if f["kind"] == "outdated_term":
            outdated[f["act"]][(f["term"], f.get("replacement") or "")] += 1
            continue
        k = kind_of(f)
        kinds[k] += 1
        tgt = f.get("target_act") or ""
        if tgt and tgt not in acts:
            ghosts.setdefault(tgt, f.get("target_title") or "")
        if tgt and tgt != f["act"]:
            broken[(f["act"], tgt)] += 1
            pair.setdefault((f["act"], tgt), 0)
        by_act[f["act"]].append((k, f, tgt))

    ids += sorted(ghosts)
    ix = {a: i for i, a in enumerate(ids)}

    edges = sorted(pair)
    pos, regions = layout(ids, edges, pair, broken, {a: acts[a]["type"] if a in acts else "X" for a in ids})

    in_refs, out_refs, in_acts, out_acts = Counter(), Counter(), Counter(), Counter()
    for (s, t), n in pair.items():
        out_refs[s] += n
        in_refs[t] += n
        in_acts[t] += 1
        out_acts[s] += 1
    brk_in, brk_out = Counter(), Counter()
    for (s, t), n in broken.items():
        brk_out[s] += n
        brk_in[t] += n

    topic_of, topic_list = topics(ids, pair, in_acts)
    nodes = []
    for a in ids:
        m = acts.get(a)
        typ = m["type"] if m else "X"
        no = m["no"] if m else a.split()[-1]
        title = (m["title"] if m else ghosts[a]).strip()
        nodes.append([a, TYPES.index(typ), no, title, round(pos[a][0], 1), round(pos[a][1], 1),
                      in_refs[a], out_refs[a], in_acts[a], out_acts[a],
                      len(by_act.get(a, [])), sum(outdated[a].values()), brk_in[a],
                      m["tur"] if m else 0, m["tertip"] if m else "", topic_of.get(a, -1)])
    out_edges = [[ix[s], ix[t], pair[(s, t)], broken[(s, t)], citations[(s, t)]] for s, t in edges]
    fnd = {}
    for a, rows in by_act.items():
        fnd[ix[a]] = [[KINDS.index(k), place(f.get("article"), f.get("fikra"), f.get("bent")),
                       (f.get("cited") or f.get("cited_name") or "")[:140],
                       ix.get(t, -1), place(f.get("target"), f.get("fikra_cited"), f.get("bent_cited")),
                       (f.get("provenance") or {}).get("introduced_by") or "", (f.get("provenance") or {}).get("date") or "",
                       ((f.get("removal") or {}).get("removed_by") or ""), ((f.get("removal") or {}).get("date") or ""),
                       f.get("timeline") or "", (f.get("context") or "").strip(),
                       {key: f[key] for key in EVIDENCE_FIELDS if f.get(key)}]
                      for k, f, t in rows]
    old = {ix[a]: [[t, r, n] for (t, r), n in c.most_common()] for a, c in outdated.items()}
    meta = {"acts": len(acts), "ghosts": len(ghosts), "links": len(edges),
            "cross_refs": sum(pair.values()), "intra_refs": intra,
            "broken": sum(kinds.values()), "broken_links": sum(1 for e in edges if broken[e]),
            "acts_with_findings": sum(1 for a in by_act if a in acts),
            "outdated": sum(sum(c.values()) for c in outdated.values()),
            "kinds": {k: kinds[k] for k in KINDS},
            "by_type": dict(Counter(TYPES[n[1]] for n in nodes)), "regions": regions,
            "topics": [{"name": t["name"], "size": t["size"], "top": [ix[a] for a in t["top"]]} for t in topic_list],
            "as_of": fetched_on()}
    return {"meta": meta, "types": TYPES, "kinds": KINDS, "nodes": nodes, "edges": out_edges,
            "findings": fnd, "outdated": old}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = build()
    from . import export
    data["meta"]["ai"] = export.mark_ai(data)
    (OUT / "graph.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    from . import export
    data["meta"]["downloads"] = export.main(data)
    (OUT / "graph.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    template = (ROOT / "trlaw" / "graph_page.html").read_text(encoding="utf-8")
    # Local files cannot fetch adjacent JSON in most browsers.
    payload = (OUT / "graph.json").read_text(encoding="utf-8").replace("<", "\\u003c")
    page = template.replace('id="graph-data"></script>', f'id="graph-data">{payload}</script>', 1)
    (OUT / "index.html").write_text(page, encoding="utf-8")
    print(json.dumps(data["meta"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
