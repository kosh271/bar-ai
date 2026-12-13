---
name: bar-ai-testing-and-profiles
description: >-
  Runbook for testing BAR AI Studio (Python unittest, Node.js unit tests, and
  Playwright Chromium UI tests) and working accurately with BARbarIAn/CircuitAI
  profile layers (JSONC config, AngelScript hooks, and C++ DLL builds). Activate
  when running or writing tests, troubleshooting CI failures, or editing
  BARbarIAn profile semantics or build recipes.
---

# Testing & BARbarIAn Profile Guide

## Test Suites

All three suites run on `windows-latest` in `.github/workflows/windows-tests.yml`
with Python 3.10+ and Node.js 22+:

1. **Python backend tests** (no live BAR install required; uses temp dirs and
   stubbed engine/Docker boundaries):
   ```powershell
   python -m unittest discover -s tests
   ```
   Run a single module quickly during iteration:
   ```powershell
   python -m unittest tests.test_studio_server
   ```

2. **JavaScript unit tests** (pure Node.js `node:test`, zero packages needed):
   ```powershell
   # Node.js 22+ (CI):
   node --test 'tests/*.test.js'
   # PowerShell with Node.js 20 (expands glob explicitly):
   node --test (Get-ChildItem tests\*.test.js)
   ```
   Unit tests load browser scripts by setting `global.window = {};` and calling
   `require("../web/studio/<module>.js")`. Keep pure logic testable this way
   without DOM globals.

3. **Playwright browser UI tests** (optional; requires Playwright + Chromium):
   ```powershell
   npm install --no-save --no-package-lock playwright@1.61.1
   npx playwright install chromium
   node --test tests/studio.browser.cjs
   ```
   `tests/studio.browser.cjs` spins up an in-process fixture HTTP server serving
   `web/studio/` static files and mocked `/api/*` endpoints to verify real
   browser interactions, polling, keyboard shortcuts, and saves.

## BARbarIAn / CircuitAI Profile Mental Model

When changing editors, validators, or docs for BAR AI profiles, respect the
three-tier boundary documented in `docs/circuitai-angelscript-limits.md`:

1. **JSONC configuration (`config/*.json`):**
   - Values read directly by BARbarIAn (factory production weights, economy,
     defense, combat, unit behavior, placement).
   - Weights are relative, not fixed percentages.
   - Named variants (e.g. `factory_swarm.json`, `behaviour_swarm.json`, Legion
     overrides) are layered at runtime by `init.as`; file names alone do not
     prove runtime load order.
   - Always preserve comments and trailing commas during edits.

2. **AngelScript (`script/*.as`):**
   - Runs at fixed BARb callbacks (`main.as`, `manager/factory.as`,
     `manager/military.as`, `misc/commander.as`, etc.).
   - Can inspect exposed game/economy/unit state, remember history, and request
     existing AI jobs (build, recruit, guard, stance).
   - Cannot invent arbitrary callbacks or low-level unit pathing/waypoint
     commands not bound by the DLL.
   - Forwarding `#include` scripts are followed by Studio editors; editing an
     included file can affect other scripts that include it.

3. **Native C++ DLL (`projects/<AI>/profiles/<profile>/cpp/` -> `projects/<AI>/runtime/`):**
   - Required when a needed event, data accessor, command, or task does not
     exist in the stock BARbarIAn DLL.
   - Enabled from bundled `app/templates/barbarian-cpp.zip` (Recoil
     `2026.09.03` BARbarIAn submodule) and compiled offline inside a
     digest-pinned Docker Linux container (`app/native_build.py`).
   - A successful build activates one Windows x64 `SkirmishAI.dll` for all
     profiles in that AI project; failed/cancelled builds leave the prior DLL
     active.

## Verification Checklist Before Finishing Code Changes

- Run `python -m unittest discover -s tests` after any change in `app/`.
- Run `node --test 'tests/*.test.js'` after any change in `web/studio/`.
- If changing HTTP routes, payloads, or C++/match/experiment workflows, check
  whether `app/studio_mcp.py`, `docs/mcp.md`, and `tests/test_studio_mcp*.py`
  need matching updates.
- Verify `git status` does not include unintended files in `data/` or
  `projects/`.
