# chips: how it works

Mapped at 2027-01-01 from commit a0fdb1f by Atlas 1.28.0.

## What this is

2 parts, mostly Python (2 files). Work enters through 2 doors; the busiest is Atlas, which reaches 1 part.

## What changed since 2027-01-01 (cd1a0d5)

- registry.jsonl is now also read by test_chip.py.
- registry.md is now read by test_chip.py.
- 2 files changed content, across 1 part.

## What comes in

1. **Atlas.** On a pull request to main except when only **/*.md changes; on a push to main except when only **/*.md changes; or by hand. Runs test_chip.py.
2. **OpenSSF Scorecard.** On a `branch_protection_rule` event; on a schedule (`19 8 * * 4`), Thursday at 08:19 UTC; or by hand. Runs no file this map can see.

## What happens through Atlas

1. The workflow runs test_chip.py in the repository root.

## Who reads the results

Atlas writes nothing this map can see.

## The other doors

**OpenSSF Scorecard** runs no file this map can see and uploads a SARIF report to code scanning.

## What breaks what

No part is imported by another part, and no part sits on the path of two doors.

## What tends to change together

No two source files changed together often enough to name.

Window: 180 days; a pair counts from 3 shared commits, since the window holds fewer than 30 qualifying commits.

## What no test touches

Every code part is imported by at least one test.

## Written but never read

Every written place has a reader.

## Helpers that look duplicated

No two parts export a helper that looks alike.

## Generated, never hand-edited

- **registry.jsonl** has a block written by chip.py.
- **registry.md** is written by chip.py.

## Hand-authored

People write .github/. Nothing in this repository writes to them.

## Where to start

Atlas reaches the repository root (1 file), but no file it runs leads on into code this map can follow, so there is no path of files to read in order.

## What this map cannot see

- Statistics confidence is low: fewer than 30 qualifying commits in the window, and fewer than 25 source files reach 10 revisions.

Regenerate with `npx --yes @dogfood-lab/atlas map`.
