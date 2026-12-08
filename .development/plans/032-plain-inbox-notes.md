# Plan 032: Pick up plain inbox notes without frontmatter

## Summary

An inbox note that has no frontmatter at all is treated as a request. Once the owner has committed it, `poll()` writes it to `Agent/Tasks/<name>.md` with `status: new` and `created` (the pickup time from the store's clock) put in front of the owner's text. It then removes the inbox file and returns the new task in the same poll.

- An uncommitted plain note waits quietly, logged at DEBUG, the same as any other inbox note.
- A blank plain note is ignored.
- A note with broken frontmatter (bad YAML, not closed, invalid fields) still warns and stays in the Inbox, as it does today.

The parsing and editing logic lives in `note.py` as pure functions; `store.py` does the file I/O.

## Steps

1. **Plan commit:** this file.
2. **`note.has_frontmatter`** (`tests/vault/test_note.py`):
   - `test_has_frontmatter` (parametrized). True for `"---\nstatus: new\n---\n"`, for `"﻿---\n..."` and for `"--- \n..."`. False for `"plain text\n"`, for `""` and for `"# Title\n---\n"`.
   - Code: `has_frontmatter(text) -> bool` checks the first line (BOM stripped, trailing whitespace ignored) for `---`. `_frontmatter_bounds` calls it, so both use one check. The existing `no frontmatter` tests keep passing.
3. **`note.add_frontmatter`** (`tests/vault/test_note.py`):
   - `test_add_frontmatter_makes_a_new_task`. `"tell me about yourself\n"` with `created=datetime(2026, 12, 20, 12, 0)`, read back by `parse_note("Agent/Tasks/init.md", …)`, gives `status=new`, the same `created`, body `"tell me about yourself"` and title `"init"`.
   - `test_add_frontmatter_keeps_text_byte_for_byte`. The result is exactly `"---\nstatus: new\ncreated: 2026-12-20T12:00\n---\n" + text`.
   - `test_add_frontmatter_uses_heading_as_title`. With `# Master the beat\n\nDo it.\n`, the title is `"Master the beat"`.
   - `test_add_frontmatter_keeps_crlf`. CRLF input gives a CRLF block.
   - `test_add_frontmatter_drops_bom`.
   - `test_add_frontmatter_drops_seconds`. `12:00:59.5` is written as `12:00`.
   - `test_add_frontmatter_writes_local_wall_time`. An aware UTC datetime is written as `created.astimezone()` formatted `%Y-%m-%dT%H:%M`. The test computes the expected value the same way, so it passes in any time zone.
   - `test_add_frontmatter_refuses_existing_frontmatter` raises `ValueError`.
   - Code: `add_frontmatter(text, *, created) -> str`. A naive `created` is treated as local time (`astimezone()` keeps its wall time).
4. **Store pickup** (`tests/vault/test_store.py`, using the existing `put`/`read`/`NOW` helpers and `always_committed`; no mocks):
   - `test_plain_inbox_note_becomes_new_task` (reproduces the report). `Agent/Inbox/init.md` = `"tell me what skills do you have\n"`. `poll()` returns one task `Agent/Tasks/init.md` with `status=new` and `created == NOW`. The inbox file is gone, `touched_paths() == ["Agent/Inbox/init.md", "Agent/Tasks/init.md"]` and `skipped == []`.
   - `test_plain_inbox_note_text_is_kept`. The file on disk is `add_frontmatter(original, created=NOW)`.
   - `test_plain_inbox_note_clash_gets_suffix`. With `Agent/Tasks/init.md` already present, the note becomes `init-2.md` and the old file is unchanged.
   - `test_uncommitted_plain_inbox_note_waits`. The predicate is false: the note stays, nothing is touched or returned, and `skipped == []`. A later poll with the predicate true picks it up.
   - `test_blank_plain_inbox_note_is_ignored`. `"\n  \n"` stays put, nothing is touched, and `skipped == []`.
   - `test_plain_inbox_note_logs_pickup` (with `caplog`). INFO `inbox note Agent/Inbox/init.md had no frontmatter; picked up as Agent/Tasks/init.md`, and no WARNING.
   - Change `test_corrupt_inbox_note_stays_in_inbox` to parametrize over bad YAML (`"---\nstatus: [\n---\n"`) and unclosed frontmatter (`"---\nstatus: new\n"`). Both stay put and are skipped.
   - The existing test for a non-`new` inbox note staying put already covers that regression. I'll check it does, and add `status: planned` if it doesn't.
   - Code in `poll()`: read the text once. If `not note.has_frontmatter(text)`, go to `_pick_up_plain(rel, text)`: blank → `continue`; not committed → debug log; else write and remove. Otherwise the current parse/`new`/committed path.
   - Refactors, done while green:
     - `_free_target(folder, name) -> str` is pulled out of `_move` (the clash loop), and the new pickup uses it too.
     - `_write` is split into `_atomic_write(path, text)` (temp file + rename + fsync) plus the existing no-op check and touch, so the pickup reuses the atomic write.
     - `_parse_or_skip` gains an optional `text` argument so the store doesn't read the file twice. [Guess: cheaper to keep the double read; I'll pick whichever reads cleaner, with no behaviour difference.]
5. **End to end** (`tests/vault/test_inbox_pickup.py`, real temp git clones):
   - `test_committed_plain_mac_note_is_picked_up_with_frontmatter`. Untracked at first, so it waits. After `owner_commit`, a poll moves it, `sync.commit(touched)` succeeds as `agent`, the working tree is clean, and the committed `Agent/Tasks/a.md` starts with `---\nstatus: new\n`.
   - `test_plain_phone_note_picked_up_on_first_poll`. Pushed from the phone, pulled, and picked up on the first poll.
6. **Docs:** update the module docstring in `store.py` with one sentence about plain inbox notes.
7. **Specs** (companion PR in `claudechestra-develop`, branch `core-032-plain-inbox-notes` from `main`, as for 030/031): in `specs/task-lifecycle.md`:
   - Folder rules: an inbox note with no frontmatter is picked up as a request, with `status: new` and `created` (pickup time) added. Blank ones are ignored. Broken frontmatter stays in the Inbox.
   - Task note format: frontmatter is optional for notes the owner writes in the Inbox, and the template is a convenience.
8. `make check`, coverage for `note.py`/`store.py`, push, then `gh pr create --base develop`. The PR links the spec PR.

## Files touched

```
src/claudechestra/vault/note.py      # + has_frontmatter, add_frontmatter
src/claudechestra/vault/store.py     # poll: plain inbox pickup; _free_target, _atomic_write helpers
tests/vault/test_note.py
tests/vault/test_store.py
tests/vault/test_inbox_pickup.py
../claudechestra-develop/specs/task-lifecycle.md   # separate PR in that repo
```

No new dependencies, no Protocol changes. `MarkdownTaskStore`'s constructor is unchanged, and `MarkdownTaskReader` is untouched.

## Risks and [Guess]es

- **[Guess] `created` format.** `YYYY-MM-DDTHH:MM` in local wall time, with no offset, matching the template. The production clock is aware local time (`daemon._now`), so `astimezone()` is a no-op there.
- **[Guess] Blank plain notes are ignored silently**, not skipped with a warning.
- **Crash between write and remove.** If the process dies after writing `Agent/Tasks/init.md` but before unlinking the inbox note, the next poll picks the note up again as `init-2.md`, a duplicate task. The order is write the new file, then unlink, so a crash can't lose the owner's text; a duplicate is the safer failure. `_move` (rename) doesn't have this window. Not worth a recovery mechanism now; noted in the PR.
- **Commit shape.** The agent's commit deletes `Agent/Inbox/init.md` and adds `Agent/Tasks/init.md` with new content, so git may not record it as a rename. That's fine: the owner's original stays in history.
- **Monitoring.** `MarkdownTaskReader` still lists a waiting (uncommitted) plain note as skipped. This is out of scope per the task.

## Open questions for the reviewer

None blocking. The task's open questions were decided: the planner is unchanged, and `created` is the pickup time.
