# Companion OpenSpec schema

The methodology in [SKILL.md](../SKILL.md) works on its own. A project that already uses
[OpenSpec](https://github.com/Fission-AI/OpenSpec) can install the matching schema on top of it to drive the OpenSpec change
lifecycle, with an artifact chain that mirrors the methodology: proposal, then test spec, then tasks template, then run.

The schema also scaffolds the `e2e/` tree and its four README files on first use, which is the manual step described
under Directory layout in [spec-format.md](spec-format.md#directory-layout).

---

### Install from the consumer project root

The schema sits at `openspec/schemas/e2e-runbooks/` in the schema repository, the same path it takes in the project,
so a fetch and a checkout of that one folder install it. The three commands below are the same in PowerShell and a Unix
shell, and the same sequence installs and upgrades. Remove the installed schema folder first, so a file upstream has since
deleted does not stay behind. On a first install it does nothing.

```bash
git rm -r -q --ignore-unmatch -- openspec/schemas/e2e-runbooks
```

Fetch the schema repository. Leave out `--depth`, because a shallow fetch inside the consumer's own repository writes
`.git/shallow` and marks that whole repository as shallow.

```bash
git fetch https://github.com/Lukk17/openspec-schemas master
```

Write only the schema folder into the working tree.

```bash
git checkout FETCH_HEAD -- openspec/schemas/e2e-runbooks
```

The files land in the working tree and staged, and a file upstream removed shows as staged for deletion, so review
them with `git diff --staged` before committing. Run the three commands again to upgrade.

---

### Select the schema

This section is for OpenSpec 2.x, installed once per machine with `openspec init --tools claude,opencode --scope global`.
That writes the `openspec` skills to `~/.agents/skills`, called as `/openspec-propose` and the like, or `$openspec-propose`
on Codex. The default set has no skill for the new workflow until `openspec config profile` adds it, so start a
change from the command line.

Either pass it per change, or make it the default. Per change:

```bash
openspec new change "<id>" --schema e2e-runbooks
```

As the project default, set this key in `openspec/config.yaml`. The key is `schema`. OpenSpec ignores the old
`default_schema` key with no warning and falls back to the `spec-driven` schema.

```yaml
schema: e2e-runbooks
```

---

### What the schema adds

| Without the schema | With the schema |
| --- | --- |
| Scaffold the `e2e/` tree and its four READMEs by hand | Created on first use, with canonical README text |
| Create the spec, template and run file by hand from the section list | Generated from the artifact chain, sections pre-filled |
| Track sweeps by convention | Tracked as OpenSpec changes with the usual lifecycle commands |

Nothing in the skill depends on the schema. It is a lifecycle wrapper over the same three-file triple, for projects
already invested in OpenSpec.
