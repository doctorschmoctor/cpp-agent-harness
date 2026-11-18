# cpp-agent-harness

An experiment that tests whether a C++-specific evidence and acceptance workflow helps a coding agent produce correct, verified performance improvements. See `PROJECT_PLAN.md` for the plan and decision log, and `docs/CONTRACTS.md` for the interfaces between components.

Status: under construction. Setup and reproduction instructions will be added as components land.

## Requirements

- macOS with Apple clang 21 and CMake 4.4 (other toolchains are untested)
- [uv](https://docs.astral.sh/uv/) for the pinned Python 3.15 environment: `uv sync`
