#!/usr/bin/env python3
# BMC (BioMed Central / Springer Nature, 10.1186/) full-text + SI downloader.
# BMC is OPEN ACCESS, so the PDF endpoint answers plain HTTPS directly --
# NO browser / CDP / login needed. This pure-urllib version is far more
# robust than the Edge-CDP variant (no route hangs, no duplicate-process
# fights, no "just a moment" challenges).
#
#   - main PDF: GET https://link.springer.com/content/pdf/<DOI>.pdf
#   - SI: GET the article HTML, find "supplementary / ESM / additional file"
#     anchors, fetch each SI URL directly (binary), dedupe by content hash,
#     reject JSON/HTML junk, choose extension by content-type + magic bytes.
#   - resume: skips DOIs whose main <doi>.pdf already exists (%PDF- verified).
#   - threaded (small pool) with per-request timeouts so a slow host can't freeze.
#
# CLI:
#   python dl_bmc.py --source <html|txt|json> [--out DIR] [--limit N]
#                          [--interval S] [--no-si] [--dry-run] [--workers N]
#   python dl_bmc.py --dois "10.1186/a 10.1186/b"
# Log: <OUTPUT_DIR>/bmc_http.log (appended each run).
import sys, os, re, time, json, argparse, hashlib, threading, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.stdout.reconfigure(encoding='utf-8', errors='replace')  # detached stdout is GBK; guard

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
SI_KEYWORDS = ['electronic supplementary', 'supplementary material',
               'supplementary information', 'supplementary file', 'additional file',
               'esm', 'supplementary', '/content/esm/', '/supplementary/',
               'supporting information', 'supplement', 'additional file']

OUTPUT_DIR = os.environ.get('BMC_OUT', r'D:\BaiduNetdiskDownload\B7H3')
INTERVAL   = int(os.environ.get('BMC_INTERVAL', '3'))
WORKERS   = int(os.environ.get('BMC_WORKERS', '4'))
DOI_RE = re.compile(r'10\.\d{4,9}/[^\s"<>\]]+', re.I)
_log_lock = threading.Lock()

def log(msg):
    t = time.strftime('%H:%M:%S')
    line = f'{t} {msg}'
    with _log_lock:
        try:
            with open(os.path.join(OUTPUT_DIR, 'bmc_http.log'), 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except Exception:
            pass
        print(line, flush=True)

# --------------------------- extraction -----------------------------------------
def extract_dois_from_html(path):
    html = open(path, encoding='utf-8', errors='replace').read()
    parts = html.split('<table')
    target = None
    for i, body in enumerate(parts[1:], 1):
        heading = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', parts[i-1])).strip()
        if 'biomed central' in heading.lower() or ' bmc' in (' ' + heading.lower()):
            target = '<table' + body
            break
    pool = target if target else html
    dois, seen = [], set()
    for r_ in re.findall(r'<tr\b[^>]*>.*?</tr\s*>', pool, re.DOTALL | re.I):
        ds = DOI_RE.findall(r_)
        if ds and ds[0].lower() not in seen:
            seen.add(ds[0].lower()); dois.append(ds[0])
    if not target and not dois:
        for d in DOI_RE.findall(html):
            if d.lower().startswith('10.1186/') and d.lower() not in seen:
                seen.add(d.lower()); dois.append(d)
    return dois

def extract_dois_from_list(path):
    if path.lower().endswith('.json'):
        data = json.load(open(path, encoding='utf-8'))
        out = []
        for x in data:
            out.append(x if isinstance(x, str) else x.get('doi'))
        return [d for d in out if d]
    out, seen = [], set()
    for line in open(path, encoding='utf-8', errors='replace'):
        for d in DOI_RE.findall(line):
            if d.lower() not in seen:
                seen.add(d.lower()); out.append(d)
    return out

def already_downloaded(out_dir):
    done = set()
    for f in os.listdir(out_dir):
        if f.lower().endswith('.pdf') and '_SI_' not in f:
            fp = os.path.join(out_dir, f)
            try:
                if open(fp, 'rb').read(5) == b'%PDF-':
                    done.add(f[:-4].replace('_', '/'))
            except Exception:
                pass
    return done

# --------------------------- HTTP core ------------------------------------------
def http_get(url, timeout=60, binary=True, max_bytes=None):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if binary:
            if max_bytes:
                return r.read(max_bytes), r.headers.get('Content-Type', '')
            return r.read(), r.headers.get('Content-Type', '')
        return r.read().decode('utf-8', 'replace'), r.headers.get('Content-Type', '')

def ext_from_magic(data, ctype):
    if data[:5] == b'%PDF-': return '.pdf'
    if data[:4] in (b'PK\x03\x04', b'PK\x05\x06'): return '.zip'
    if data[:8] == b'\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1': return '.doc'
    ct = (ctype or '').lower()
    if 'pdf' in ct: return '.pdf'
    if 'zip' in ct: return '.zip'
    if 'word' in ct: return '.docx'
    if 'excel' in ct or 'sheet' in ct: return '.xlsx'
    if 'powerpoint' in ct or 'presentation' in ct: return '.pptx'
    if 'xml' in ct: return '.xml'
    if 'json' in ct: return '.json'
    if 'csv' in ct: return '.csv'
    if 'text' in ct or 'html' in ct: return '.txt'
    return '.pdf'

def download_pdf(doi, out_dir):
    safe = doi.replace('/', '_')
    fp = os.path.join(out_dir, safe + '.pdf')
    if os.path.exists(fp) and open(fp, 'rb').read(5) == b'%PDF-':
        return 'skip'
    for base in ('https://link.springer.com/content/pdf/%s.pdf' % doi,
                 'https://biomedcentral.com/content/pdf/%s.pdf' % doi):
        try:
            data, ct = http_get(base, timeout=90)
        except Exception:
            continue
        if data[:5] == b'%PDF-' and len(data) > 10000:
            with open(fp, 'wb') as f:
                f.write(data)
            return 'ok:%d' % (len(data) // 1024)
    return 'fail'

def find_si_links(doi):
    url = 'https://link.springer.com/article/%s' % doi
    try:
        html, _ = http_get(url, timeout=30, binary=False)
    except Exception:
        return []
    anchors = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.I | re.S)
    out = []
    for href, txt in anchors:
        h, t = href.lower(), txt.lower()
        if any(k in t or k in h for k in SI_KEYWORDS):
            if href.startswith('//'):
                href = 'https:' + href
            elif href.startswith('/'):
                href = 'https://link.springer.com' + href
            if href.startswith('http'):
                out.append(href)
    return out[:6]

def download_one(doi, out_dir, want_si):
    safe = doi.replace('/', '_')
    res = download_pdf(doi, out_dir)
    if not res.startswith('ok') and res != 'skip':
        log(f'  FAIL PDF {doi[:45]} ({res})')
        return False
    if res == 'skip':
        pdf_ok = True
    else:
        pdf_ok = True
        log(f'  OK PDF {doi[:45]} ({res})')
    if pdf_ok and want_si:
        sis = find_si_links(doi)
        seen_h, n = set(), 0
        for si in sis:
            try:
                data, ct = http_get(si, timeout=45)
            except Exception:
                continue
            if not data or len(data) < 1000:
                continue
            if data[:1] in (b'{', b'[', b'<'):   # reject JSON/HTML junk
                continue
            h = hashlib.sha256(data).hexdigest()
            if h in seen_h:
                continue
            seen_h.add(h)
            ext = ext_from_magic(data, ct)
            n += 1
            with open(os.path.join(out_dir, f'{safe}_SI_{n:04d}{ext}'), 'wb') as f:
                f.write(data)
        if n:
            log(f'     + SI x{n} for {doi[:40]}')
    return True

# --------------------------- main ---------------------------------------------
def main():
    global OUTPUT_DIR, INTERVAL, WORKERS
    ap = argparse.ArgumentParser(description='BMC (BioMed Central) PDF + SI downloader via direct HTTPS (OA, no browser)')
    src = ap.add_mutually_exclusive_group()
    src.add_argument('--source', help='summary HTML, or plain DOI list (.txt/.json)')
    src.add_argument('--dois', help='inline DOIs, space-separated')
    ap.add_argument('--out', default=OUTPUT_DIR)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--interval', type=int, default=INTERVAL)
    ap.add_argument('--workers', type=int, default=WORKERS)
    ap.add_argument('--no-si', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    OUTPUT_DIR = args.out
    INTERVAL = args.interval
    WORKERS = args.workers
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    if args.dois:
        all_dois = list(dict.fromkeys(d.strip() for d in DOI_RE.findall(' '.join(args.dois.split()))))
    elif args.source:
        all_dois = (extract_dois_from_html(args.source) if args.source.lower().endswith(('.html', '.htm'))
                    else extract_dois_from_list(args.source))
    else:
        raise SystemExit('Provide --source <html|txt|json> or --dois "10.1186/... ..."')

    done = already_downloaded(OUTPUT_DIR)
    pending = [d for d in all_dois if d not in done]
    log(f'BMC total={len(all_dois)} already={len(done)} pending={len(pending)}')
    if args.limit:
        pending = pending[:args.limit]
        log(f'--limit {args.limit}: probing {len(pending)}')
    if args.dry_run:
        for d in pending:
            log('   ' + d)
        log(f'--dry-run done ({len(pending)} pending). No files written.')
        return
    if not pending:
        log('Nothing to do.'); return

    ok = 0
    with ThreadPoolExecutor(max_workers=max(WORKERS, 1)) as ex:
        futs = {ex.submit(download_one, d, OUTPUT_DIR, not args.no_si): d for d in pending}
        done_n = 0
        for fut in as_completed(futs):
            done_n += 1
            if fut.result():
                ok += 1
            if done_n % 10 == 0:
                log(f'  [{done_n}/{len(pending)} OK:{ok}]')
            time.sleep(INTERVAL)
    log(f'=== Done: {ok}/{len(pending)} main PDFs ===')

if __name__ == '__main__':
    main()
