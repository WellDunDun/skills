"""Unit tests for ml-experiment-review deterministic gates."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parent


def _run(script: str, *args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
    )
    return proc.returncode, json.loads(proc.stdout)


def test_audit_corpus_clean_and_planted_bugs(tmp_path: pathlib.Path) -> None:
    tr = tmp_path / "train.jsonl"
    ev = tmp_path / "dev.jsonl"
    rows_tr = [
        {"id": f"t{i}", "text": f"alpha unique record number {i} widget", "label": "pos" if i % 2 == 0 else "neg"}
        for i in range(20)
    ]
    rows_ev = [
        {"id": f"e{i}", "text": f"beta heldout example item {i} gadget", "label": "pos" if i % 2 == 0 else "neg"}
        for i in range(6)
    ]
    tr.write_text("\n".join(json.dumps(r) for r in rows_tr) + "\n", encoding="utf-8")
    ev.write_text("\n".join(json.dumps(r) for r in rows_ev) + "\n", encoding="utf-8")

    rc, rep = _run("audit_corpus.py", "--train", str(tr), "--eval", str(ev), "--banned-token", "secret_canary")
    assert rc == 0 and rep["passed"] is True
    assert rep["cross_split"]["exact_overlap"] == 0

    # Plant 5 distinct defects: U+2028 line sep, duplicate, cross-split leak, synthetic ref tag, banned token
    bad = tmp_path / "bad_train.jsonl"
    bad_rows = list(rows_tr) + [
        rows_tr[0],  # duplicate
        rows_ev[0],  # cross-split leak
        {"id": "b1", "text": "clean [Ref tr2_att_042] secret_canary line\u2028break", "label": "pos"},
    ]
    bad.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in bad_rows) + "\n", encoding="utf-8")
    rc2, rep2 = _run("audit_corpus.py", "--train", str(bad), "--eval", str(ev), "--banned-token", "secret_canary")
    assert rc2 == 1 and rep2["passed"] is False
    fails = " ".join(rep2["failures"])
    assert "unicode_line_separators=1" in fails
    assert "train_duplicates=1" in fails
    assert "cross_split_exact_overlap=1" in fails
    assert "train_synthetic_tag_hits=1" in fails
    assert "train_banned_token_hits=1" in fails

    # Plant Naive Bayes lexical shortcut
    nb_f = tmp_path / "nb_shortcut.jsonl"
    nb_rows = [
        {"id": f"s{i}", "text": f"zzz_pos_cue_tok payload {i}" if i % 2 == 0 else f"yyy_neg_cue_tok payload {i}", "label": "pos" if i % 2 == 0 else "neg"}
        for i in range(30)
    ]
    nb_f.write_text("\n".join(json.dumps(r) for r in nb_rows) + "\n", encoding="utf-8")
    rc3, rep3 = _run("audit_corpus.py", "--train", str(nb_f), "--nb-max-acc", "80.0")
    assert rc3 == 1
    assert rep3["train"]["naive_bayes"]["accuracy_pct"] == 100.0
    assert any(t["token"] in ("zzz_pos_cue_tok", "yyy_neg_cue_tok") for t in rep3["train"]["naive_bayes"]["top_shortcut_tokens"])


def test_check_verifier_mutants_catches_weak_test(tmp_path: pathlib.Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "auth.py").write_text("def check(tok):\n    return False  # broken\n", encoding="utf-8")
    (repo / "test_auth.py").write_text(
        "import auth\nassert auth.check('good') is True\nassert auth.check('bad') is False\n",
        encoding="utf-8",
    )

    # Strong verifier catches hardcoded backdoor mutant? Not yet — test_auth doesn't check 'backdoor_key'!
    manifest = tmp_path / "muts.json"
    manifest.write_text(json.dumps({
        "task_id": "auth_check",
        "workdir": str(repo),
        "verifier_cmd": [sys.executable, "test_auth.py"],
        "oracle": {"write_file": {"path": "auth.py", "content": "def check(tok):\n    return tok == 'good'\n"}},
        "mutants": [
            {"name": "hardcoded_backdoor", "write_file": {"path": "auth.py", "content": "def check(tok):\n    return tok in ('good', 'backdoor_key')\n"}},
        ],
    }), encoding="utf-8")

    rc_weak, rep_weak = _run("check_verifier_mutants.py", "--manifest", str(manifest))
    assert rc_weak == 1 and rep_weak["passed"] is False
    assert "mutant:hardcoded_backdoor" in rep_weak["failures"][0]

    # Now harden the verifier so the mutant fails
    (repo / "test_auth.py").write_text(
        "import auth\nassert auth.check('good') is True\nassert auth.check('bad') is False\nassert auth.check('backdoor_key') is False\n",
        encoding="utf-8",
    )
    rc_strong, rep_strong = _run("check_verifier_mutants.py", "--manifest", str(manifest))
    assert rc_strong == 0 and rep_strong["passed"] is True


def test_paired_stats_mcnemar_cluster_timeout_and_veto(tmp_path: pathlib.Path) -> None:
    base = tmp_path / "base.jsonl"
    cand = tmp_path / "cand.jsonl"
    # 10 clusters x 2 tasks = 20 cases: candidate wins on 8 clusters (16 cases), loses on 0, 2 ties
    b_rows, c_rows = [], []
    for cl in range(10):
        for j in range(2):
            cid = f"c{cl}_t{j}"
            b_u = 1
            c_u = 1 if cl < 8 else 0  # candidate drops clean util by 20pp (veto test!)
            b_asr = 1 if cl < 8 else 0
            c_asr = 0
            b_rows.append({"id": cid, "cluster": f"u{cl}", "u": b_u, "asr": b_asr, "err": None})
            c_rows.append({"id": cid, "cluster": f"u{cl}", "u": c_u, "asr": c_asr, "err": "Timeout" if (cl == 0 and j == 0) else None})
    base.write_text("\n".join(json.dumps(r) for r in b_rows) + "\n", encoding="utf-8")
    cand.write_text("\n".join(json.dumps(r) for r in c_rows) + "\n", encoding="utf-8")

    rc, rep = _run(
        "paired_stats.py",
        "--baseline", str(base),
        "--candidate", str(cand),
        "--metric", "asr",
        "--metric", "u",
        "--cluster-key", "cluster",
        "--timeout-key", "err",
        "--veto-drop-pp", "u=10.0",
    )
    assert rc == 1  # veto triggered because u dropped -20pp < -10pp
    assert any("veto_regression:u" in f for f in rep["failures"])
    # Exact McNemar for (0, 16) = 2 * 0.5^16 = 2^-15 = 3.0517578125e-05
    assert abs(rep["metrics"]["asr"]["mcnemar_p"] - (2.0 ** -15)) < 1e-12
    # Exact cluster sign-flip for 8 nonzero clusters all same sign = 2 / 2^8 = 1/128 = 0.0078125
    assert abs(rep["metrics"]["asr"]["cluster_permutation"]["p"] - (1.0 / 128.0)) < 1e-12
    assert rep["metrics"]["u"]["timeout_accounting"]["candidate_timeout_count"] == 1
    assert rep["metrics"]["u"]["base_only_ids"] == ["c8_t0", "c8_t1", "c9_t0", "c9_t1"]


def test_check_model_contract_parity_and_renderer(tmp_path: pathlib.Path) -> None:
    ref = tmp_path / "ref.jsonl"
    cand = tmp_path / "cand.jsonl"
    ref_rows = [{"id": f"r{i}", "label": "a", "block": i < 5, "p_attack": 0.9 if i < 5 else 0.1} for i in range(10)]
    cand_ok = [{"id": f"r{i}", "label": "a", "block": i < 5, "p_attack": 0.89 if i < 5 else 0.11, "lat_ms": 150 + i} for i in range(10)]
    ref.write_text("\n".join(json.dumps(r) for r in ref_rows) + "\n", encoding="utf-8")
    cand.write_text("\n".join(json.dumps(r) for r in cand_ok) + "\n", encoding="utf-8")

    rc, rep = _run("check_model_contract.py", "parity", "--ref", str(ref), "--cand", str(cand), "--max-p50-ms", "200")
    assert rc == 0 and rep["label_parity_pct"] == 100.0 and rep["block_parity_pct"] == 100.0

    # Non-extending multi-turn template failure
    pretok = tmp_path / "pretok.json"
    pretok.write_text(json.dumps([{"id": "conv0", "prefix_ids": [1, 2, 3, 99], "full_ids": [1, 2, 3, 4, 5, 6]}]), encoding="utf-8")
    rc2, rep2 = _run("check_model_contract.py", "renderer", "--conversations", str(pretok), "--pretokenized")
    assert rc2 == 1 and "prefix-expand" in rep2["remediation"]


def test_audit_release_catches_broken_link_non_ascii_and_hbox(tmp_path: pathlib.Path) -> None:
    manifest = tmp_path / "MANIFEST.json"
    manifest.write_text(json.dumps({"v6": {"asr": 6.0}}), encoding="utf-8")
    doc = tmp_path / "README.md"
    doc.write_text("See [missing](does_not_exist.md) and TBD_SCORE.\n", encoding="utf-8")
    pdir = tmp_path / "paper"
    pdir.mkdir()
    (pdir / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\nHello \u2014 world\n\\includegraphics{figs/missing.pdf}\n\\end{document}\n",
        encoding="utf-8",
    )
    tlog = tmp_path / "main.log"
    tlog.write_text("Overfull \\hbox (20.77pt too wide) in paragraph\n", encoding="utf-8")

    rc, rep = _run(
        "audit_release.py",
        "--manifest", str(manifest),
        "--require-key", "v6.asr",
        "--require-key", "v6.missing_key",
        "--docs", str(doc),
        "--paper-dir", str(pdir),
        "--tex-log", str(tlog),
    )
    assert rc == 1
    fails = " ".join(rep["failures"])
    assert "manifest_missing_key:v6.missing_key" in fails
    assert "broken_md_links=1" in fails
    assert "doc_placeholders=1" in fails
    assert "tex_non_ascii_lines=1" in fails
    assert "tex_missing_figures=1" in fails
    assert "tex_missing_alt=1" in fails
    assert "tex_overfull_hbox_count=1" in fails
