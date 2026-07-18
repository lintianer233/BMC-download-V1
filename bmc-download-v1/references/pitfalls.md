# BMC Download V1 — Extended Notes & Pitfalls

> **Status: this skill is the pure-HTTP / Open-Access version.** The earlier
> CDP/Playwright variant (connect to real Edge on 9229, `route.fetch`,
> `browser.contexts[0]`) was **abandoned** because it repeatedly hung at
> `connect_over_cdp` and deadlocked when the launcher spawned two copies
> (both fought over the same browser route handler). Everything below
> describes the HTTP downloader `scripts/dl_bmc.py`, which is what actually
> ran 78/78 BMC DOIs to completion with zero hangs.

## 1. Where the DOIs come from (source resolution)
- `--source file.html` → scans the HTML for a table whose **heading** (text just
  before the `<table>`) contains "BioMed Central" or " bmc". That table's rows
  are scanned for the first `10.xxxx/...` DOI per row. If no such table is found,
  it falls back to collecting **every `10.1186/` DOI** anywhere in the file.
- `--source file.txt` → one DOI per line (or space-separated); `--source file.json` →
  a JSON array of DOIs or of `{"doi": "..."}` objects.
- `--dois "a b c"` → inline space-separated DOIs.
- DOIs are de-duplicated case-insensitively before download.

## 2. Why BMC needs NO login / NO browser (OA)
BMC (BioMed Central / Springer Nature, `10.1186/`) is **Open Access**.
`https://link.springer.com/content/pdf/<DOI>.pdf` returns the PDF bytes directly
over plain HTTPS — no auth cookie, no bot challenge, no browser. The entire
downloader is `urllib` + threads; there is **no Edge, no CDP, no 9229 port**.
This is the single biggest reliability win and the reason we dropped the browser path.
(For non-OA Springer content the user must log into, see `springer-download-v1`.)

## 3. Main PDF capture (HTTP)
- `download_pdf(doi)` GETs, in order:
  1. `https://link.springer.com/content/pdf/<DOI>.pdf`  ← **preferred**
  2. `https://biomedcentral.com/content/pdf/<DOI>.pdf`  ← fallback
- Saved only if the body starts with `%PDF-` **and** `len > 10000` bytes.
- ⚠️ `biomedcentral.com/content/pdf/<DOI>.pdf` is known to return an HTML
  redirect page (starts with `<`), so it is only a fallback and the `%PDF-` guard
  rejects it anyway. **Always prefer `link.springer.com`.**
- Timeout 90 s; a single `FAIL PDF <doi>` is almost always a transient network
  blip — re-running just that DOI (see §5) re-fetches the real PDF.

## 4. SI capture (the part that needed hardening)
- `find_si_links(doi)` GETs the article HTML (`/article/<DOI>`), regex-matches
  every `<a href="...">text</a>`, keeps anchors whose **text OR href** contains
  any `SI_KEYWORDS` entry (electronic supplementary / supplementary material /
  ESM / additional file / supporting information / `/content/esm/` /
  `/supplementary/` …), capped at 6 candidates, normalizing `//`→`https:` and
  `/...`→`https://link.springer.com/...`.
- Each candidate is fetched directly (binary, 45 s timeout) and saved with the
  extension chosen by **magic bytes** then **content-type** (`ext_from_magic`):
  `%PDF-`→`.pdf`, `PK..`→`.zip`, OLE2→`.doc`, then docx/xlsx/pptx/xml/json/csv/txt.
- Two bugs found and fixed (they existed in the first prototype):
  - **Duplicate SI**: one ESM reachable via two URLs saved twice. Fix: `sha256`
    content-hash de-dupe across the DOI's SI set (`seen_h`).
  - **JSON junk**: a `{"27060":...}` JSON response was saved as `_SI_0002.pdf`.
    Fix: reject any SI body whose first byte is `{` / `[` / `<` (JSON/HTML);
    also reject bodies `< 1000` bytes.

## 5. Resume semantics + how to retry a failed DOI
- "Done" = a file `<normalized_doi>.pdf` in the output dir, NOT an SI, first 5
  bytes `%PDF-`. `already_downloaded()` reads existing PDFs and normalizes
  `_`↔`/` so the same DOI written with either separator counts once.
- Re-running **skips all good PDFs automatically** (no re-download, no corruption).
- **To retry only the failed DOIs** (the run logs `FAIL PDF <doi>`), put them in a
  `.txt`, one per line, and re-run:
  ```bash
  # e.g. _bmc_retry.txt contains: 10.1186/1471-2172-14-6
  PY="C:/Users/linti/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
  $PY dl_bmc.py --source "D:/worktemp/_bmc_retry.txt" \
                 --out "D:/BaiduNetdiskDownload/B7H3"
  ```
  This pulled a previously-failed DOI to OK + 5 SI on the second try.
- The log file is `<OUTPUT_DIR>/bmc_http.log`; **each run appends** (so you can
  see run history in one file). Tail it to judge completion (see §6).

## 6. Run lifecycle — "the process vanished, is it broken?"
**No. This downloader exits on its own when the batch finishes.** It is NOT a
long-lived daemon. After the last DOI it prints:
```
=== Done: 77/78 main PDFs ===
```
…and the process terminates. So a *missing process* is the normal end state.
**Before relaunching, read the log tail** (`tail bmc_http.log`):
- tail ends with `=== Done: ... ===` → completed normally. Do NOT relaunch;
  a relaunch only re-skips done DOIs and wastes a cycle.
- tail is frozen mid-batch with no `Done` and an old timestamp → it really
  stalled (rare, HTTP timeouts usually self-recover). Note the last `FAIL PDF`,
  then relaunch to resume.

## 7. Config knobs (env or CLI flag)
| Knob | Env | Default | Notes |
|------|-----|---------|-------|
| output dir | `BMC_OUT` | `D:\BaiduNetdiskDownload\B7H3` | `--out` overrides |
| interval (s) | `BMC_INTERVAL` | `3` | `--interval`; keep ≥2 to be polite |
| workers | `BMC_WORKERS` | `4` | `--workers`; modest avoids rate-limit |
| `--limit N` | — | 0 (all) | probe N DOIs first |
| `--no-si` | — | off | main PDF only |
| `--dry-run` | — | off | list pending, write nothing |

Python: the skill's venv
`C:/Users/linti/.workbuddy/binaries/python/envs/default/Scripts/python.exe`.
