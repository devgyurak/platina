# Agentic development workflow

Translations: [Korean](workflow-KO.md)

This repository is built to be developed by coding agents (Claude Code, Codex and Pi, all
supported equally) with a human maintainer approving decisions. This document explains how the
pieces fit together.

## 1. One source, three agents

```
.agents/                      canonical, tool-neutral (edit here)
├── rules/*.md                path-scoped rules
├── agents/*.md               sub-agent definitions
└── skills/*/SKILL.md         workflows (Agent Skills standard)
        │
        │  make agents-sync  (tools/agentsync.py; CI fails on drift)
        ▼
.claude/rules, .claude/agents, .claude/skills      Claude Code
.codex/agents/*.toml                               Codex   (skills read from .agents/skills)
.pi/agents/*.md                                    Pi      (skills read from .agents/skills)
AGENTS.md index block                              Codex, Pi (and Claude via CLAUDE.md)
```

| Capability | Claude Code | Codex | Pi |
|---|---|---|---|
| Project instructions | `CLAUDE.md` -> `@AGENTS.md` | `AGENTS.md` | `AGENTS.md` |
| Rules | `.claude/rules/` (auto, path-scoped) | rules index in `AGENTS.md` | rules index in `AGENTS.md` |
| Skills | `.claude/skills/` | `.agents/skills/` | `.agents/skills/` |
| Sub-agents | `.claude/agents/` (Agent tool) | `.codex/agents/*.toml` (agent roles) | `.pi/agents/` via `.pi/extensions/subagent` (`agentScope: "project"`) |
| Edit hook | `.claude/settings.json` | `.codex/hooks.json` | `.pi/extensions/platina-guard.ts` |

All three edit hooks call the same script, `tools/hooks/agent_hook.py`:
- **pre**: blocks edits to generated files (edit `.agents/` instead);
- **post**: runs `tools/guards` and `ruff check` on the edited files and feeds violations back
  to the agent immediately.

## 2. The feature loop

Every change follows the `feature-loop` skill:

```
 frame ──► open facts ──► design check ──► red tests ──► implement ──► refactor
 (issue,    (run-spike,     (architect;      (test-writer)  (hook feedback
  design     pg-researcher,  ADR if needed)                  on every edit)
  section)   type-reviewer)                                         │
                                                                    │
   close ◄──────────────── review-change ◄──────────────────────────┘
 (docs-sync: design + KO,  (arch-guardian + code-reviewer + test-reviewer
  architecture, CHANGELOG)  + type-reviewer, in parallel)
```

Gates: guards clean -> tests red for the right reason -> `make check` (+ `make test-int` when the
database is involved) green -> no open BLOCKER/MAJOR review findings -> `make check-all`.

**Facts before code.** The design leaves open questions that only experiments answer (design
section 9: the type surface under pyright and mypy, SSI false conflicts, the Alembic round trip,
ten use cases on paper). The `run-spike` skill turns each into throwaway code under `spikes/` and
a durable write-up under `docs/spikes/`, then ticks the design checklist and, if the verdict
changes a decision, edits the design or writes an ADR.

Docs move with the code: the `docs-sync` rule maps every kind of change to the documents that
must be updated in the same change, and `arch-guardian` reports misses as MAJOR findings.

Work is tracked on GitHub: one milestone per phase (`Phase 0 - Experiments`, `Phase 1a - Core execution path`, `Phase 1b - Events, queries and tooling`, `Phase 2 - Event pipeline`, `Later`; the
phases are those of design section 9.6, decided in issue #6), one issue per roadmap item with its
design sections, scope checklist and dependencies, labels for type (`feature`, `spike`, `test`,
`ci`, `documentation`), area (`area:*`) and process (`needs-decision`, `blocked`). PRs close
their issue with `Closes #N`.

Humans decide: accepting ADRs, changing guards/rules, the phase scope (design section 9.6),
releases.

**ADRs are lightweight.** One is written only for an expensive-to-reverse decision the design
document does not already settle. It is short (context, decision, consequences, alternatives) and
it is accepted when the maintainer reads it and is convinced - no mandatory reviewer verdict, no
amendment ceremony. Agents write `Proposed`; only the maintainer's word makes it `Accepted`.
Details: the `docs-and-adr` rule and the `write-adr` skill.

Branches: work happens on `<prefix>/<kebab-summary>` branches cut from `develop` and is PR'd
into `develop`; `main` only receives release merges. GitHub rulesets enforce it: merging into
`develop` needs the code owner's (@devgyurak) approval, which the maintainer may bypass from the
PR; nobody can push to `main`, which only accepts PRs from `develop` (`branch-policy.yml`) with
the CI `check` and free-threaded jobs green. Releases
are tags on `main`: pushing `vX.Y.ZrcN` publishes a release candidate to TestPyPI, `vX.Y.Z` a
release to PyPI with a GitHub Release from its `CHANGELOG.md` section (`release.yml`, the version
comes from the tag; any other `v*` tag fails). CI (`ci.yml`) runs on every pull request and on pushes to `develop`
and `main`: `make check` on 3.14.1 (the lowest supported release, [ADR-0015](adr/0015-python-3-14-1-floor.md)) and 3.15, the unit tests on free-threaded 3.14t
(`make test-unit-ft`), the integration tests and the installed wheel (`make test-wheel`). Commit/PR titles use one prefix: `ADD:` `FIX:` `REF:` `DEL:` `DOCS:` `UPT:` (the
`commit` skill).

## 3. Sub-agents

| Agent | Access | Role in the loop |
|---|---|---|
| `architect` | read-only | design check, spike verdicts, ADR drafts |
| `pg-researcher` | review | PostgreSQL / psycopg facts, by documentation and experiment |
| `test-writer` | write | red phase: failing tests from the spec |
| `arch-guardian` | review | architecture and invariant review of the diff, docs drift |
| `code-reviewer` | review | correctness review (engine, transactions, SSI, cancellation) |
| `test-reviewer` | review | test rules and adequacy |
| `type-reviewer` | review | public type surface under pyright and mypy |
| `translator` | write | keeps `-XX` translations in sync |

`review` agents may run commands (tests, type checkers, database experiments) but never edit
repository files.

## 4. Mechanical enforcement

| Layer | Tool | When |
|---|---|---|
| Format, lint | ruff | edit hook, `make lint`, pre-commit, CI |
| Types | pyright (strict on `src`) + mypy `--strict` | `make typecheck`, CI |
| Public type surface | `tools/typetests.py` (`tests/typing/pass_*`, `fail_*` with `# expect-error[<pyright rule>, <mypy code>]`, under both checkers) | `make test-types`, CI |
| Layers | import-linter (`exhaustive`: every package placed) | `make guard`, pre-commit, CI |
| Zones (A101-A106: `core`/`sql` import only an allowlist of standard-library modules, no `async`, no clock or random-ID calls even through aliases; psycopg only in `drivers.psycopg`; SQLAlchemy/Alembic only in `migrate`; anyio, not asyncio, in the shell) | `tools/guards` | edit hook, `make guard`, pre-commit, CI |
| Test rules: GWT, zero control flow (T1xx-T3xx) | `tools/guards` | same |
| Language: English + translations, stale in either direction (L1xx/L2xx) | `tools/guards` | same |
| No push to `main` / `develop` | `tools/hooks/pre_push.py` (git pre-push, `make hooks-install`) | every push from a clone with the hooks installed |
| Generated sync modules (`sync_.py` of the runners and the psycopg driver) out of date | `tools/syncgen.py --check` | `make sync-check`, pre-commit, CI |
| Agent config drift | `tools/agentsync.py --check` | `make agents-check`, pre-commit, CI |
| Database semantics | pytest on real PostgreSQL | `make test-int`, CI |
| The package a user installs | `tools/wheel_check.py`: the wheel alone runs `examples/quickstart.py` | `make test-wheel`, CI |
| Thread safety on free-threaded CPython: unit tests on 3.14t, each on 8 threads (pytest-run-parallel), failing when the GIL is on before or after the run, a test ran on one thread without `thread_unsafe(reason=...)`, a warning was recorded, ADR-0002's counter test did not pass, or an unsafe `n += 1` control counter showed no race | `tools/freethreaded.py` | `make test-unit-ft`, CI |
| Branch flow | GitHub rulesets + `branch-policy.yml` + `CODEOWNERS` | every push / PR to `develop` and `main` |
| Release matches its tag: `vX.Y.Z` / `vX.Y.ZrcN` only, a final release's `CHANGELOG.md` section present (`tools/release.py`); the tagged commit on `main`, the built version equal to the tag (workflow steps) | `release.yml` | every pushed `v*` tag |

Guards have no inline suppressions. Fix code, not guards; changing a guard needs the maintainer.

## 5. Test rules in one paragraph

Every test has `# given` / `# when` / `# then` markers and contains no `for`, `while`, `if`,
`try`, `match`, comprehensions or conditional expressions. Variation comes from
`pytest.mark.parametrize` or Hypothesis, and helper logic lives in `tests/support/` (or in `tools/`
when a tool also uses it; `tools/` never imports `tests/`). The core is
tested without a database (laws, engine replay with a fault at every yield point, compiler
snapshots); database semantics only against real PostgreSQL, never an in-memory fake; the public
type surface under both pyright and mypy.

## 6. Languages

English is the source language for code, comments, docs and agent files. Human-facing documents
listed in `docs/i18n.toml` ship translations named `<stem>-<LANG>.md` (e.g. `README-KO.md`,
`docs/design/design-KO.md`). Each translation pins the English revision it came from, so the
guard flags it as stale when the English text changes.

## 7. Day-to-day commands

```bash
make hooks-install                # once per clone: pre-commit checks + pre-push guard
make check                        # start of a session (no database needed)
make db-up && make test-int       # when PostgreSQL is involved
make db-up-durable                # spikes that measure rates, throughput or latency
make test-types                   # after touching public signatures
make test-unit-ft                 # unit tests on free-threaded 3.14t (own .venv-ft)
make agents-sync                  # after editing .agents/
uv run python -m tools.guards --changed
```

## 8. GitHub setup (maintainer, one-time)

**Current state (2026-11-26):** done, except the release setup at the end of this section (#44).
`develop` is the default branch, both rulesets are active,
and the milestones, labels and roadmap issues (#1-#105; #47, #53, #56, #62, #66, #67, #68, #69, #75, #77, #78, #80, #81, #82, #84, #85, #86, #87, #90, #93, #96, #97, #98, #99, #100, #101, #102, #104 and #105 are pull requests) exist. The local pre-push hook
(`make hooks-install`) stays as a second line of defence. Agents change GitHub settings,
milestones and labels only when the maintainer asks.

- [x] First commit on `main`, then create `develop` from it; make `develop` the default branch.
- [x] Ruleset `develop`: pull request required, 1 approval from the code owner
      (`.github/CODEOWNERS`), stale approvals dismissed, squash or merge commit, repository
      admins may bypass through the PR, no force push, no deletion.
- [x] Ruleset `main`: pull request required, merge commit only, no bypass, required status checks
      "main accepts PRs from develop only" (`.github/workflows/branch-policy.yml`) and
      "lint, types, guards, unit, type tests (py3.14)" / "(py3.15)" and "unit tests, free-threaded (py3.14t)" (`ci.yml`), no force push,
      no deletion. A renamed CI job must be renamed in the ruleset too.
- [x] Milestones: `Phase 0 - Experiments`, `Phase 1a - Core execution path`, `Phase 1b - Events, queries and tooling`, `Phase 2 - Event pipeline`, `Later` (Phase 1 split by #6 on 2026-11-26).
- [x] Labels: `feature`, `spike`, `test`, `ci`, `documentation`, `needs-decision`, `blocked`,
      `area:core`, `area:sql`, `area:app`, `area:runners`, `area:drivers`, `area:outbox`,
      `area:migrate`, `area:codegen`, `area:testing`, `area:integrations`, `area:cli`,
      `area:tooling`.
- [x] Roadmap issues #1-#105: the design section 9 experiments, then every package and feature of
      design sections 3-11 with dependencies (#1 tracks this setup; #48-#52, #54 and #55 come from
      spike 0001, #57-#61 from spike 0002, #63 from spike 0004, #64-#65 from spike 0003, #70-#74 from the
      Phase 1 scope decision #6, #76 from spike 0006, #79 tracks spike 0007, #83 comes from ADR-0011, #88 and #89 from the #9 decisions, #92 from the review of #9's field descriptors, #94 from re-cutting #12's scope, #95 from #93's CI failure; #47, #53, #56, #62, #66,
      #67, #68, #69, #75, #77, #78, #80, #81, #82, #84, #85, #86, #87, #90, #93, #96, #97, #98, #99, #100, #101, #102, #104 and #105 are pull requests).
- [x] Decide ADR-0001 (assembly package and seal) and ADR-0002 (new IDs from an injected
      source) before the first implementation - both accepted.

**Releases (#44): the workflow exists, the accounts and publishers do not yet.**
`.github/workflows/release.yml` runs on every pushed `v*` tag. Its build job checks the tag with
`tools/release.py` (only `vX.Y.Z` and `vX.Y.ZrcN`), checks that the tagged commit is on `main`
(release candidates too), writes the tag's version with `uv version --frozen` (the
`pyproject.toml` `version` stays a placeholder, `uv.lock` is untouched), runs `uv build`, installs
the wheel and the sdist into empty environments and compares `importlib.metadata.version` with
the tag; each also has to run `platina internal-schema print`, next to `psycopg[binary]`. Then `vX.Y.ZrcN` is published to TestPyPI (environment `testpypi`) and `vX.Y.Z` to PyPI
(environment `pypi`) by trusted publishing with PEP 740 attestations (`astral-sh/attest-action`,
because `uv publish` uploads attestations but does not create them); only the publish jobs get
`id-token: write`. A final tag then gets a GitHub Release with the `## [X.Y.Z]` section of
`CHANGELOG.md` and the distributions attached; release candidates get none.

A tag push runs `release.yml` as it is in the tagged commit, so a tag on an unreviewed commit
could carry a workflow without the checks; the trusted publisher only sees the repository, the
workflow file name and the environment. The GitHub settings below are therefore what keeps such a
commit off the indexes, and all of them are required:

- [ ] GitHub environments `testpypi` and `pypi` (Settings -> Environments), each with the
      deployment rule "selected tags" `v*` (no branches); `pypi` also with the maintainer as
      required reviewer.
- [ ] Tag ruleset for `v*`: creation, update and deletion restricted to the maintainer (bypass
      list), no force update.
- [ ] TestPyPI and PyPI: add a (pending) trusted publisher for project `platina` with the
      repository owner and name as they are **at that moment**, workflow `release.yml` and the
      environment `testpypi` / `pypi`. The publisher is bound to the owner/repository, the
      workflow file name and the environment: after a transfer to another owner (the planned
      `platina-orm` organization), a rename of the repository or of `release.yml`, or a renamed
      environment, register a new publisher on both indexes and remove the old one - until then
      publishing fails with an OIDC claim mismatch. The workflow itself names no owner or
      repository.
- [ ] First run: after a `develop` -> `main` merge, push `v0.0.1rc1` on `main`; done when it is on
      TestPyPI (closes #44's "Done when"; #30 then releases `0.0.1` to PyPI).

Release procedure (maintainer): a release candidate needs no file change - tag the `main` commit
`vX.Y.ZrcN`. For a final release, on a branch into `develop`, rename `## [Unreleased]` in
`CHANGELOG.md` to `## [X.Y.Z] - YYYY-MM-DD` and add a new empty `## [Unreleased]` above it, merge
`develop` into `main`, then tag that `main` commit `vX.Y.Z`. The build fails without that section,
before anything is published. Push one tag at a time (`git push origin vX.Y.Z`): GitHub starts
no workflow when more than three tags are pushed at once. A version can be uploaded only once to each index: a failed
publish job is re-run from the Actions page ("Re-run failed jobs" keeps the built artifacts, and
`--check-url` skips files already on the index); a broken release gets a new version.

When an item is done, update this section (and the KO translation) in the same change.
