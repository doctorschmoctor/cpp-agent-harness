---
name: cpp-perf
description: Evidence-and-acceptance workflow for changing a C++/CMake project, especially performance work with fixed behavior. Use it to gather repository context, declare the goal and checks, edit in an isolated attempt, run checks through the harness, review the diff, and deliver the accepted change with the `cpph` tool.
---

# C++ change workflow with `cpph`

`cpph` is a local harness. It records what you run and enforces the acceptance rules: a change reaches the checkout only through `cpph deliver`, and only after every required check has passed on the exact current content and a diff review exists for that content. Every command prints JSON. A rejected command exits 2 and gives an `error` code and a `message`. Read them and fix the cause.

If `cpph` is not on PATH, the same operations may be available as MCP tools with matching names (`status`, `context_targets`, `goal_set`, `attempt_open`, `check_run`, `check_run_all`, `diff`, `review_record`, `deliver`, and others).

Run commands from the project checkout, or from inside the attempt directory. `cpph` finds its state in `.cpph/`.

## 1. Gather evidence before you edit

```sh
cpph init                         # no-op if the harness is already set up
cpph status
cpph context targets              # CMake targets, sources, compile flags, tests
cpph context search 'regex' --glob 'src/**'
cpph context read src/file.cpp --start 1 --lines 200
cpph context symbol ns::function  # declarations (clang) + textual references
```

Check `incomplete` and `provenance` in each result. Textual references are a heuristic. Read the code before you rely on them. To run the project's own benchmark or tool before you edit, use `cpph exec --where root -- <allowlisted command>`. `exec` output is never evidence.

## 2. Declare the goal and verification plan

Write the goal on stdin. Do not create files in the checkout: any new file there changes the checkout's content.

```sh
cpph goal schema                  # full JSON schema
cpph goal set --file - <<'EOF'
{
  "task_id": "<task id>",
  "summary": "<one sentence>",
  "scope": ["<glob of paths you may change>"],
  "constraints": ["<behavioral or interface constraints from the task>"],
  "acceptance_criteria": [
    {"id": "builds", "description": "Release build succeeds"},
    {"id": "tests", "description": "public tests pass"}
  ],
  "checks": [
    {"id": "build", "criteria": ["builds"],
     "steps": ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Release", "cmake --build build -j --clean-first"]},
    {"id": "test", "criteria": ["tests"], "steps": ["ctest --test-dir build --output-on-failure"]}
  ]
}
EOF
```

- Take `scope`, the build commands, and the test commands from the task. Add a check for the task's benchmark command when the task names one.
- Each step is a single allowlisted command. No shell, no pipes, no `&&`. A rejected step reports the allowlist.
- Every criterion needs at least one required check. Declare checks in dependency order, for example build before test.
- Once evidence exists, you cannot silently change the goal. `cpph goal amend --file - --reason "<why>"` is audited and discards all existing evidence.

## 3. Open an attempt and implement in it

```sh
cpph attempt open --assignee "<your agent name>" --prompt "<the task prompt or a short summary>"
```

The result gives `worktree`, a separate git checkout under `.cpph/worktrees/<id>`. Make every edit there. Never edit the original checkout directly, or `deliver` will refuse. Keep changes inside `scope`. A change outside it blocks acceptance.

## 4. Run checks through the harness

```sh
cpph check run --all              # every check in declared order; stops at the first failure
cpph check run test               # one check
cpph status                       # readiness.blockers says what is missing
```

Evidence is tied to the content hash of the attempt. Any later edit, including a new untracked file, makes the old evidence stale. Rerun the checks after the last edit. A failed check is recorded and the attempt stays `open`. Fix the code and rerun. Do not claim a check passed unless `cpph` recorded it as passed.

## 5. Review the diff

```sh
cpph diff                         # prints the diff and the current "snapshot" hash
cpph review record --reviewer "<your agent name>" --kind automated \
  --snapshot <snapshot> --verdict approve --summary "<what changed and why it preserves behavior>"
```

Read the whole diff first. Look for behavior changes, edits outside scope, leftover debugging code, and changes to tests or build files. If you find a problem, record `--verdict reject`, then fix and rerun the checks. Use `--kind automated` when an agent does the review. `human` is only for a person.

## 6. Deliver

```sh
cpph status                       # state must be "ready"
cpph deliver --snapshot <snapshot>
```

`deliver` writes the attempt's files into the checkout's working tree. It does not commit. If the attempt cannot succeed, run `cpph attempt fail --reason "..."` and open a new attempt. `cpph attempt cleanup <id>` removes a closed attempt's directory. Delivered files stay in the checkout.
