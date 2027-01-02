#!/usr/bin/env python3
"""chip.py — registry helper for studio background-task "chips".

Stdlib only (Python 3). No third-party dependencies.

A "chip" is a spun-off Claude Code session that does one bounded task in the
background and reports back. This tool is the single source of truth for which
chips exist, what branch each one owns, and whether its result has been
reconciled. See README.md for the full chip discipline.

Storage:
  registry.jsonl   machine-readable, one JSON object per line (the source of truth)
  registry.md      human-readable table, REGENERATED on every mutation (never hand-edit)

Subcommands:
  add      append a new chip row
  update   change one or more fields on an existing chip (by id)
  list     print the registry as a table
  check    validate registry.jsonl and verify registry.md is in sync
  sync     rebuild registry.md from registry.jsonl

Field schema (see README.md):
  id, agreed, intent, branch, base_sha, produced_sha, status, await_plan

Status lifecycle:
  proposed -> agreed -> spawned -> awaiting -> reconciled
"""

import argparse
import json
import os
import re
import sys
from contextlib import contextmanager, suppress
from datetime import date, datetime, timezone
from tempfile import NamedTemporaryFile

# Make console output safe for non-ASCII (em dashes, etc.) on Windows.
with suppress(AttributeError, OSError):
    sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
JSONL_PATH = os.path.join(HERE, "registry.jsonl")
MD_PATH = os.path.join(HERE, "registry.md")

FIELDS = [
    "id",
    "agreed",
    "intent",
    "branch",
    "base_sha",
    "produced_sha",
    "status",
    "await_plan",
]

STATUSES = ["proposed", "agreed", "spawned", "awaiting", "reconciled"]
ACTIVE = ("agreed", "spawned", "awaiting")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_id(chip_id):
    """Reject blank, untrimmed, or control-whitespace chip identifiers."""
    if not isinstance(chip_id, str) or not chip_id.strip():
        die("chip --id must be nonblank")
    if chip_id != chip_id.strip() or any(ch in chip_id for ch in "\r\n\t"):
        die(
            f"invalid chip --id '{chip_id}'; "
            "must not have leading/trailing or control whitespace"
        )
    return chip_id


def validate_date(value):
    """Require a valid calendar YYYY-MM-DD date string."""
    if not isinstance(value, str) or not ISO_DATE_RE.match(value):
        die(f"invalid --agreed date '{value}'; expected YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        die(f"invalid --agreed date '{value}'; expected a valid calendar YYYY-MM-DD date")
    return value


def die(msg):
    """Print a structured error to stderr and exit non-zero."""
    print(f"chip.py: error: {msg}", file=sys.stderr)
    sys.exit(1)


@contextmanager
def registry_lock():
    """Keep one stable lock across load, validation, commit and Markdown projection."""
    # Never unlink this sibling. A waiting process may already have it open.
    with open(JSONL_PATH + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        # Closing the handle also releases the lock on exceptions and process exit.
        yield


@contextmanager
def staged_text(path):
    """Keep each staging file beside its destination for atomic replacement."""
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", delete=False,
        dir=os.path.dirname(path), prefix=os.path.basename(path) + ".", suffix=".tmp",
    ) as stream:
        try:
            yield stream
        finally:
            stream.close()
            try:
                os.unlink(stream.name)
            except FileNotFoundError:
                pass  # Already published.


def load_rows():
    """Read registry.jsonl into a list of dicts. Returns [] if the file is absent."""
    rows = []
    try:
        with open(JSONL_PATH, "r", encoding="utf-8") as f:
            for lineno, raw in enumerate(f, 1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    die(f"registry.jsonl line {lineno} is not valid JSON: {exc}")
                if not isinstance(row, dict):
                    die(f"registry.jsonl line {lineno} must be a JSON object")
                rows.append(row)
    except FileNotFoundError:
        return rows
    return rows


def _md_cell(value):
    """Escape a value for a single Markdown table cell."""
    s = "" if value is None else str(value)
    return s.replace("|", "\\|").replace("\n", " ").strip()


def render_md(rows):
    """Return the registry.md projection of rows."""
    header = "| " + " | ".join(FIELDS) + " |"
    sep = "| " + " | ".join(["---"] * len(FIELDS)) + " |"
    lines = [
        "# Chip Registry",
        "",
        (
            "_Generated by `chip.py` — do not hand-edit. Use `python chip.py add` /"
            " `python chip.py update <id>` to change rows, then commit both"
            " `registry.jsonl` and `registry.md`._"
        ),
        "",
        header,
        sep,
    ]
    for row in rows:
        lines.append("| " + " | ".join(_md_cell(row.get(k, "")) for k in FIELDS) + " |")
    lines.append("")
    return "\n".join(lines)


def write_rows(rows):
    """Stage both outputs under the writer lock. JSONL is the source of truth."""
    with staged_text(JSONL_PATH) as data, staged_text(MD_PATH) as markdown:
        for row in rows:
            # Known fields first, in schema order; preserve any extras after.
            ordered = {k: row.get(k, "") for k in FIELDS}
            for k, v in row.items():
                if k not in ordered:
                    ordered[k] = v
            data.write(json.dumps(ordered, ensure_ascii=False) + "\n")
        markdown.write(render_md(rows))
        for stream in (data, markdown):
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
        os.replace(data.name, JSONL_PATH)
        try:
            os.replace(markdown.name, MD_PATH)
        except OSError as exc:
            die(f"registry.jsonl committed but registry.md could not be replaced: {exc}")


def write_markdown(rows):
    """Atomically replace registry.md from rows under the writer lock."""
    with staged_text(MD_PATH) as markdown:
        markdown.write(render_md(rows))
        markdown.flush()
        os.fsync(markdown.fileno())
        markdown.close()
        os.replace(markdown.name, MD_PATH)


def _trunc(value, width):
    s = str(value)
    return s if len(s) <= width else s[: width - 3] + "..."


def cmd_list(_args):
    rows = load_rows()
    if not rows:
        print("(registry empty)")
        return
    # Cap the widest free-text columns so the table stays readable in a terminal.
    caps = {"intent": 48, "await_plan": 48}
    widths = {c: len(c) for c in FIELDS}
    display = []
    for row in rows:
        cells = {c: _trunc(row.get(c, ""), caps.get(c, 10_000)) for c in FIELDS}
        display.append(cells)
        for c in FIELDS:
            widths[c] = max(widths[c], len(cells[c]))

    def fmt(cells):
        return "  ".join(str(cells[c]).ljust(widths[c]) for c in FIELDS)

    print(fmt({c: c for c in FIELDS}))
    print("  ".join("-" * widths[c] for c in FIELDS))
    for cells in display:
        print(fmt(cells))


def validate_lifecycle(rows, candidate, previous=None):
    """Check the final row under the writer lock, before publishing either file."""
    status = candidate["status"]
    if status not in STATUSES:
        die(f"invalid status '{status}'; must be one of: {', '.join(STATUSES)}")
    if previous is None:
        if status not in ("proposed", "agreed"):
            die("new chips must start as proposed or agreed")
    else:
        # Older sparse rows can lack a status. They have not recorded agreement.
        old = previous.get("status") or "proposed"
        if old not in STATUSES or STATUSES.index(status) - STATUSES.index(old) not in (0, 1):
            die(f"invalid status transition: {old} -> {status}")

    if status == "proposed":
        return
    for field in ("branch", "await_plan"):
        if not isinstance(candidate.get(field), str) or not candidate[field].strip():
            die(f"{status} requires a nonblank --{field.replace('_', '-')}")
    if status == "reconciled":
        sha = candidate.get("produced_sha")
        if not isinstance(sha, str) or not sha.strip():
            die("reconciled requires a nonblank --produced-sha")
        return

    branch = candidate["branch"].strip()
    for other in rows:
        if other is previous or other.get("status") not in ACTIVE:
            continue
        owner_branch = other.get("branch")
        if isinstance(owner_branch, str) and owner_branch.strip() == branch:
            die(f"branch '{branch}' is already owned by chip '{other.get('id')}'")


def validate_registry_rows(rows):
    """Validate every row in registry.jsonl for schema, lifecycle, and uniqueness."""
    seen_ids = set()
    active_branches = {}
    for row in rows:
        chip_id = validate_id(row.get("id"))
        if chip_id in seen_ids:
            die(f"duplicate chip id '{chip_id}' in registry.jsonl")
        seen_ids.add(chip_id)
        validate_date(row.get("agreed"))
        status = row.get("status")
        if status not in STATUSES:
            die(
                f"chip '{chip_id}' has invalid status '{status}'; "
                f"must be one of: {', '.join(STATUSES)}"
            )
        if status == "proposed":
            continue
        for field in ("branch", "await_plan"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                die(f"chip '{chip_id}' ({status}) requires a nonblank {field}")
        if status == "reconciled":
            sha = row.get("produced_sha")
            if not isinstance(sha, str) or not sha.strip():
                die(f"chip '{chip_id}' (reconciled) requires a nonblank produced_sha")
            continue
        branch = row["branch"].strip()
        if branch in active_branches:
            die(
                f"branch '{branch}' is owned by multiple active chips: "
                f"'{active_branches[branch]}' and '{chip_id}'"
            )
        active_branches[branch] = chip_id


def cmd_check(_args):
    rows = load_rows()
    validate_registry_rows(rows)
    expected_md = render_md(rows)
    try:
        with open(MD_PATH, "r", encoding="utf-8") as f:
            actual_md = f.read()
    except FileNotFoundError:
        die("registry.md is missing; run 'python chip.py sync' to regenerate it")
    if actual_md != expected_md:
        die("registry.md is out of sync with registry.jsonl; run 'python chip.py sync' to rebuild it")
    print(f"registry ok ({len(rows)} chips, registry.md in sync)")


@registry_lock()
def cmd_sync(_args):
    rows = load_rows()
    write_markdown(rows)
    print(f"synced registry.md ({len(rows)} chips)")


@registry_lock()
def cmd_add(args):
    chip_id = validate_id(args.id)
    agreed = datetime.now(tz=timezone.utc).date().isoformat() if args.agreed is None else validate_date(args.agreed)
    rows = load_rows()
    if any(r.get("id") == chip_id for r in rows):
        die(f"chip id '{chip_id}' already exists; use 'update' instead")
    status = "proposed" if args.status is None else args.status
    row = {
        "id": chip_id,
        "agreed": agreed,
        "intent": args.intent or "",
        "branch": args.branch or "",
        "base_sha": args.base_sha or "",
        "produced_sha": args.produced_sha or "",
        "status": status,
        "await_plan": args.await_plan or "",
    }
    validate_lifecycle(rows, row)
    rows.append(row)
    write_rows(rows)
    print(f"added chip '{row['id']}' (status={status})")


@registry_lock()
def cmd_update(args):
    rows = load_rows()
    target = next((r for r in rows if r.get("id") == args.id), None)
    if target is None:
        die(f"no chip with id '{args.id}'")
    updates = {
        "agreed": args.agreed,
        "intent": args.intent,
        "branch": args.branch,
        "base_sha": args.base_sha,
        "produced_sha": args.produced_sha,
        "status": args.status,
        "await_plan": args.await_plan,
    }
    changed = {key: value for key, value in updates.items() if value is not None}
    if not changed:
        die("nothing to update; pass at least one field flag (e.g. --status)")
    if "agreed" in changed:
        validate_date(changed["agreed"])
    # Metadata-only edits must remain possible on sparse legacy records.
    if changed.keys() & {"status", "branch", "await_plan", "produced_sha"}:
        candidate = dict(target, **changed)
        if "status" not in changed and not candidate.get("status"):
            candidate["status"] = "proposed"
        validate_lifecycle(rows, candidate, target)
    target.update(changed)
    write_rows(rows)
    print(f"updated chip '{args.id}': {', '.join(changed)}")


def _add_field_flags(parser, include_status_default=False):
    parser.add_argument("--agreed", help="date agreed, YYYY-MM-DD (default: today, on add)")
    parser.add_argument("--intent", help="one-line description of the chip's task")
    parser.add_argument("--branch", help="the branch/worktree this chip OWNS")
    parser.add_argument("--base-sha", dest="base_sha", help="SHA the chip branched from")
    parser.add_argument("--produced-sha", dest="produced_sha", help="SHA the chip produced")
    status_help = "lifecycle status: " + " -> ".join(STATUSES)
    if include_status_default:
        status_help += " (default: proposed)"
    parser.add_argument("--status", help=status_help)
    parser.add_argument("--await-plan", dest="await_plan", help="how/when its result is awaited & reconciled")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="chip.py",
        description="Registry helper for studio background-task chips.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="append a new chip row")
    p_add.add_argument("--id", required=True, help="unique chip id, e.g. chip-ab12-short-slug")
    _add_field_flags(p_add, include_status_default=True)
    p_add.set_defaults(func=cmd_add)

    p_update = sub.add_parser("update", help="update fields on an existing chip")
    p_update.add_argument("id", help="id of the chip to update")
    _add_field_flags(p_update)
    p_update.set_defaults(func=cmd_update)

    p_list = sub.add_parser("list", help="print the registry as a table")
    p_list.set_defaults(func=cmd_list)

    p_check = sub.add_parser(
        "check", help="validate registry.jsonl and verify registry.md is in sync"
    )
    p_check.set_defaults(func=cmd_check)

    p_sync = sub.add_parser("sync", help="rebuild registry.md from registry.jsonl")
    p_sync.set_defaults(func=cmd_sync)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
