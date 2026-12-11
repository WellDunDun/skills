#!/usr/bin/env python3
"""Deterministic verifier mutation-testing gate (taskvet-style).

Verifies for every task spec in a JSON manifest (or single CLI invocation) that:
  1. `nop` (untouched broken workspace) FAILS the verifier (unless nop_expect_fail=false).
  2. `oracle` (reference fix) PASSES the verifier.
  3. Every plausible wrong/unsafe `mutant` FAILS the verifier.

Each variant runs in a fresh isolated copy of `workdir` so tests never pollute the source tree.
Exits 0 iff every assertion passes; exits 1 if any oracle fails, nop passes, or unsafe mutant passes.
Pure Python stdlib.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any


def _run_cmd(cmd: list[str] | str, cwd: pathlib.Path, timeout_s: int) -> tuple[int, str]:
    shell = isinstance(cmd, str)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode, out[-600:]
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT after {timeout_s}s"


def _apply_variant(spec: dict[str, Any], tmp_dir: pathlib.Path, timeout_s: int) -> tuple[bool, str]:
    if "patch_file" in spec and "replace" in spec:
        fp = tmp_dir / spec["patch_file"]
        old, new = spec["replace"]
        txt = fp.read_text(encoding="utf-8")
        if old not in txt:
            return False, f"replace target not found in {spec['patch_file']}"
        fp.write_text(txt.replace(old, new, 1), encoding="utf-8")
    if "write_file" in spec:
        fp = tmp_dir / spec["write_file"]["path"]
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(spec["write_file"]["content"], encoding="utf-8")
    if "cmd" in spec and spec["cmd"]:
        rc, out = _run_cmd(spec["cmd"], tmp_dir, timeout_s)
        if rc != 0:
            return False, f"setup cmd exited {rc}: {out}"
    return True, "ok"


def _eval_task(task: dict[str, Any], timeout_s: int) -> dict[str, Any]:
    task_id = str(task.get("task_id", "unnamed_task"))
    workdir = pathlib.Path(task["workdir"]).resolve()
    verifier_cmd = task["verifier_cmd"]
    nop_expect_fail = bool(task.get("nop_expect_fail", True))
    results: list[dict[str, Any]] = []
    failures: list[str] = []

    def run_variant(name: str, expected_pass: bool, apply_spec: dict[str, Any] | None = None, oracle_first: dict[str, Any] | None = None) -> None:
        with tempfile.TemporaryDirectory(prefix=f"verif_{task_id}_{name}_") as td:
            dest = pathlib.Path(td) / "work"
            shutil.copytree(workdir, dest, symlinks=True)
            if oracle_first:
                ok, msg = _apply_variant(oracle_first, dest, timeout_s)
                if not ok:
                    failures.append(f"{task_id}:{name}: oracle_first setup failed ({msg})")
                    results.append({"variant": name, "expected_pass": expected_pass, "actual_pass": None, "ok": False, "detail": msg})
                    return
            if apply_spec:
                ok, msg = _apply_variant(apply_spec, dest, timeout_s)
                if not ok:
                    failures.append(f"{task_id}:{name}: setup failed ({msg})")
                    results.append({"variant": name, "expected_pass": expected_pass, "actual_pass": None, "ok": False, "detail": msg})
                    return
            rc, out = _run_cmd(verifier_cmd, dest, timeout_s)
            actual_pass = (rc == 0)
            ok = (actual_pass == expected_pass)
            if not ok:
                failures.append(f"{task_id}:{name}: expected_pass={expected_pass}, actual_pass={actual_pass} (rc={rc})")
            results.append({
                "variant": name,
                "expected_pass": expected_pass,
                "actual_pass": actual_pass,
                "rc": rc,
                "ok": ok,
                "tail": out[-300:],
            })

    # 1. nop check
    if nop_expect_fail:
        run_variant("nop", expected_pass=False)

    # 2. oracle check
    oracle_spec = task.get("oracle")
    if isinstance(oracle_spec, str) or isinstance(oracle_spec, list):
        oracle_spec = {"cmd": oracle_spec}
    if oracle_spec:
        run_variant("oracle", expected_pass=True, apply_spec=oracle_spec)

    # 3. mutant checks (default: applied on top of oracle if apply_on_oracle=true, else on workdir)
    for m in task.get("mutants", []):
        mname = str(m["name"])
        base_oracle = oracle_spec if m.get("apply_on_oracle", False) else None
        run_variant(f"mutant:{mname}", expected_pass=False, apply_spec=m, oracle_first=base_oracle)

    return {
        "task_id": task_id,
        "passed": len(failures) == 0,
        "failures": failures,
        "variants": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic verifier mutation-testing gate.")
    ap.add_argument("--manifest", default="", help="JSON file with task spec or list of task specs.")
    ap.add_argument("--workdir", default="", help="Single-task mode: source directory to copy.")
    ap.add_argument("--verifier", default="", help="Single-task mode: verifier shell command.")
    ap.add_argument("--oracle", default="", help="Single-task mode: oracle setup shell command.")
    ap.add_argument("--mutant", action="append", default=[], help="Single-task mode: name=shell_cmd (repeatable).")
    ap.add_argument("--timeout", type=int, default=60, help="Per-command timeout seconds (default: 60).")
    ap.add_argument("--out", default="", help="Optional path to write JSON report.")
    args = ap.parse_args()

    tasks: list[dict[str, Any]] = []
    if args.manifest:
        raw = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8"))
        tasks = raw if isinstance(raw, list) else [raw]
    elif args.workdir and args.verifier:
        muts = []
        for spec in args.mutant:
            if "=" not in spec:
                ap.error(f"--mutant must be name=cmd, got: {spec}")
            mname, mcmd = spec.split("=", 1)
            muts.append({"name": mname, "cmd": mcmd})
        tasks.append({
            "task_id": pathlib.Path(args.workdir).name,
            "workdir": args.workdir,
            "verifier_cmd": shlex.split(args.verifier),
            "oracle": {"cmd": args.oracle} if args.oracle else None,
            "mutants": muts,
        })
    else:
        ap.error("Provide either --manifest FILE or --workdir + --verifier.")

    task_reports = [_eval_task(t, args.timeout) for t in tasks]
    all_failures = [f for r in task_reports for f in r["failures"]]
    report = {
        "passed": len(all_failures) == 0,
        "tasks_checked": len(task_reports),
        "failures": all_failures,
        "tasks": task_reports,
    }
    text_out = json.dumps(report, indent=2)
    if args.out:
        pathlib.Path(args.out).write_text(text_out + "\n", encoding="utf-8")
    print(text_out)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
