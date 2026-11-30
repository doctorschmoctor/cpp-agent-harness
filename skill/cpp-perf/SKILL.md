---
name: cpp-perf
description: Evidence-and-acceptance workflow for changing a C++/CMake project, especially performance work with fixed behavior. Use it to gather repository context, declare the goal and checks, edit in an isolated attempt, run checks through the harness, review the diff, and deliver the accepted change with the `cpph` tool.
---

# C++ change workflow with `cpph`

`cpph` is a local harness. It records what you run and enforces the acceptance rules: a change reaches the checkout only through `cpph deliver`, and only after every required check has passed on the exact current content and a diff review exists for that content. Every command prints JSON. A rejected command exits 2 and gives an `error` code and a `message`. Read them and fix the cause.

If `cpph` is not on PATH, the same operations may be available as MCP tools with matching names (`status`, `context_targets`, `goal_set`, `attempt_open`, `check_run`, `check_run_all`, `profile`, `diff`, `review_record`, `deliver`, and others).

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

## 4. For a speed goal, keep going until the profile runs out

The first change that passes the checks is rarely the fastest one. Work in rounds, and let `cpph profile` pick each round's target and tell you when to stop.

1. Make a separate build with debug info and the same optimization, then profile the task's own benchmark command on its own workload, with a single repetition if the tool allows it, before the first edit. An input you make up can send you to the wrong function.

   ```sh
   cpph exec -- cmake -S . -B build-prof -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS=-g
   cpph exec -- cmake --build build-prof -j
   cpph profile -- ./build-prof/<benchmark program> <arguments>
   ```

   `cpph profile` runs the program under callgrind and prints `total_ir`, the deterministic instruction count, and `in_scope`: the in-scope functions ranked by `own_ir`, the cost of their own work and the library code they call, without the in-scope functions they call. The first command you profile is the tracked command. Each later profile of it on changed code closes a round, listed in `rounds`. `stop` says whether to stop, why, and the `next_target`.
2. Each round targets `stop.next_target`. Change how that function does its work, not just the code around it. A round counts when the total fell by at least half of the target's `own_ir`. A round that leaves the target's own cost unchanged did not touch it, and the target stays next. A round that touched the target without halving it moves the target on to the next costliest function, as long as that change stays in place. Function names are compared without their parameter lists.
3. Keeping the required behavior means producing the same outputs: the results and the error reports the task describes. It does not mean calling the same functions, and it does not cover incidental state such as floating-point status flags or `errno` that the program never reports. A replacement must handle every input form the old code accepts, not only the forms in your profiling input, so prefer a general replacement over a fast path for the formats you happened to see. If you think a faster replacement might change outputs, do not skip it on that belief. Write it and test it: build the original (`cpph exec --where root -- ...`), run both builds on many varied inputs, including the edge cases you can think of, and compare the outputs exactly. A faster path must accept everything the code it replaces accepts. Where outputs differ, fall back to the old code for those inputs only.
4. After each round, rebuild `build-prof`, rerun the checks, and profile the tracked command again.
5. Keep going until `stop.reached` is true. That happens when a counted round cuts the total by less than 10%, or when every in-scope function at 5% of the total or more has been targeted. Passing checks is not a reason to stop. Once you have profiled, `deliver` refuses until the tracked command's profile on the delivered code says to stop. Profiling an earlier snapshot again, for example after reverting an experiment, rewinds the rounds to that point. `cpph status` shows where you stand in `active_attempt.profile.line`.

When you deliver, report each profile's `total_ir`, each round's target, and the inputs you compared.

## 5. Run checks through the harness

```sh
cpph check run --all              # every check in declared order; stops at the first failure
cpph check run test               # one check
cpph status                       # readiness.blockers says what is missing
```

Evidence is tied to the content hash of the attempt. Any later edit, including a new untracked file, makes the old evidence stale. Rerun the checks after the last edit. A failed check is recorded and the attempt stays `open`. Fix the code and rerun. Do not claim a check passed unless `cpph` recorded it as passed.

## 6. Review the diff

```sh
cpph diff                         # prints the diff and the current "snapshot" hash
cpph review record --reviewer "<your agent name>" --kind automated \
  --snapshot <snapshot> --verdict approve --summary "<what changed and why it preserves behavior>"
```

Read the whole diff first. Look for behavior changes, edits outside scope, leftover debugging code, and changes to tests or build files. If you find a problem, record `--verdict reject`, then fix and rerun the checks. Use `--kind automated` when an agent does the review. `human` is only for a person.

## 7. Deliver

```sh
cpph status                       # state must be "ready"
cpph deliver --snapshot <snapshot>
```

`deliver` writes the attempt's files into the checkout's working tree. It does not commit. If the attempt cannot succeed, run `cpph attempt fail --reason "..."` and open a new attempt. `cpph attempt cleanup <id>` removes a closed attempt's directory. Delivered files stay in the checkout.
