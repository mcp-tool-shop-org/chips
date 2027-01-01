"""Exercise the CLI in isolated directories with two independent interpreters."""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


# Pause a writer at a known point to expose stale reads and late projections.
WORKER = """
import os, sys, time
from pathlib import Path
import chip

assert Path(chip.HERE) == Path.cwd()
phase = sys.argv[1]
load = chip.load_rows
replace = os.replace

def pause():
    Path("paused").touch()
    deadline = time.monotonic() + 10
    while not Path("resume").exists():
        if time.monotonic() > deadline:
            raise TimeoutError("writer not released")
        time.sleep(0.01)

def read():
    rows = load()
    if phase == "loaded":
        pause()
    return rows

def publish(src, dst):
    if phase == "fail-data" and dst == chip.JSONL_PATH:
        raise OSError("injected data failure")
    if phase == "fail-markdown" and dst == chip.MD_PATH:
        raise OSError("injected projection failure")
    replace(src, dst)
    if phase == "published" and dst == chip.JSONL_PATH:
        pause()

chip.load_rows = read
os.replace = publish
Path("started-" + phase).touch()
chip.main(sys.argv[2:])
"""


class ConcurrentRegistry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copyfile(Path(__file__).with_name("chip.py"), self.root / "chip.py")

    def start(self, phase, args):
        proc = subprocess.Popen(
            [sys.executable, "-c", WORKER, phase, *args], cwd=self.root,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=5)

    def wait_for(self, marker):
        deadline = time.monotonic() + 5
        while not (self.root / marker).exists():
            self.assertLess(time.monotonic(), deadline, marker)
            time.sleep(0.01)

    def race(self, first, second, phase="loaded", second_exit=0):
        a = self.start(phase, first)
        self.wait_for("paused")
        b = self.start("other", second)
        self.wait_for("started-other")
        try:
            b.wait(timeout=0.3)
        except subprocess.TimeoutExpired:
            pass  # A serialized writer waits until the first writer commits.
        (self.root / "resume").touch()
        for proc, expected in [(a, 0), (b, second_exit)]:
            _, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, expected, err)
        rows = [json.loads(line) for line in
                (self.root / "registry.jsonl").read_text(encoding="utf-8").splitlines()]
        lines = (self.root / "registry.md").read_text(encoding="utf-8").splitlines()
        table = [line for line in lines if line.startswith("| ")][2:]
        fields = "id agreed intent branch base_sha produced_sha status await_plan".split()
        self.assertEqual(table, [
            "| " + " | ".join(row[field] for field in fields) + " |" for row in rows
        ])
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        return rows

    def test_two_adds_keep_both_rows(self):
        rows = self.race(["add", "--id", "a"], ["add", "--id", "b"])
        self.assertEqual([row["id"] for row in rows], ["a", "b"])

    def test_duplicate_is_rejected_after_first_commit(self):
        rows = self.race(["add", "--id", "a"], ["add", "--id", "a"], second_exit=1)
        self.assertEqual(len(rows), 1)

    def test_update_and_add_preserve_extra_fields(self):
        (self.root / "registry.jsonl").write_text('{"id":"a","extra":42}\n', encoding="utf-8")
        rows = self.race(["update", "a", "--intent", "changed"], ["add", "--id", "b"])
        self.assertEqual([row["id"] for row in rows], ["a", "b"])
        self.assertEqual((rows[0]["intent"], rows[0]["extra"]), ("changed", 42))

    def test_projection_cannot_lag_behind_a_second_writer(self):
        rows = self.race(["add", "--id", "a"], ["update", "a", "--intent", "latest"],
                         phase="published")
        self.assertEqual(rows[0]["intent"], "latest")

    def test_failed_data_replace_leaves_both_files_intact(self):
        data = self.root / "registry.jsonl"
        markdown = self.root / "registry.md"
        data.write_bytes(b'{"id":"existing"}\n')
        markdown.write_bytes(b"previous projection")
        proc = self.start("fail-data", ["add", "--id", "new"])
        _, err = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(b"injected data failure", err)
        self.assertEqual(data.read_bytes(), b'{"id":"existing"}\n')
        self.assertEqual(markdown.read_bytes(), b"previous projection")
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_partial_commit_is_reported_and_next_update_rebuilds_projection(self):
        proc = self.start("fail-markdown", ["add", "--id", "new"])
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 1)
        self.assertIn(b"registry.jsonl committed", err)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        retry = self.start("retry", ["update", "new", "--intent", "recovered"])
        _, err = retry.communicate(timeout=10)
        self.assertEqual(retry.returncode, 0, err)
        self.assertIn("| recovered |", (self.root / "registry.md").read_text(encoding="utf-8"))

    def command(self, *args, reject=None):
        files = [self.root / name for name in ("registry.jsonl", "registry.md")]

        def snapshot():
            return [path.read_bytes() if path.exists() else None for path in files]

        before = snapshot()
        proc = self.start("cli", args)
        _, err = proc.communicate(timeout=10)
        if reject is not None:
            self.assertEqual(proc.returncode, 1, err)
            self.assertIn(reject, err.decode())
            self.assertEqual(snapshot(), before)
            self.assertEqual(list(self.root.glob("*.tmp")), [])
            return
        self.assertEqual(proc.returncode, 0, err)
        return [json.loads(line) for line in files[0].read_text(encoding="utf-8").splitlines()]

    def test_agreement_requires_branch_and_plan_and_reserves_only_when_active(self):
        self.command("add", "--id", "a", "--status", "agreed", "--branch", "  ",
                     "--await-plan", "verify", reject="--branch")
        self.command("add", "--id", "a", "--status", "agreed", "--branch", "chip/a",
                     reject="--await-plan")
        self.command("add", "--id", "proposal", "--branch", "chip/a")
        self.command("add", "--id", "a", "--status", "agreed", "--branch", "chip/a",
                     "--await-plan", "verify")
        self.command("update", "proposal", "--status", "agreed", "--await-plan", "merge",
                     reject="already owned")
        self.command("add", "--id", "b", "--status", "agreed", "--branch", "chip/A",
                     "--await-plan", "merge")
        self.command("update", "b", "--branch", " chip/a ", reject="already owned")
        self.command("update", "a", "--branch", "", reject="--branch")
        self.command("update", "a", "--await-plan", " ", reject="--await-plan")
        self.command("update", "a", "--status", "agreed", "--await-plan", "review")

    def test_adjacent_transitions_completion_and_branch_reuse(self):
        for status in ("spawned", "awaiting", "reconciled"):
            self.command("add", "--id", "a", "--status", status, reject="must start")
        rows = self.command("add", "--id", "a")
        self.assertEqual(rows[0]["status"], "proposed")
        self.command("update", "a", "--status", "spawned", reject="transition")
        self.command("update", "a", "--status", "agreed", "--branch", "chip/a",
                     "--base-sha", "unknown (branched from example main)", "--await-plan", "merge")
        self.command("update", "a", "--status", "spawned")
        self.command("add", "--id", "b", "--status", "agreed", "--branch", "chip/a",
                     "--await-plan", "verify", reject="already owned")
        self.command("update", "a", "--status", "agreed", reject="transition")
        self.command("update", "a", "--status", "reconciled", "--produced-sha", "1a28e35",
                     reject="transition")
        self.command("update", "a", "--status", "awaiting")
        self.command("add", "--id", "b", "--status", "agreed", "--branch", "chip/a",
                     "--await-plan", "verify", reject="already owned")
        self.command("update", "a", "--status", "reconciled", reject="--produced-sha")
        self.command("update", "a", "--status", "reconciled", "--produced-sha", "1a28e35")
        self.command("update", "a", "--produced-sha", "  ", reject="--produced-sha")
        self.command("update", "a", "--status", "awaiting", reject="transition")
        rows = self.command("add", "--id", "b", "--status", "agreed", "--branch", "chip/a",
                            "--await-plan", "verify")
        self.assertEqual(rows[0]["produced_sha"], "1a28e35")
        self.assertEqual(rows[0]["base_sha"], "unknown (branched from example main)")
        self.assertEqual([row["status"] for row in rows], ["reconciled", "agreed"])
        self.assertIn("| 1a28e35 | reconciled |", (self.root / "registry.md").read_text(encoding="utf-8"))

    def test_competing_agreements_have_one_owner(self):
        claim = ["--status", "agreed", "--branch", "chip/shared", "--await-plan", "merge"]
        rows = self.race(["add", "--id", "a", *claim], ["add", "--id", "b", *claim],
                         second_exit=1)
        self.assertEqual([row["id"] for row in rows], ["a"])

    def test_sparse_legacy_row_can_be_edited_but_cannot_skip_agreement(self):
        (self.root / "registry.jsonl").write_text('{"id":"a","extra":42}\n', encoding="utf-8")
        self.command("update", "a", "--intent", "corrected")
        self.command("update", "a", "--status", "spawned", reject="transition")
        rows = self.command("update", "a", "--status", "agreed", "--branch", "chip/a",
                            "--await-plan", "verify")
        self.assertEqual((rows[0]["extra"], rows[0]["intent"]), (42, "corrected"))
