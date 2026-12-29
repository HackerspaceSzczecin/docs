---
name: simple-protocol
description: Use when writing the protocol (minutes) of a Hackerspace Szczecin vote or meeting that admits new members ("przyjęcie w poczet członków"), especially from Discord screenshots of a poll or of reactions. Reads the screenshots, drafts the TOML spec, and renders it with bin/make-simple-protocol.
---

# Admission protocol from Discord screenshots

Output: `uchwalone/<date>/README.md`, rendered by `bin/make-simple-protocol`
from `uchwalone/<date>/protokol.toml`, with the screenshots committed in the
same folder as proof. One spec per meeting date; a Discord poll counts as a
meeting of its own. Several candidates admitted on the same date go into one
spec as several `[[candidate]]` tables, one resolution each.

Spec template with comments: `tools/simple-protocol/example.toml`. Read it
first. Its `attendees` is the list of all current members.

The protocol is a starting point, not a build artifact: once generated, the
user may edit README.md by hand. Never re-render with `--force` over a
protocol you did not generate in this session.

## Handles, never display names

People are named by Discord **handle** (username: lowercase, digits, `_`, `.`,
e.g. `noobmaster69`), never by display name (`Aaron`). Handles are unique and
change far less often than display names, but they **can** change: a member
may rename their account, and an older protocol then shows a handle that no
longer exists.

- The **Reactions dialog** and Discord's **poll voter list** show the display
  name in white with the **handle in grey beneath it**. Read handles there.
- Member lists, mentions and message headers show display names only. Do not
  turn those into handles yourself: look the person up in earlier protocols
  (`grep -rn "<fragment>" uchwalone/`) or ask the user.
- The tool warns when something does not look like a handle. Treat that as a
  mistake to fix, not something to explain away.
- **Renamed handles.** A voter whose handle is not in the member list, or a
  member from the list who never shows up, may be the same person under a new
  handle. Do not assume either way: ask the user whether it is a rename or a
  new person. On a confirmed rename, use the **current** handle in the new
  protocol, update `example.toml`, and leave adopted protocols unchanged:
  they record the handle as it was on that day.

## Steps

1. **Read every screenshot** with the Read tool (you see images; no OCR
   needed). Note for each: the motion's text, author and timestamp, each
   option or emoji with its count, and every voter (display name → handle).
2. **Cross-check**: each option's count must equal the voters listed for it.
   If a list is cut off, ask for the rest of it.
3. **Ask the user in one batch for what the screenshots do not show**:
   - the date of the meeting (for a poll: usually the day it closed) and,
     optionally, the time;
   - `place`: in person (address) or Discord, and `voting`: how the vote was
     held, in their words (polls, reactions, a show of hands, something ad hoc);
   - attendees: start from the member list in `example.toml` and confirm who
     was absent (for Discord, voters = attendees; abstaining counts as voting).
     A voter missing from that list means the list is stale or the person
     renamed their handle (see above): ask, don't guess;
   - chair (handle, full name, Przewodniczący/Przewodnicząca, optional role)
     and, if someone else took the minutes, the secretary;
   - for each candidate: `admitted = "przyjęty"` or `"przyjęta"`, and the
     resolution number. Suggest the next free one:
     `grep -h "^## Uchwała nr" uchwalone/*/README.md | sort -t' ' -k4 -n | tail -1`.
     The user decides; numbers are explicit because protocols may be written
     out of date order.
4. **Copy the screenshots** into `uchwalone/<date>/` (they become the listed
   attachments automatically). **Copy** `tools/simple-protocol/example.toml` to
   `uchwalone/<date>/protokol.toml`, delete the absentees and fill in every
   blank (`""`, `resolution = 0`); the tool refuses to render until you do.
   Then **remove the template's comments** and commented-out keys from the
   copy: the explanations live once, in `example.toml`. Keep only comments
   that record something about this meeting, such as how the poll's options
   map onto the votes:
   `# Poll "<question>": Tak 8, Nie 0, Poczekajmy 0 (counted as abstain).`
   Top-level keys (`attachments`, `voting`, ...) must come before the first
   `[table]`; in TOML anything after a table header belongs to that table.
5. **Render**: `bin/make-simple-protocol uchwalone/<date>/protokol.toml --index`.
   It errors (and writes nothing) on: more votes than attendees, za ≤ przeciw
   (rejections are out of scope), a resolution number already used that year,
   a chair or secretary missing from the attendees, unknown keys. Fix the spec
   and run it again.
6. **Update the member list**: add each admitted candidate's handle to
   `attendees` in `tools/simple-protocol/example.toml`.
7. **Lint**: `bin/lint uchwalone/<date>/README.md uchwalone/README.md`.
8. Show the user the protocol, any warnings, and the new index lines. Leave
   committing to them (the spec is committed by default, but that is their
   call).
