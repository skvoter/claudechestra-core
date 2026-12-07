# 027 — Refuse multi-call binaries in the command helper

## Context

The command helper (`src/claudechestra/runner/commands.py`, `CommandHelper._check`) refuses tools by name. It checks the requested name and the name of the executable's real path against `DENYLIST` (`sudo su doas rm mv dd curl wget ssh scp`, shells and launchers), case-insensitively. Spec: `../claudechestra-develop/specs/safety.md`, the "Audit" bullet ("It refuses … matched case-insensitively on the name and its real path").

Found on 2026-12-08 while moving CI to `ubuntu-latest` (core PR #29). Ubuntu 26.04 ships the Rust coreutils as **one multi-call binary**: `/usr/bin/rm` is a symlink whose real path is named `coreutils`. BusyBox and toybox work the same way. A multi-call binary picks the utility from `argv[0]`, or from its first argument when it is called by its own name:

```
coreutils rm <file>      # uutils
busybox rm <file>
toybox rm <file>
```

So a skill calling `run("coreutils", ["rm", path], writes=[path])` passes the check: neither `coreutils` nor the real-path name is denylisted. It deletes a file, and the spec says no deletes. The path jail still applies (the path must be declared and inside the output dir or an allowed input folder for reads), which limits the damage, but the denylist's promise is broken.

Exposure today:
- macOS, the only supported host, has none of these binaries by default. Homebrew's `coreutils` and `busybox` formulas can add them to `PATH`.
- Homebrew's GNU coreutils also installs `grm`, `gmv`, … (g-prefixed standalone binaries), which the name check misses too.
- Not exploitable through a plain symlink alias: the helper runs the tool by its path, so a symlink named `harmless` to a multi-call binary gets `argv[0] = …/harmless`, which the binary does not recognise. The existing test `test_symlink_to_denylisted_tool_refused` now uses its own standalone `rm` (PR #29), so it no longer depends on how the OS ships `rm`.

## Reasoning

Options considered:
- **Add the multi-call launchers to `DENYLIST`** (`coreutils`, `busybox`, `toybox`). Both the requested name and the real-path name are checked, so this catches `run("coreutils", …)` and any alias whose real path is one of them. One line plus tests. **Chosen.**
- **Inspect arguments** (refuse `coreutils` only when its first argument is denylisted). More code, and it has to know each binary's dispatch rules. A skill has no business calling these launchers at all. Rejected.
- **Also add the GNU g-prefixed names** (`grm`, `gmv`, `gdd`). They are standalone binaries, so the real-path check does not help. Cheap to add. Included, since `rm`, `mv` and `dd` are already refused.
- **An allowlist of tools per module** (the manifest's `system` tools) would close this class of gap entirely. It is a bigger design change for Phase 2/3 module work. Out of scope; noted as an open question.

## Implementation

Tests first, in `tests/runner/test_commands.py` (no mocks: a fake `which` lambda and small executables written to `tmp_path`, like the existing denylist tests):

1. `test_multicall_launchers_refused`, parametrized over `coreutils`, `busybox`, `toybox`, with `which` pointing at a standalone executable of that name in `tmp_path`. Asserts `CommandRefusedError` with `'<name>' is not allowed`.
2. `test_symlink_to_multicall_launcher_refused`: `tmp_path/bin/coreutils` (a script), with an alias `harmless` symlinked to it. Refused by the real-path name.
3. `test_gnu_prefixed_tools_refused`, parametrized over `grm`, `gmv`, `gdd`.
4. A case-insensitivity check: `BusyBox` is refused.

See them fail, then:
- `DENYLIST`: add `coreutils busybox toybox` (a new comment group: "multi-call binaries: `coreutils rm x` is `rm x`") and `grm gmv gdd` next to `rm mv dd`.
- `../claudechestra-develop/specs/safety.md`: add the new names to the refused list in the "Audit" bullet, in the same PR.

## Acceptance criteria

- The new tests pass; the existing denylist and symlink tests still pass.
- `make check` passes; `commands.py` coverage stays at 100%.
- The spec lists the new names.

## Out of scope

- A per-module tool allowlist (see open questions).
- Interpreters (`python`, `perl`, `ruby`, `node`), `find -delete`, `rsync --remove-source-files` and similar. The denylist is a backstop and the path jail is the main guard; widening the denylist is a separate decision.

## Open questions

- Should Phase 2 replace the name denylist with a per-module allowlist taken from the manifest's `system` tools? Not needed for this task.
