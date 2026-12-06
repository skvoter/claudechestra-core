# Plan 008 — Markdown-folder KnowledgeBase

## Summary

Add `MarkdownKnowledgeBase(vault)`, the Phase 1 default `KnowledgeBase` over the vault's `KB/` folder. It has three operations. `search` is a case-insensitive term search, with title matches ranked before body matches and at most 20 results. `read` and `write` take paths relative to `KB/` and refuse anything that resolves outside `KB/`, including `..`, absolute paths and symlinks. `write` is atomic and records what it wrote in `touched_paths()`, so the composition root (task 017) can commit those paths through `VaultSync`. Plain markdown only, no Obsidian features. No new dependencies.

Work happens in a separate worktree branched from `origin/develop` (001–006 merged), because tasks 007, 009, 012 and 013 are being implemented in parallel.

## Steps

1. **Conformance and layout, tests first**: `tests/vault/test_kb.py` with a `kb_vault` fixture built on `tmp_path`. The fixture creates real files: `KB/audio/mastering.md`, `KB/audio/loudness.md`, `KB/personal/ideas.md`, a note with no H1, a dot-folder `KB/.obsidian/x.md`, and `Agent/Tasks/x.md` outside `KB/`. First test: `kb: KnowledgeBase = MarkdownKnowledgeBase(vault)` type-checks (mypy) and an empty or missing `KB/` searches to `[]`.
2. **Path resolution, tests first**: one private helper `_resolve(path) -> Path` that every public method uses. Tests: `read("../Agent/Tasks/x.md")`, `read("/etc/passwd")`, `read("audio/../../Agent/Tasks/x.md")` and `read("")` raise `KBPathError`. A symlink `KB/escape.md -> ../Agent/Tasks/x.md` and a symlinked folder `KB/linkdir -> ../Agent` both raise on read and on write. A symlink that stays inside `KB/` is allowed. `write` to a non-`.md` path is refused.
3. **`read`, tests first**: returns UTF-8 text unchanged (CRLF kept). A missing note raises `FileNotFoundError`.
4. **`write`, tests first**: creates parent folders, overwrites an existing note, and leaves no temp files behind. Atomicity: writing text that can't be encoded (a lone surrogate `"\ud800"`) raises, the original file stays byte-for-byte unchanged and no temp file remains. A real failure, no mock. `touched_paths()` returns sorted, de-duplicated vault-relative paths (`"KB/audio/new.md"`) in the form `VaultSync.commit` takes. A refused write records nothing.
5. **`search`, tests first**:
   - finds a note by a title term and by a body term, case-insensitively;
   - title matches come before body-only matches; within a tier, results are ordered by path;
   - several terms are ANDed across title + body;
   - `scope="audio"` limits results to `KB/audio/`; a scope that escapes `KB/` raises `KBPathError`; a missing scope returns `[]`;
   - returns at most 20 results (25 matching notes in the fixture);
   - skips dot-folders/files and non-`.md` files, and skips symlinks that point outside `KB/` instead of raising;
   - an empty or whitespace query returns `[]`;
   - `NoteRef.path` is relative to `KB/` (POSIX), so it round-trips into `read`; `NoteRef.title` is the first `# ` heading after optional frontmatter, or else the file stem.
6. `make check`, coverage for `vault/kb.py` (target 100%), commits, push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/vault/kb.py`
  - `class KBPathError(ValueError)`: a path is outside `KB/`, absolute, empty, or (for writes) not `.md`.
  - `class MarkdownKnowledgeBase`:
    - `__init__(self, vault: Path, *, max_results: int = 20)`: root = `vault / "KB"`; the root's resolved path is computed on each call, so a `KB/` created later works.
    - `search(self, query: str, scope: str | None = None) -> list[NoteRef]`
    - `read(self, path: str) -> str`
    - `write(self, path: str, text: str) -> None`: `mkdir(parents=True)`, then `tempfile.NamedTemporaryFile(dir=target.parent, delete=False)`, write UTF-8 with `newline=""`, `flush` + `fsync`, `os.replace`; the temp file is unlinked on any error.
    - `touched_paths(self) -> list[str]`
  - Pure helpers (no I/O): `_title(text, stem) -> str` and `_rank(terms, title, body) -> int | None` (0 = title, 1 = body, `None` = no match).
- `tests/vault/test_kb.py`

Changed: none. The `KnowledgeBase` protocol and `NoteRef` already exist (task 002).

## Path rule (core of the safety part)

`_resolve(path)`:
1. Reject an empty path, an absolute path (`PurePosixPath(path).is_absolute()`) and a path starting with `~`.
2. `target = (kb_root / path).resolve(strict=False)` and `root = kb_root.resolve(strict=False)`.
3. Require `target.is_relative_to(root)` and `target != root`.

Resolving handles `..` and every symlink in the chain, including symlinked folders. `write` writes to the resolved target, so a symlink inside `KB/` pointing inside `KB/` writes through to its target, and `touched_paths` records the resolved path relative to the vault. Symlink loops (`RuntimeError`/`OSError` from `resolve`) become `KBPathError`.

## Tests first (summary)

All in `tests/vault/test_kb.py`, using real files under `tmp_path` and real symlinks (`Path.symlink_to`). No mocks, no markers (no system tools needed). The test list is the one in Steps 1–5.

## Spec updates

Specs live in the workspace (`claudechestra/specs/`, outside this repo), so these edits are made there, not in the PR:
- `specs/core.md`, below the protocols: "`KnowledgeBase` paths are relative to `KB/` (`NoteRef.path` too); the default implementation refuses anything resolving outside `KB/`, symlinks included. Search is case-insensitive AND-of-terms, title matches first, max 20." This applies only if the [Guess]es below are accepted.

## Risks and [Guess]es

- [Guess] Max 20 search results (from the task); configurable via the `max_results` constructor arg, not via config.
- [Guess] Multi-term queries are AND across title + body. A note is a "title match" if every term is in the title; otherwise it's a body match if every term is in title + body.
- [Guess] Title = first `# ` H1 after optional frontmatter, else the file stem. Frontmatter `title:` is not read (no YAML parse; KISS).
- [Guess] `write` accepts only `.md` paths; `read` accepts any file under `KB/`.
- [Guess] Search skips dot-folders and dot-files (e.g. `.obsidian/`, `.trash/`).
- [Guess] An empty or whitespace query returns `[]` rather than raising.
- [Guess] `touched_paths()` is cumulative and non-draining (one KB instance per run, or the caller tracks what it committed). See the open questions.
- Risk: TOCTOU between the resolve check and the write (someone swaps in a symlink in between). This is acceptable for Phase 1: the only writers are the owner and this process. Noted in a code comment.
- Risk: search reads every `.md` under `KB/` on each call. Fine at Phase 1 vault sizes; smarter search is the Obsidian module's job.
- Risk: parallel tasks. 009 (`PathJail`) also does resolve-and-contain checks. This plan does not share code with it yet: there are only two users, and 009 isn't merged. Rule of three: extract a helper if a third appears.

## Open questions

1. Write scoping (from the task): should skills write anywhere in `KB/`, or only under `KB/<module id>/`? The recommendation is the latter, enforced in task 010 by giving `SkillContext` a write-scoped view. This task keeps the class writing anywhere in `KB/`. Agree?
2. Should `touched_paths()` drain (return and clear) so that the composition root can commit after each run with a shared instance? Or should there be one KB instance per run? The non-draining version is planned.
3. Is the `.md`-only rule for `write` acceptable, or should skills be able to write attachments (e.g. `.png`) into `KB/`?
