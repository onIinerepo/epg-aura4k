# epg_merger.py (versi GitHub Actions)
import argparse, logging, os, shutil, tempfile, time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("epg-merger")

TIMEOUT = 60
RETRIES = 3
RETRY_DELAY = 5

def load_sources(path):
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]

def fetch_xml(url):
    last = None
    for i in range(1, RETRIES + 1):
        try:
            log.info(f"[{i}/{RETRIES}] GET {url}")
            req = Request(url, headers={"User-Agent": "epg-merger/1.0"})
            with urlopen(req, timeout=TIMEOUT) as r:
                return r.read()
        except (URLError, HTTPError, TimeoutError, OSError) as e:
            last = e; log.warning(f"  gagal: {e}")
            if i < RETRIES: time.sleep(RETRY_DELAY)
    raise RuntimeError(f"Fetch gagal {url}: {last}")

def merge(sources, out_path):
    merged = ET.Element("tv")
    merged.set("generator-info-name", "epg-merger")
    merged.set("date", datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    ch_seen, pr_seen = set(), set()
    n_ch = n_pr = 0
    for url in sources:
        try:
            root = ET.fromstring(fetch_xml(url))
        except Exception as e:
            log.error(f"Skip {url}: {e}"); continue
        if root.tag != "tv":
            log.warning(f"Root tak dijangka '{root.tag}' dari {url}")
        for ch in root.findall("channel"):
            cid = ch.get("id")
            if cid and cid not in ch_seen:
                ch_seen.add(cid); merged.append(ch); n_ch += 1
        for p in root.findall("programme"):
            t = p.find("title")
            key = (p.get("channel"), p.get("start",""), p.get("stop",""),
                   t.text if (t is not None and t.text) else "")
            if key not in pr_seen:
                pr_seen.add(key); merged.append(p); n_pr += 1
    out = Path(out_path); out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=".epg_", suffix=".xml")
    os.close(fd)
    tree = ET.ElementTree(merged)
    try: ET.indent(tree, space="  ")
    except AttributeError: pass
    tree.write(tmp, encoding="utf-8", xml_declaration=True)
    shutil.move(tmp, out)
    log.info(f"SELESAI: {n_ch} channels, {n_pr} programmes → {out} ({out.stat().st_size:,} bytes)")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="sources.txt")
    ap.add_argument("-o", "--output", default="epg.xml")
    args = ap.parse_args()
    merge(load_sources(args.sources), args.output)

if __name__ == "__main__":
    main()