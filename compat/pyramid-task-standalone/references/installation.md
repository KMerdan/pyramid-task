# Install and maintain the standalone skill

One directory holds the whole tool: `<skills>/pyramid-task-standalone`. It needs Python 3.10 or later and no plugin, marketplace, Monitor, Orca or usage hook. Plan commands work offline; model routing still needs the host's own CLI and account.

| Host | `--host` value | Skills directory |
| --- | --- | --- |
| Claude Code | `claude` | `$CLAUDE_CONFIG_DIR/skills`, otherwise `~/.claude/skills` |
| Codex | `codex` | `~/.agents/skills` |

Use `--skills-dir DIR` for any other location. Codex also reads `$CODEX_HOME/skills`; keep one copy there or in `~/.agents/skills`, not both.

## Install

From a Pyramid Task checkout:

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py install --host claude
```

Without a checkout on the target machine, build once and carry the directory over:

```bash
python3 compat/pyramid-task-standalone/scripts/pyramid_skill.py build --output <build-dir>
python3 <build-dir>/pyramid-task-standalone/scripts/pyramid_skill.py install --host codex
```

Copying only `compat/pyramid-task-standalone` gives no runtime; `verify` rejects it. Start a new host session after installing. Call it with `/pyramid-task-standalone` in Claude Code or `$pyramid-task-standalone` in Codex.

## Maintain

Run these from the installed directory or from any checkout or built copy.

```bash
python3 scripts/pyramid_skill.py verify --host <host> --project <project-root>
python3 scripts/pyramid_skill.py install --host <host> --dry-run
python3 scripts/pyramid_skill.py rollback --host <host>
python3 scripts/pyramid_skill.py uninstall --host <host>
```

- `verify` without `--host` or `--skills-dir` checks the directory that contains the script. It reports the runtime version, project format, content digest, source commit and CLI path.
- `install` over an existing copy upgrades or repairs it and keeps the last intact different version. Repeating the same install changes nothing. The next real `install`, `rollback` or `uninstall` completes or undoes an interrupted run; `--dry-run` and `verify` change nothing, and a preview does not include a pending recovery. Until then Claude Code may list a leftover `.pyramid-task-standalone.old` or `.removing` copy.
- `rollback` swaps back to that kept version. Run it again to return; a damaged copy is discarded instead of kept. Verify each project afterwards; an older runtime rejects plan versions it does not support, and you must not downgrade project data to satisfy it.
- `uninstall` removes this skill directory and the kept version only.

The installer refuses a directory it did not create. An installed copy whose `install.json` is missing or damaged counts as one: `install` cannot repair it, so move it away and install again. It also refuses to discard changed or added files inside the skill unless you pass `--force`. It deletes a leftover only when it can account for everything in it. A leftover or `.previous/` it cannot account for stays in place and is named in the error; move it away yourself, because `--force` does not remove it. It never touches project `.pyramid/` directories, saved checkpoints, usage records, other skills, plugins or host settings.

Exit code 0 is success. Exit code 2 prints `error`, with the affected files when there are any.

## With the plugin installed

Both can be installed. Plugin skills are named `pyramid-task:<name>` and win by default; ask for `pyramid-task-standalone` by name to use this copy. Compare the runtime versions before switching an existing project between them.
