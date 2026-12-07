# Garage

Tools I build and test: skills, automations, small utilities, plugins, bots, templates, and bring-your-own-API-key AI tools. MIT licensed.

Full write-ups and install steps live at [asyoutosh.com/garage/](https://asyoutosh.com/garage/).

## Structure

Each item lives in its own subfolder under its category, with its own `README.md`, source files, and `tests/`.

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

- [Skill Receipts](skills/skill-receipts/): checks whether Claude Code actually served the `model` and `effort` pinned in each skill's `SKILL.md`.

## Safety & Testing

- Nothing here is destructive by default. Each item's README documents what it reads, writes, or touches — and its limits.
- Every item has automated tests that run in CI on macOS and Linux, and each release is installed and checked on a clean machine before it goes out.

## License

MIT. See [LICENSE](LICENSE).
