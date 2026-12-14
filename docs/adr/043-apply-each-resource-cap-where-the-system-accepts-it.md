---
status: Accepted
date: 2026-12-14
scope: [skills/mutation-testing/]
summary: The mutation tool caps the test command's address space only where a probe shows the system accepts that cap, and always caps its CPU time; where the system rejects the address-space cap, as macOS does, the test command runs without it and the tool says so once — not refusing every run on that platform, and not a footprint watchdog in the tool.
revisit-when: A mutation on a platform without the memory cap takes a machine down; or the tool gains a supported platform with neither cap.
---

# 043: Apply each resource cap where the system accepts it

## Context

[`mutate.py`][] runs the test command against a deliberately broken file. A broken loop
guard can make the suite allocate without end. So `bound_child` caps the command before it
starts: its address space at 2 GiB (`RLIMIT_AS`) and its CPU time at 600 seconds
(`RLIMIT_CPU`). On Linux, a suite that reaches the address-space cap gets `MemoryError`,
its tests fail, and the run reports CAUGHT. Without the cap, the run can end in an
out-of-memory kill. That kill is a `SIGKILL`, which the tool cannot catch, so the file
stays mutated and the caller must restore it from the ref, as [ADR 042][] describes.

macOS rejects the address-space cap. [Backlog item 26][] records what was measured on
macOS 27.2, arm64, with Python 3.13, 3.14 and 3.15:

- Every run refuses at the baseline with "the test command could not be started". The
  message tells the reader to check their command, which is not the cause.
- With only the address-space cap removed, each version gave a verdict.
- The CPU cap works on macOS.
- macOS has no memory cap that an unprivileged process can use. `RLIMIT_AS` and
  `RLIMIT_DATA` limit the whole virtual map, and the kernel rejects any value below the
  map's current size. That size is about 466 GiB for a fresh Python on arm64.

The caps are set in the child after the fork. A failure there reaches the tool as the
same error as a program that does not exist, so the refusal cannot tell the two apart.

## Options

### Option 1: Do nothing

**Pros:** Linux behaviour and the code stay as they are.

**Cons:** The tool cannot run on macOS at all. Every run there refuses, and the message
names the wrong cause.

**Risks:** A Mac user rewrites a working test command, or gives up on mutation testing,
because the refusal blames the command.

### Option 2: Apply each cap where the system accepts it (Accepted)

Before the baseline, the tool starts a throwaway Python child with the same set-up call
that the test command gets, address-space cap included. If that child starts and exits 0,
both runs get both caps. If not, both runs get only the CPU cap, and the tool prints one
line on stderr to say that the test command runs without a cap on address space.

**Pros:** The tool runs on macOS. Linux keeps the address-space cap. The probe runs the
exact call the test command gets, so a rejected cap can no longer reach the reader as a
command that failed to start.

**Cons:** On macOS a runaway mutation has no memory bound. It can grow until the system
kills it, and then the file stays mutated. Each run starts one extra short-lived child.

**Risks:** A mutation on a Mac uses enough memory to make the machine unusable before the
CPU cap or the timeout stops it.

### Option 3: A footprint watchdog in the tool

The tool polls the memory footprint of every process in the suite's process group,
through `proc_pid_rusage` from `libproc` via `ctypes`, and kills the group once the total
passes the cap. Backlog item 26 records that this works without privilege: on that Mac, a
child holding 300 MiB read as a 305 MiB footprint.

**Pros:** macOS gets a memory bound.

**Cons:** It is soft: a child can allocate past it between two polls. It measures
footprint, not address space, so the two platforms enforce different limits. It kills the
suite rather than failing an allocation, so a runaway mutation reports UNKNOWN on macOS
where Linux reports CAUGHT. It adds platform-specific `ctypes` code to a tool that has
none.

**Risks:** A poll interval long enough to keep the overhead low lets a fast allocation get
past it.

### Option 4: Refuse on macOS by name

The tool detects macOS and refuses with a message that says the platform is not
supported.

**Pros:** The message is true. No run ever goes without a memory bound.

**Cons:** The tool still cannot run on macOS, although backlog item 26 shows it gives
verdicts there once the cap is removed.

**Risks:** Mac users skip the mutation step that [`.agents/rules/testing.md`][] requires
before a commit.

## Decision

Option 2. The address-space cap protects against one failure, a runaway allocation. It is
not what makes a verdict correct, and the measured runs on macOS gave verdicts without
it. Losing the tool on every Mac (Options 1 and 4) costs more than losing that one bound
there. The CPU cap and the timeout still apply on macOS, and a run that leaves the file
mutated can still be restored from the ref.

The watchdog (Option 3) gives macOS a weaker bound with different semantics from Linux,
for more code than the probe needs. It stays in backlog item 26, so it can be taken up if
the risk under Option 2 occurs.

The probe runs before the baseline, so its result applies to both runs. It sets the cap
only in its own child, so the tool's own limits never change.

## Consequences

- On macOS the test command runs with no memory bound. Each run says so once on stderr.
- A baseline that fails names the 2 GiB cap as a likely cause only where the cap was set.
- [`SKILL.md`][] and the repository README must say that macOS has no memory cap, and the
  drift test that pins the 2 GiB cap must allow for that.
- Python 3.12 on macOS has no `os.waitid`. The fallback in `child_has_exited` was
  unreachable while every run refused there, and it is now reachable. That fallback reaps
  the child, so `stop_group` leaves the child's process group alone, as backlog item 24
  describes.
- Nothing here has run on macOS yet. The tests stub the system call on Linux, and a real
  run on a Mac must confirm it.

[`.agents/rules/testing.md`]: ../../.agents/rules/testing.md
[ADR 042]: 042-let-a-shipped-tool-write-what-it-owns-or-reverses.md
[Backlog item 26]: ../backlog/generalise-the-mutation-tool.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
