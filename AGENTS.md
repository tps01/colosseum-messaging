# AGENTS.md

Baseline expectations for AI agents in this plugin repository.

## Purpose

- This is a first-party Colosseum plugin. Development, packaging, and usage
  follow the same entry-point specification as third-party plugins.
- Depends only on `colosseum-core` as declared in `pyproject.toml` (plugins must
  not depend on each other).
- User import remains `import colosseum as col`; this package registers
  namespaces via `colosseum.plugins`.

## Layout helpers

- `colosseum_messaging/connections.py`: single `_cached_client` factory for
  HTTP/Redis/ZMQ/MQTT/SSH. Do not re-duplicate open/cache blocks per transport.
- `colosseum_messaging/exceptions.py`: `MessagingCapabilityError` for
  Linux-first SSH refusals (no stub catalogs of unsupported commands).
- `colosseum_messaging/ssh/_remote_path.py`, `_file_select.py`:
  shared path/glob helpers for SFTP and SCP. Keep drive-letter support; do not
  invent a second path stack in `scp/`.
- SCP reuses `messaging.ssh` config via `ssh_id`; do not add a separate SCP
  config section.

## Change discipline

Prefer focused, compact changes. Do not commit unless asked. Read the Rules
section below at task start.

One config row uses `[dotted.path]`. Use `[[dotted.path]]` only when the sample
shows multiple rows of that same section. Do not use array-of-tables syntax as
the default for a single instrument, profile, or service.

When a test fails, reproduce the bug before fixing it. Understand why it is
failing before addressing it. Do not adjust tests purely to obtain passing
results. Write the least code that works, and spend the effort to reach that;
it is more effective in the long run. When possible, substantiate claims with
evidence such as plots, tracebacks, or links.

## Footprint

Follow the workspace **Minimizing footprint** section (top-level `AGENTS.md`).
Distill requests before coding. Inventory existing code before adding files;
prefer merge, relocate, or delete over new modules. Keep plugin-only helpers
local (e.g. `_paths.py`, `_cache.py`). Do not expand core for single-plugin
needs. Do not cap static-analysis tool versions (use `>=` only).

## Workflow

When completing changes, increment the package version in `pyproject.toml` using
semantic versioning. Agents cannot increment the major number.

When finishing a development session: `python scripts/cleanup.py --dry-run`,
then
`python scripts/cleanup.py` if the list looks right. See workspace `AGENTS.md`
(**Simulated annealing**, **End-of-development cleanup**).

## Rules

### Approved software licenses

Only the following licenses are allowed:

- Apache License 2.0
- Boost Software License
- BSD 2-Clause License
- BSD 3-Clause License
- CMU/CMD License
- CPL v1.0
- CPOL v1.02
- ISC License
- ICU License 1.8.1
- Microsoft Public License
- MIT License
- Expat License
- MIT-X11 License
- X11 License
- X License
- MIT/X Consortium License
- Historical Permission Notice and Disclaimer (HPND)
- GNU Lesser General Public License (LGPL) - allowed only when used unmodified
  (no source modifications)
- NASA Open Source Agreement 1.3
- Public Domain
- Python Software Foundation License v2 (Python 2.0.1 and greater)
- SGI Free Software License B v2.0
- SIL Open Font License (OFL) 1.1
- Ubuntu Font License 1.0
- Unicode License
- Unlicense
- W3C Software and Document License
- W3C Software Notice and License
- Zlib License

---

### What this means in practice

- Before adding or updating dependencies, verify license compatibility against
  this allowlist.
- If dependency license metadata is ambiguous, treat it as unapproved until
  clarified.
- LGPL dependencies are allowed only if the LGPL-covered source is not modified
  in this project.
- If LGPL-covered source modifications are required, treat as non-compliant
  unless explicitly re-approved and documented before merge.
- If a dependency violates this rule, do not add it; propose a compliant
  alternative.
- If an existing dependency is found non-compliant, flag it immediately for
  remediation.

### Messaging dependency notes

- HTTP uses stdlib `http.client` (no `httpx`/`requests`/`certifi`).
- `paho-mqtt` is dual-licensed EPL-2.0 OR EDL-1.0; this project consumes it
  under **EDL-1.0** (BSD-3 equivalent).
- `pyzmq` wheels bundle unmodified libzmq (LGPL).
- `paramiko` is LGPL unmodified.
- `scp` (PyPI) is LGPL-2.1-or-later unmodified.

### Packaging

- Put runtime packages in `[project].dependencies` in `pyproject.toml`. Wheel
  and offline installs follow that list only (what test-script authors need).
- Put developer, test, and static-analysis tooling in `requirements.txt`
  (starts with `-e .`). Developers and CI use
  `python -m pip install -r requirements.txt`.
- Do not use optional extras such as `[web]`, `[desktop]`, `[test]`,
  `[static]`, or `[docs]` for drivers or tooling.
- Platform- or Python-version environment markers on individual dependencies are
  fine when a package only applies on that platform.

### Testing

- Only write high value unit tests.
- Do not prioritize code coverage for the sake of coverage. Better coverage can
  be achieved by keeping the project small and maintainable.
- Static analysis does not need to apply to support scripts or tests. That level
  of meta-testing is not needed for this project.

### Code quality

- Do not add anything beyond what was asked. No scaffolding, no-ops, exceptions,
  or stubs outside that scope. If the work needs a new system or a meaningful
  scope increase, ask first.
- Do not stub out planned features; that's pointless. This applies to code
  infrastructure, tests, exceptions, etc.
- Do not over-use helper functions or lambda functions. While they have a place,
  sometimes it's more clear to juse do a one-off operation in-line.
- Do not overengineer. Not everything needs an entire supporting system.
  Minimizing the footprint of your code is paramount for human readability.
- Do not add fallback mechanisms for everything. Elaborate error handling is
  often unnecessary.

#### Antipatterns

- **Magic numbers and values:** Do not scatter unexplained literal values through
  implementation code. Use descriptive named constants for colors, timeouts,
  thresholds, protocol values and layout dimensions whose meaning is not obvious.
  Include units in names where useful, such as `_READ_TIMEOUT_S`.
  For example, name a light/dark color pair `_PURPLE` or `_GREEN` and reference
  it in a status palette rather than repeating hex codes in widgets or mappings.
  Keep constants near their owning code and reuse existing definitions. Obvious
  literals such as zero-based indexes do not need artificial names; fixed values
  prescribed by an external format should have a named constant or a source comment.
