#!/usr/bin/env python3
"""Deterministic ML release, manifest, Markdown link, and arXiv paper audit gate.

Checks:
  1. Valid MANIFEST.json + required dot-path keys exist and are non-null.
  2. Markdown docs/READMEs/model cards: zero TBD_/XXX_ placeholders & every relative
     link/image path resolves on disk.
  3. LaTeX paper directory: zero non-ASCII bytes in .tex, every \\includegraphics target
     exists and carries alt={...}, runs `arxiv-preflight check --strict` when installed.
  4. Compiled PDF: zero `??` / `TBD_` tokens in extracted text (via `pdftotext`), plus
     optional PNG rendering of requested pages (`--render-pages`) for visual check.
  5. Optional TeX log scan flagging `Overfull \\hbox` > --max-overfull-pt.

Exits 0 on PASS, 1 on any violation. Pure Python stdlib (+ optional CLIs).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Any

MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
PLACEHOLDER_RE = re.compile(r"\b(?:TBD_[A-Z0-9_]*|TODO_METRIC|FIXME_NUMBER|XXX_[A-Z0-9_]*)\b")
INCLUDEGFX_RE = re.compile(r"\\includegraphics(?:\[([^\]]*)\])?\{([^}]+)\}")
OVERFULL_RE = re.compile(r"Overfull \\hbox \(([0-9.]+)pt too wide\)")


def _find_arxiv_preflight() -> str | None:
    found = shutil.which("arxiv-preflight")
    if found:
        return found
    local_bin = pathlib.Path.home() / ".local" / "bin" / "arxiv-preflight"
    return str(local_bin) if local_bin.exists() else None


def _get_dot_path(obj: Any, dot_path: str) -> tuple[bool, Any]:
    cur = obj
    for part in dot_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _strip_fenced_code(md: str) -> str:
    return re.sub(r"```[\s\S]*?```", "", md)


def _strip_all_code(md: str) -> str:
    return re.sub(r"`[^`\n]+`", "", _strip_fenced_code(md))


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic ML release & arXiv audit gate.")
    ap.add_argument("--manifest", default="", help="Path to MANIFEST.json.")
    ap.add_argument("--require-key", action="append", default=[], help="Required dot-path key in MANIFEST.json (repeatable).")
    ap.add_argument("--docs", nargs="*", default=[], help="Markdown files (README, docs, model cards) to link- & placeholder-check.")
    ap.add_argument("--paper-dir", default="", help="LaTeX paper directory containing main.tex.")
    ap.add_argument("--pdf", default="", help="Compiled PDF to scan for ?? / TBD_ placeholders.")
    ap.add_argument("--tex-log", default="", help="Optional TeX log file to check for overfull hboxes.")
    ap.add_argument("--max-overfull-pt", type=float, default=12.0, help="Max allowed Overfull \\hbox in pt (default: 12.0).")
    ap.add_argument("--render-pages", default="", help="Comma-separated 1-based PDF pages to render to PNG for visual inspection.")
    ap.add_argument("--render-out", default="", help="Directory for rendered PDF page PNGs.")
    ap.add_argument("--out", default="", help="Optional JSON output path.")
    args = ap.parse_args()

    failures: list[str] = []
    report: dict[str, Any] = {}

    # 1. MANIFEST.json check
    if args.manifest:
        mp = pathlib.Path(args.manifest)
        m_res: dict[str, Any] = {"path": str(mp), "missing_keys": []}
        try:
            mobj = json.loads(mp.read_text(encoding="utf-8"))
            m_res["valid_json"] = True
            for rk in args.require_key:
                ok, val = _get_dot_path(mobj, rk)
                if not ok or val is None:
                    m_res["missing_keys"].append(rk)
                    failures.append(f"manifest_missing_key:{rk}")
        except Exception as exc:
            m_res["valid_json"] = False
            m_res["error"] = str(exc)
            failures.append(f"manifest_invalid:{exc}")
        report["manifest"] = m_res

    # 2. Markdown docs link & placeholder check
    if args.docs:
        broken_links: list[dict[str, str]] = []
        placeholder_hits: list[dict[str, str]] = []
        for d_str in args.docs:
            dp = pathlib.Path(d_str)
            if not dp.exists():
                failures.append(f"doc_missing:{d_str}")
                continue
            txt = dp.read_text(encoding="utf-8")
            prose_md = _strip_all_code(txt)
            for m in PLACEHOLDER_RE.finditer(prose_md):
                placeholder_hits.append({"file": d_str, "match": m.group(0)})
            clean_md = _strip_fenced_code(txt)
            for m in MD_LINK_RE.finditer(clean_md):
                target = m.group(1).strip()
                if target.startswith(("http://", "https://", "mailto:", "#", "file://")):
                    continue
                rel = target.split("#", 1)[0].split("?", 1)[0]
                if not rel:
                    continue
                resolved = (dp.parent / rel).resolve()
                if not resolved.exists():
                    broken_links.append({"file": d_str, "link": target})
        if broken_links:
            failures.append(f"broken_md_links={len(broken_links)}")
        if placeholder_hits:
            failures.append(f"doc_placeholders={len(placeholder_hits)}")
        report["docs"] = {
            "checked": len(args.docs),
            "broken_links": broken_links,
            "placeholders": placeholder_hits,
        }

    # 3. LaTeX paper directory check
    if args.paper_dir:
        pdir = pathlib.Path(args.paper_dir)
        tex_files = sorted(pdir.glob("*.tex"))
        non_ascii: list[dict[str, Any]] = []
        missing_figs: list[str] = []
        missing_alt: list[str] = []
        tex_placeholders: list[dict[str, str]] = []
        for tf in tex_files:
            raw = tf.read_text(encoding="utf-8")
            for ln_no, line in enumerate(raw.split("\n"), start=1):
                bad = [ch for ch in line if ord(ch) > 127]
                if bad:
                    non_ascii.append({"file": tf.name, "line": ln_no, "chars": "".join(bad[:6])})
                if not line.lstrip().startswith("%"):
                    for pm in PLACEHOLDER_RE.finditer(line):
                        tex_placeholders.append({"file": tf.name, "match": pm.group(0)})
            for m in INCLUDEGFX_RE.finditer(raw):
                opts = m.group(1) or ""
                fig_rel = m.group(2).strip()
                if "alt=" not in opts:
                    missing_alt.append(fig_rel)
                cand = pdir / fig_rel
                if not cand.exists() and not any((pdir / f"{fig_rel}{ext}").exists() for ext in (".pdf", ".png", ".jpg")):
                    missing_figs.append(fig_rel)
        if non_ascii:
            failures.append(f"tex_non_ascii_lines={len(non_ascii)}")
        if missing_figs:
            failures.append(f"tex_missing_figures={len(missing_figs)}")
        if missing_alt:
            failures.append(f"tex_missing_alt={len(missing_alt)}")
        if tex_placeholders:
            failures.append(f"tex_placeholders={len(tex_placeholders)}")

        preflight_info: dict[str, Any] = {"ran": False}
        ap_bin = _find_arxiv_preflight()
        if ap_bin:
            proc = subprocess.run([ap_bin, "check", str(pdir), "--strict"], capture_output=True, text=True)
            preflight_info = {
                "ran": True,
                "rc": proc.returncode,
                "output_tail": (proc.stdout + "\n" + proc.stderr).strip()[-600:],
            }
            if proc.returncode != 0:
                failures.append(f"arxiv_preflight_failed(rc={proc.returncode})")

        report["paper"] = {
            "dir": str(pdir),
            "tex_files": [t.name for t in tex_files],
            "non_ascii_sample": non_ascii[:10],
            "missing_figures": missing_figs,
            "missing_alt": missing_alt,
            "placeholders": tex_placeholders,
            "arxiv_preflight": preflight_info,
        }

    # 4. Compiled PDF scan + optional visual page rendering
    if args.pdf:
        pdf_p = pathlib.Path(args.pdf)
        pdf_res: dict[str, Any] = {"path": str(pdf_p)}
        if not pdf_p.exists():
            failures.append(f"pdf_missing:{args.pdf}")
        else:
            if shutil.which("pdftotext"):
                txt = subprocess.check_output(["pdftotext", str(pdf_p), "-"], text=True)
                bad_q = [ln.strip()[:120] for ln in txt.split("\n") if "??" in ln or PLACEHOLDER_RE.search(ln)]
                pdf_res["placeholder_or_qq_hits"] = bad_q[:10]
                if bad_q:
                    failures.append(f"pdf_placeholder_or_qq={len(bad_q)}")
            if args.render_pages and args.render_out and shutil.which("pdftoppm"):
                out_dir = pathlib.Path(args.render_out)
                out_dir.mkdir(parents=True, exist_ok=True)
                rendered: list[str] = []
                for p_tok in [x.strip() for x in args.render_pages.split(",") if x.strip()]:
                    pnum = int(p_tok)
                    prefix = out_dir / f"check_p{pnum:02d}"
                    subprocess.run(
                        ["pdftoppm", "-png", "-r", "140", "-f", str(pnum), "-l", str(pnum), str(pdf_p), str(prefix)],
                        check=True,
                    )
                    rendered.extend(str(f) for f in sorted(out_dir.glob(f"check_p{pnum:02d}*.png")))
                pdf_res["rendered_pngs"] = rendered
        report["pdf"] = pdf_res

    # 5. Optional TeX log overfull hbox check
    if args.tex_log:
        log_txt = pathlib.Path(args.tex_log).read_text(encoding="utf-8", errors="replace")
        bad_hbox = [float(m.group(1)) for m in OVERFULL_RE.finditer(log_txt) if float(m.group(1)) > args.max_overfull_pt]
        report["tex_log"] = {"overfull_gt_max": bad_hbox, "max_overfull_pt": args.max_overfull_pt}
        if bad_hbox:
            failures.append(f"tex_overfull_hbox_count={len(bad_hbox)}(max={max(bad_hbox)}pt)")

    report["passed"] = len(failures) == 0
    report["failures"] = failures
    text_out = json.dumps(report, indent=2)
    if args.out:
        pathlib.Path(args.out).write_text(text_out + "\n", encoding="utf-8")
    print(text_out)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
