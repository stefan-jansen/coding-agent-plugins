# Workflow Plugin

Takes a piece of work from a rough request to a merged PR, with the same steps
on Claude Code and OpenAI Codex, and state on disk so either agent can pick up
where the other stopped.

The canonical sources for the seven shared steps live in
[coding-agent-toolkit](https://github.com/stefan-jansen/coding-agent-toolkit);
this plugin is how Claude Code installs them. Each step's `SKILL.md` is its own
documentation, and this file only says what exists and how the pieces fit.

## The pipeline

```
align ──▶ decompose ──▶ plan-issues ──▶ next-issue ◀──▶ ship
spec.md   plan.md       milestone,      claim issue-<N>, gate, squash-merge
approved  checked       parent, sub-    impl, tests, PR  each issue PR; close
once                    issues, Project with evidence    milestone when done
```

| Step | Kind | Does |
|---|---|---|
| `/align` | skill | Surveys the repo and prior work read-only, decides whether an interview is needed and which structure fits (one issue, a milestone, or a Project), then writes `spec.md`. Give it a brief (`/align @brief.md`) and it only asks what the brief left open. |
| `/decompose` | skill | Decomposes `spec.md` into `plan.md`: numbered issues, each separately verifiable, every acceptance criterion covered. Asks you nothing - the spec is the contract. Validates the file with `check_plan.py`. Not named `plan`: on Claude Code `/plan` is the built-in plan-mode prefix and cannot be claimed by a skill. |
| `/plan-issues` | skill | Creates the milestone with its due date and the spec's objective, one issue per plan entry with blocked-by links, and the Project items, or a single issue for a one-issue plan. Dry-run unless you pass `--apply`. |
| `/next-issue` | skill | Claims the first ready issue by pushing branch `issue-<N>` to the issue's repository, so two sessions never take the same issue, and opens the draft PR after the first change, also when the code lives in another repository. Then implements it with tests and a PR body holding Reuse, Performance and Tests sections. |
| `/ship` | skill | Merges each ready issue PR whose gate passes (the three sections and every test its issue names), then closes the milestone once none of its issues is open. In a public repo it asks once for all ready PRs. |

After you approve the spec, each step runs the next one itself; `next-issue`
and `ship` alternate until the milestone closes. Every step stops to ask only
when a check still fails after two fix attempts, a decision is open that the
spec does not settle, an action needs your confirmation, or a usage limit is
reached.

### Merge guard

`hooks/hooks.json` registers `skills/ship/merge_guard.py` as a PreToolUse hook
on Bash. When a command merges a PR (`gh pr merge`, or a `PUT .../pulls/N/merge`
through `gh api`), the guard runs ship's gate and the PR's status checks and
denies the merge with every reason, in every project where this plugin is
enabled. Commands that only mention a merge pass without a GitHub call. A merge
whose repo or PR number is a shell variable is denied, since the hook cannot
expand it: write them literally.

Nothing invokes `/align` on its own. If you want work to start there by
default, say so in your `AGENTS.md` - and write it as a directive. A rule that
describes the behaviour ("the agent does not reach for this unprompted") reads
as permission not to, and measurably does not fire. State what to invoke, when,
and that it outranks any instruction to start work immediately.

## Session continuity

| Step | Kind | Does |
|---|---|---|
| `/handoff` | skill | Writes `.workspace/transitions/YYYY-MM-DD/HHMMSS.md`: a prose summary plus a bash snapshot of read-only checks, each with an inline `# expect:` value. |
| `/continue` | skill | Replays a transition's snapshot, reports what drifted, surfaces next steps. Never auto-executes. |
| `/delegate` | skill | Coordinates your other Claude Code sessions over `ListAgents` / `SendMessage`. Claude-only; Codex has no cross-session messaging, so there is no prompt mirror for it. |

A prose handoff goes stale silently, because the next session cannot tell
whether what it describes is still true. The `# expect:` values are what make
drift visible.

## Local work-unit commands

These are Claude-only and have no Codex mirror. They track work in
`.workspace/work/` rather than on GitHub, for projects that do not use issues.

| Command | Does |
|---|---|
| `/next` | Executes the next task from a local work unit's plan and updates `state.json`. For issue-tracked work use `/next-issue` instead. |
| `/work` | Lists work units, resumes one, saves a checkpoint, switches between them. |
| `/spike` | Time-boxed exploration on a throwaway branch. Reports findings, then you keep or discard the code. |

## Where state lives

| Path | Contents |
|---|---|
| `AGENTS.md` | Project instructions. Codex and Claude Code both read it natively; older projects also have a one-line `CLAUDE.md` (`@AGENTS.md`). |
| `.workspace/work/<unit>/` | `spec.md`, `plan.md`, and the notes for one piece of work. |
| `.workspace/transitions/` | Session handoffs. |
| `.workspace/memory/` | Facts that survive a `/clear`. |

Both agents read these paths natively, which is what makes swapping hosts
mid-feature work. There is deliberately no "run as the other host" command.

Memory and transitions are relocatable through the `env` block of the project's
`.claude/settings.json` - `CLAUDE_MEMORY_DIR` and `CLAUDE_TRANSITIONS_DIR`, each
absolute or relative to the project root:

```json
{"env": {"CLAUDE_MEMORY_DIR": "memory"}}
```

The hooks that write these directories root them at `$CLAUDE_PROJECT_DIR`, never at
the session's current directory, so a `cd` into a subdirectory does not start a
second `.workspace/` there; `scripts/test_hook_roots.sh` runs every registered hook
from a subdirectory to check it. Relocating either directory without setting its
variable does not work - the hooks recreate the default path.

Work units have no variable: the skills find them by walking up from the current
directory to `.workspace/work/` or `work/`. A repo that *is* the agent workspace can
keep memory and work at the root, since they are curated, hand-edited content;
transitions are machine-written session logs and stay in `.workspace/transitions/`.

## Naming

A plugin's skills are namespaced as `/workflow:align`, `/workflow:ship` and so
on. The bare `/align` also works in Claude Code and is what Codex users type,
so this file uses the bare form throughout.
