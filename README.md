# Garage

Tools I build and test: skills, automations, small utilities, plugins, bots, templates, and bring-your-own-API-key AI tools. MIT licensed.

Full write-ups, install steps, and test logs live at [asyoutosh.com/garage/](https://asyoutosh.com/garage/).

## Structure

Each item lives in its own subfolder under its category, with its own `README.md`, source files, and `tests/` (`TEST-PLAN.md` and `TEST-LOG.md`).

```text
skills/<name>/          # Agent skills
automations/<name>/     # Workflow automations (e.g. n8n)
utilities/<name>/       # Small CLI tools and local scripts
plugins/<name>/         # Editor and tool plugins
bots/<name>/            # Focused bots
templates/<name>/       # Reusable templates
ai-utilities/<name>/    # Tools where you bring your own API key
```

Standalone Mac apps and tools that ship their own signed releases live in separate public MIT repositories and are linked here once released.

## Catalog

- [Skill Receipts](utilities/skill-receipts/): checks whether Claude Code actually served the `model` and `effort` pinned in each skill's `SKILL.md`.

Every item enters this repository only after its test plan passes on a clean run and the dated test log is included.

## Safety & Testing

- Nothing here is destructive by default. Each item's README documents what it reads, writes, or touches — and its limits.
- Every item ships with a test plan and a dated test log from a clean-machine run.

## License

MIT. See [LICENSE](LICENSE).
