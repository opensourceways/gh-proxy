#!/usr/bin/env python3
"""Unit & structure tests for gh-proxy formal-* skills (pure stdlib)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT = Path(__file__).resolve().parent / "check_formal_scope.py"
SKILLS_ROOT = REPO_ROOT / ".agents" / "skills"
EXPECTED_SKILLS = (
    "formal-dev",
    "formal-intent",
    "formal-model",
    "formal-spec-review",
    "formal-verify",
    "formal-deliver",
)


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    verify_line = None
    for line in proc.stdout.splitlines():
        if line.startswith("VERIFY_JSON "):
            verify_line = line[len("VERIFY_JSON "):]
    assert verify_line is not None, f"missing VERIFY_JSON in stdout={proc.stdout!r} stderr={proc.stderr!r}"
    return proc.returncode, json.loads(verify_line)


class GhProxyFormalSkillTest(unittest.TestCase):
    def _setup_workspace(self, tmp: Path, mutants: list[str] | None = None, tcbs: list[str] | None = None):
        spec_dir = tmp / "formal"
        app_dir = tmp / "app"
        spec_dir.mkdir(parents=True, exist_ok=True)
        app_dir.mkdir(parents=True, exist_ok=True)

        modeled_src = app_dir / "main.py"
        modeled_src.write_text("# v1\n", encoding="utf-8")

        model = spec_dir / "GhProxyWorkers.tla"
        model.write_text("---- MODULE GhProxyWorkers ----\nSafety == TRUE\n====\n", encoding="utf-8")
        fair_cfg = spec_dir / "fair.cfg"
        fair_cfg.write_text("SPECIFICATION Spec\nINVARIANT Safety\n", encoding="utf-8")
        nolimit_cfg = spec_dir / "nolimit.cfg"
        nolimit_cfg.write_text("SPECIFICATION Spec\nCONSTANT TimeoutEnabled = FALSE\n", encoding="utf-8")

        lock_file = spec_dir / "spec.lock.json"
        lock_args = [
            "lock",
            "--base-dir", str(tmp),
            "--lock-file", str(lock_file),
            "--spec", "formal/GhProxyWorkers.tla",
            "--spec", "formal/fair.cfg",
            "--spec", "formal/nolimit.cfg",
            "--modeled-code", "app/main.py",
        ]
        for m in (["nolimit.cfg"] if mutants is None else mutants):
            lock_args.extend(["--mutant", m])
        for t in (["TCB-01"] if tcbs is None else tcbs):
            lock_args.extend(["--tcb", t])

        rc, data = run_cli(*lock_args)
        self.assertEqual(rc, 0, data)

        verify_json = spec_dir / "verify_out.json"
        verify_json.write_text(json.dumps({
            "backend": "tlc",
            "pass": True,
            "runs": [
                {"name": "fair.cfg", "expect": "pass", "actual": "pass"},
                {
                    "name": "nolimit.cfg",
                    "expect": "fail",
                    "actual": "fail",
                    "caught": True,
                    "expect_violated": "WorkerRelease",
                    "violated": ["WorkerRelease"],
                    "forbidden_violated": ["AllAnswered", "Safety"],
                },
            ],
        }), encoding="utf-8")

        receipt = spec_dir / "receipt.md"
        receipt.write_text(
            "# Verification Receipt\n\n"
            "## 3. Trusted Boundaries (TCB)\n\n"
            "| TCB-ID | Summary | Binding | Status |\n"
            "|---|---|---|---|\n"
            "| `TCB-01` | 1 worker = 1 req | `tests/integration/ACCEPTANCE.md` | `verified` |\n\n"
            "## 4. Not Promised / Guarantee Edges\n\n"
            "- Wall-clock latency\n",
            encoding="utf-8",
        )
        return tmp, modeled_src, model, lock_file, verify_json, receipt

    def test_pass_verify_and_deliver(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, _, lock_file, verify_json, receipt = self._setup_workspace(Path(d))
            rc_v, dv = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc_v, 0, dv)
            self.assertEqual(dv["verdict"], "proved")

            rc_d, dd = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "deliver", "--verify-json", str(verify_json), "--receipt", str(receipt),
            )
            self.assertEqual(rc_d, 0, dd)
            self.assertEqual(dd["verdict"], "proved")

    def test_stale_modeled_code_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, modeled_src, _, lock_file, verify_json, _ = self._setup_workspace(Path(d))
            modeled_src.write_text("# v2\n", encoding="utf-8")
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["verdict"], "stale")

    def test_tampered_spec_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, model, lock_file, verify_json, _ = self._setup_workspace(Path(d))
            model.write_text(model.read_text(encoding="utf-8") + "\\* edit\n", encoding="utf-8")
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["verdict"], "stale")

    def test_incomplete_unknown_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, _, lock_file, verify_json, _ = self._setup_workspace(Path(d))
            verify_json.write_text(json.dumps({
                "backend": "z3",
                "pass": False,
                "runs": [
                    {"name": "fair.cfg", "expect": "pass", "actual": "unknown"},
                    {"name": "nolimit.cfg", "expect": "fail", "actual": "fail", "caught": True},
                ],
            }), encoding="utf-8")
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc, 3)
            self.assertEqual(data["verdict"], "incomplete")

    def test_dual_assertion_mutant_rejects_forbidden_violation_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, _, lock_file, verify_json, _ = self._setup_workspace(Path(d))
            verify_json.write_text(json.dumps({
                "backend": "tlc",
                "pass": True,
                "runs": [
                    {"name": "fair.cfg", "expect": "pass", "actual": "pass"},
                    {
                        "name": "nolimit.cfg",
                        "expect": "fail",
                        "actual": "fail",
                        "caught": True,
                        "expect_violated": "WorkerRelease",
                        "violated": ["AllAnswered"],
                        "forbidden_violated": ["AllAnswered", "Safety"],
                    },
                ],
            }), encoding="utf-8")
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc, 1)
            reasons = {v["reason"] for v in data["violations"]}
            self.assertIn("misdirected_mutant", reasons)
            self.assertIn("forbidden_violation", reasons)

    def test_zero_mutants_exit_4(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, _, lock_file, verify_json, _ = self._setup_workspace(Path(d), mutants=[])
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "verify", "--verify-json", str(verify_json),
            )
            self.assertEqual(rc, 4)
            self.assertEqual(data["verdict"], "config-error")

    def test_missing_tcb_or_not_promised_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base, _, _, lock_file, verify_json, receipt = self._setup_workspace(Path(d), tcbs=["TCB-01", "TCB-02"])
            receipt.write_text("# Receipt\n| `TCB-01` | x | `TODO` | `planned` |\n", encoding="utf-8")
            rc, data = run_cli(
                "check", "--base-dir", str(base), "--lock-file", str(lock_file),
                "--stage", "deliver", "--verify-json", str(verify_json), "--receipt", str(receipt),
            )
            self.assertEqual(rc, 1)
            reasons = {v["reason"] for v in data["violations"]}
            self.assertIn("missing_not_promised", reasons)
            self.assertIn("unbound_tcb", reasons)
            self.assertIn("missing_tcb_entry", reasons)

    def test_skills_and_links_integrity(self) -> None:
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        for skill in EXPECTED_SKILLS:
            skill_md = SKILLS_ROOT / skill / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"missing {skill_md}")
            text = skill_md.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), f"{skill_md} missing YAML frontmatter")
            parts = text.split("---\n", 2)
            self.assertEqual(len(parts), 3, f"{skill_md} malformed YAML frontmatter")
            fm = parts[1]
            self.assertIn(f'name: "{skill}"', fm, f"{skill_md} name mismatch")
            self.assertIn("description:", fm, f"{skill_md} missing description")

            for target in link_re.findall(text):
                if target.startswith(("http://", "https://", "file://", "mailto:")):
                    continue
                resolved = (skill_md.parent / target).resolve()
                self.assertTrue(resolved.exists(), f"broken link {target!r} in {skill_md}")

        for rel in (
            "references/backends/tla.md",
            "references/backends/z3.md",
            "templates/intent.md",
            "templates/tcb.md",
            "templates/receipt.md",
            "scripts/check_formal_scope.py",
        ):
            self.assertTrue((SKILLS_ROOT / "formal-dev" / rel).is_file(), f"missing formal-dev/{rel}")


if __name__ == "__main__":
    unittest.main()
