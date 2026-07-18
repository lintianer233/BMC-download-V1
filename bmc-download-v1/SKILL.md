---
name: bmc-download-v1
description: "Download BMC (BioMed Central / Springer Nature, DOIs 10.1186/...) journal papers and their supplementary materials (SI) directly over HTTPS. BMC is Open Access, so the PDF/SI endpoints answer plain requests with NO browser, NO login, and NO bot-challenge — far more reliable than a CDP/Edge path. Use when a user asks to download a BMC / BioMed Central paper or its SI (from a summary HTML list, a DOI list, or inline DOIs). Handles multiple SI files of ANY format (PDF, Word, Excel, PowerPoint, CSV, XML, ZIP) with correct extensions, content-hash dedupe, and JSON/HTML junk rejection. Skips already-downloaded DOIs (resume). Threaded with per-request timeouts so a slow host can never freeze the run. Pairs with wiley-download-v1 / springer-download-v1 for non-OA platforms."
agent_created: true
---

# BMC Download V1

## Overview

Download BMC (BioMed Central) journal papers + SI **directly over HTTPS**.
BMC is **Open Access** — `https://link.springer.com/content/pdf/<DOI>.pdf`
returns the PDF bytes with no auth, no challenge, no browser. The bundled
`scripts/dl_bmc.py` is a pure-`urllib` (threaded) downloader: fast, deterministic,
and immune to the Edge/CDP hangs / duplicate-process fights that a browser path suffers.

This replaced an earlier CDP/Playwright variant that kept stalling at
`connect_over_cdp` and deadlocking when the launcher spawned two copies. **Prefer this
HTTP version for BMC.** (A CDP path is only needed for non-OA Springer content the
user must log in for — out of scope here.)

## When To Use

- User asks to download a **BMC / BioMed Central** paper or its SI.
- DOI starts with `10.1186/` (BMC). Source can be: a summary HTML (e.g. a
  "论文与专利汇总" page with a *BioMed Central* table), a plain DOI list
  (`.txt`/`.json`), or DOIs given inline.
- Do NOT use for Wiley (`*.wiley.com`) → use `wiley-download-v1`. For other
  non-OA Springer content, consider `springer-download-v1`.

## Usage

Run `scripts/dl_bmc.py` with the venv python. **Always `--dry-run` first** to
confirm the pending-DOI extraction before spending any download time.

```bash
PY="C:/Users/linti/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 1) Dry run — list what WOULD download, writes nothing
$PY dl_bmc.py --source "D:/BaiduNetdiskDownload/B7H3_论文与专利汇总.html" --dry-run

# 2) Real run from a summary HTML (extracts the BioMed Central table)
$PY dl_bmc.py --source "D:/BaiduNetdiskDownload/B7H3_论文与专利汇总.html" \
              --out "D:/BaiduNetdiskDownload/B7H3"

# 3) Probe 2 DOIs first (verify PDF+SI land correctly)
$PY dl_bmc.py --source bmc_dois.txt --limit 2

# 4) Plain DOI list / inline DOIs
$PY dl_bmc.py --source bmc_dois.json
$PY dl_bmc.py --dois "10.1186/s12885-022-09983-6 10.1186/s12951-026-04640-7"

# 5) Main PDF only (skip SI), tune workers / interval
$PY dl_bmc.py --dois 10.1186/s40478-026-02360-5 --no-si --workers 6
BMC_OUT="D:/out" BMC_WORKERS=4 $PY dl_bmc.py --source list.txt
```

**No Edge / no debug port needed.** Defaults (override via env or args):
`BMC_OUT=D:\BaiduNetdiskDownload\B7H3`, `BMC_INTERVAL=3`, `BMC_WORKERS=4`.

## How it works (why it's robust)

- **Main PDF**: `GET https://link.springer.com/content/pdf/<DOI>.pdf`
  (fallback `biomedcentral.com/content/pdf/<DOI>.pdf`). Verified: returns
  `application/pdf` with `%PDF-` magic. Saved only if body starts with `%PDF-` and >10 KB.
- **SI**: `GET` the article HTML (`/article/<DOI>`), regex-match `<a>` anchors
  whose text/href contains a supplementary keyword (esm / additional file / …),
  fetch each SI URL directly, save with extension chosen by **content-type + magic
  bytes**. Deduplicated by **sha256 content hash** (BMC often links one ESM
  twice). Rejects JSON/HTML junk (`{`/`[`/`<` first byte).
- **Resume**: a DOI is "done" if `<normalized_doi>.pdf` exists with `%PDF-` magic.
  Re-running skips all good PDFs automatically. To force a retry of one DOI,
  delete only its `<doi>.pdf` (+ any `<doi>_SI_*`), not the whole dir.
- **Threaded** (`--workers`, default 4) with per-request timeouts (article 30 s,
  PDF 90 s, SI 45 s) so a slow/hanging host can never freeze the batch.

## Key Pitfalls (read before debugging)

1. **BMC is OA — do NOT reach for Edge/CDP.** The earlier CDP variant
   (`connect_over_cdp` on 9229) repeatedly hung at connect and deadlocked when the
   launcher spawned two copies. The HTTP version here sidesteps all of that.
2. **`biomedcentral.com/content/pdf/<DOI>.pdf` returns HTML** (a redirect page),
   not the PDF — always prefer `link.springer.com/content/pdf/<DOI>.pdf`.
3. **SI dedupe is by content hash, not link.** One ESM reachable via two URLs
   saves twice without the sha256 guard. JSON/HTML responses (e.g. a `{"id":…}`
   body) must be rejected — they are not SI.
4. **Duplicate-process spawns**: if a launcher starts two copies of the script,
   both would hammer the network. The HTTP version is stateless per-DOI and uses
   file-based resume, so even two copies just re-skip finished DOIs (no corruption),
   though for cleanliness kill the extra one. (The old CDP variant needed an explicit
   single-instance lock file; the HTTP version doesn't, by design.)
5. **Banner avoidance**: keep `--interval` ≥ 2 s and `--workers` modest (4).
6. **"Process gone" is NOT a crash — verify before restarting.** This downloader
   runs, downloads everything, prints `=== Done: N/M main PDFs ===`, and then
   **exits on its own**. A missing process just means it finished. Before you
   conclude it hung/crashed, read the tail of `<OUTPUT_DIR>/bmc_http.log`:
   - tail shows `=== Done: ... ===` → it completed normally; do NOT relaunch
     (a relaunch only re-skips already-done DOIs and wastes a cycle).
   - tail frozen mid-way (no `Done`, no recent timestamp) → it really stalled;
     check the last DOI line for a `FAIL`, then relaunch to resume.
7. **Retrying only the failed DOIs**: the run logs `FAIL PDF <doi>` per failure.
   To re-pull just those, put them in a `.txt` (one per line) and re-run with
   `--source failed.txt`; resume skips the good ones automatically.
   - A single `FAIL PDF` is almost always transient (network blip) — re-running
     that DOI alone re-fetches the real PDF; see pitfalls §5 for a worked example.

## Resources

- `scripts/dl_bmc.py` — the downloader (pure urllib, threaded, OA over HTTPS;
  `--source` HTML/txt/json | `--dois` inline; `--out`/`--workers`/`--interval`/
  `--limit`/`--no-si`/`--dry-run`; resume by filename+magic; sha256 SI dedupe;
  JSON/HTML rejection; per-request timeouts).
- `references/pitfalls.md` — extended notes (extraction strategy, SI keyword set,
  why OA needs no browser, the CDP-variant failure history this replaced).
