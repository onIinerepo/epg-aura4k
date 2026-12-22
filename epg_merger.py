#!/usr/bin/env python3
"""
EPG Merger - Gabungkan beberapa sumber XMLTV EPG jadi satu fail,
dengan filter channel, support .gz, dan auto-update friendly.

Guna:
    python epg_merger.py                          # merge + whitelist (channels.txt)
    python epg_merger.py --use-blacklist          # guna exclude.txt
    python epg_merger.py --list-channels          # senarai channel ID available
    python epg_merger.py -o /path/epg.xml         # output custom
"""
import argparse
import gzip
import logging
import os
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("epg-merger")

# ========================== KONFIG ==========================
TIMEOUT = 120          # saat (naik sikit untuk sumber besar)
RETRIES = 3            # cubaan fetch
RETRY_DELAY = 5        # saat antara cubaan
# ============================================================


def load_lines(path):
    """Baca fail baris-per-baris, buang komen # dan ruang kosong."""
    if not path or not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return {l.strip() for l in f if l.strip() and not l.strip().startswith("#")}


def fetch_xml(url):
    """Download XML (support .gz auto-detect by magic bytes)."""
    last = None
    for i in range(1, RETRIES + 1):
        try:
            log.info(f"[{i}/{RETRIES}] GET {url}")
            req = Request(url, headers={"User-Agent": "epg-merger/1.0"})
            with urlopen(req, timeout=TIMEOUT) as r:
                data = r.read()
            log.info(f"  -> {len(data):,} bytes (compressed/raw)")

            # Detect gzip by magic bytes (1F 8B) — tak kira extension
            if data[:2] == b'\x1f\x8b':
                log.info("  -> gzip detected, decompressing...")
                data = gzip.decompress(data)
                log.info(f"  -> {len(data):,} bytes selepas decompress")

            return data
        except (URLError, HTTPError, TimeoutError, OSError) as e:
            last = e
            log.warning(f"  gagal: {e}")
            if i < RETRIES:
                time.sleep(RETRY_DELAY)
    raise RuntimeError(f"Fetch gagal {url}: {last}")


def parse_sources(sources):
    """Fetch semua sumber, pulangkan (all_channels dict, all_programmes list)."""
    all_channels = {}   # cid -> Element
    all_programmes = [] # list of Element
    failed = []

    for url in sources:
        try:
            data = fetch_xml(url)
            root = ET.fromstring(data)
        except Exception as e:
            log.error(f"Skip {url}: {e}")
            failed.append((url, str(e)))
            continue

        if root.tag != "tv":
            log.warning(f"Root tak dijangka '{root.tag}' dari {url}")

        src_ch = 0
        for ch in root.findall("channel"):
            cid = ch.get("id")
            if cid and cid not in all_channels:
                all_channels[cid] = ch
                src_ch += 1

        src_pr = 0
        for p in root.findall("programme"):
            all_programmes.append(p)
            src_pr += 1

        log.info(f"  -> {src_ch} channels baru, {src_pr} programmes dari {url}")

    return all_channels, all_programmes, failed


def merge(sources, out_path, keep=None, drop=None):
    """
    merge(sources, out, keep=whitelist_set) atau merge(sources, out, drop=blacklist_set)
    keep: set channel ID yang nak disimpan (whitelist)
    drop: set channel ID yang nak dibuang (blacklist)
    """
    all_channels, all_programmes, failed = parse_sources(sources)

    # ---- Tentukan channel yang nak disimpan ----
    if keep is not None:
        allowed = {cid for cid in all_channels if cid in keep}
        missing = keep - set(all_channels.keys())
        if missing:
            log.warning(f"Channel ID dalam whitelist tapi tak wujud dalam sumber: "
                        f"{sorted(missing)}")
    elif drop is not None:
        allowed = {cid for cid in all_channels if cid not in drop}
    else:
        allowed = set(all_channels.keys())

    skipped_ch = len(all_channels) - len(allowed)

    # ---- Bina merged tree ----
    merged = ET.Element("tv")
    merged.set("generator-info-name", "epg-merger")
    merged.set("date", datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))

    n_ch = 0
    for cid, ch in all_channels.items():
        if cid in allowed:
            merged.append(ch)
            n_ch += 1

    pr_seen = set()
    n_pr = 0
    for p in all_programmes:
        cid = p.get("channel")
        if cid not in allowed:
            continue
        t = p.find("title")
        key = (cid, p.get("start", ""), p.get("stop", ""),
               t.text if (t is not None and t.text) else "")
        if key in pr_seen:
            continue
        pr_seen.add(key)
        merged.append(p)
        n_pr += 1

    # ---- Tulis output (atomic) ----
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=".epg_", suffix=".xml")
    os.close(fd)
    try:
        tree = ET.ElementTree(merged)
        try:
            ET.indent(tree, space="  ")
        except AttributeError:
            pass
        tree.write(tmp, encoding="utf-8", xml_declaration=True)
        shutil.move(tmp, out)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise

    log.info(f"SELESAI: {n_ch} channels disimpan ({skipped_ch} dibuang), "
             f"{n_pr} programmes -> {out} ({out.stat().st_size:,} bytes)")

    if failed:
        log.warning(f"{len(failed)} sumber gagal:")
        for u, e in failed:
            log.warning(f"  - {u}: {e}")


def list_channels(sources):
    """Dump semua channel ID + display-name dari semua sumber."""
    all_channels, _, _ = parse_sources(sources)
    print(f"\n{'ID':<40} {'Display Name'}")
    print("-" * 70)
    for cid, ch in sorted(all_channels.items()):
        names = [d.text for d in ch.findall("display-name") if d.text]
        print(f"{cid:<40} {names[0] if names else ''}")
    print(f"\nTotal: {len(all_channels)} channel")
    return all_channels


def main():
    ap = argparse.ArgumentParser(description="Merge XMLTV EPG sources")
    ap.add_argument("--sources", default="sources.txt",
                    help="Fail senarai URL sumber (default: sources.txt)")
    ap.add_argument("-o", "--output", default="epg.xml",
                    help="Fail output (default: epg.xml)")
    ap.add_argument("--whitelist", default="channels.txt",
                    help="Fail whitelist (default: channels.txt)")
    ap.add_argument("--blacklist", default="exclude.txt",
                    help="Fail blacklist (default: exclude.txt)")
    ap.add_argument("--use-blacklist", action="store_true",
                    help="Guna blacklist instead of whitelist")
    ap.add_argument("--list-channels", action="store_true",
                    help="Senaraikan semua channel ID dan keluar")
    args = ap.parse_args()

    sources = load_lines(args.sources) or []
    if not sources:
        log.error(f"Tiada URL dalam {args.sources}")
        return 1

    if args.list_channels:
        list_channels(sources)
        return 0

    if args.use_blacklist:
        drop = load_lines(args.blacklist)
        if not drop:
            log.error(f"Blacklist fail '{args.blacklist}' tak wujud/kosong")
            return 1
        log.info(f"Blacklist mode: {len(drop)} channel akan dibuang")
        merge(sources, args.output, keep=None, drop=drop)
    else:
        keep = load_lines(args.whitelist)
        if not keep:
            log.error(f"Whitelist fail '{args.whitelist}' tak wujud/kosong. "
                      f"Buat fail ni dulu, atau guna --use-blacklist. "
                      f"Guna --list-channels untuk tengok ID available.")
            return 1
        log.info(f"Whitelist mode: {len(keep)} channel akan disimpan")
        merge(sources, args.output, keep=keep, drop=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
