---
status: Accepted
date: 2026-12-14
scope: [.agents/skills/, scripts/, skills/]
summary: A tool that sets a kernel resource limit on a child process sets each cap in the child, no higher than the hard limit it inherited, and first probes any cap a supported platform is known to reject, through that same call and with a program known to run under the cap's value; where the system rejects a cap the tool's result does not depend on, the tool runs without it, says so once and documents it, where its result does depend on the cap it refuses naming the cap and the platform, and it puts no other mechanism in a dropped cap's place without a new ADR. The mutation tool caps CPU time everywhere and address space where accepted, and supports Linux and macOS.
revisit-when: A run without a rejected cap leaves a host unusable or the mutation tool's file mutated; a platform rejects a cap that no tool probes, the CPU cap included; a real run on macOS contradicts the stubbed behaviour, with the probe passing there or a run giving no verdict; macOS gains a kernel memory limit an unprivileged process can set.
---

# 039: Apply a resource cap only where the system accepts it

## Context

A tool that runs someone else's command may need to bound it, so that a command which runs
away cannot take the machine. [`mutate.py`][] is the first tool here that does, and as of
this writing the only one. What it met on macOS is a property of the platform and not of
that tool, so this ADR records the rule for any tool in this repository that caps a child
process, with the mutation tool as the measured case.

A cap here is a limit the kernel enforces on the child, set with `setrlimit` or a wrapper
for it such as `ulimit` or `prlimit`. A timeout the tool enforces itself by killing the
child is not a cap, and nothing here binds it.

`mutate.py` runs the test command against a deliberately broken file. A broken loop
guard can make the suite allocate without end. So [`bound_child`][] caps the command in
the child, after the fork and before the exec: its address space at 2 GiB
([`RLIMIT_AS`][]) and its CPU time at 600 seconds ([`RLIMIT_CPU`][]). On Linux, a suite
that reaches the address-space cap gets `MemoryError`, its tests fail, and the run reports
CAUGHT. The tool sees any kill of the test command, a `SIGKILL` included, and puts the file
back. The file stays mutated only where the tool itself is killed, and then the caller
restores it from the ref, as [ADR 038][] describes.

macOS rejects the address-space cap. [The backlog file on generalising the tool][] records,
in its footprint watchdog item, what was measured on macOS 27.2, arm64, with Python 3.13, 3.14 and
3.15:

- Every run refuses at the baseline with "the test command could not be started". The
  message tells the reader to check their command, which is not the cause.
- With only the address-space cap removed, each version gave a verdict.
- The CPU cap works on macOS.
- macOS has no kernel memory cap that an unprivileged process can use. `RLIMIT_AS` and
  [`RLIMIT_DATA`][] limit the whole virtual map, and the kernel rejects any value below
  the map's current size. That size is about 466 GiB for a fresh Python on arm64.

Four facts hold for any tool that sets a limit this way. That macOS rejects the cap
inside the call comes from those measurements. The exceptions Python raises and the next
two facts were checked on Linux for this ADR, and the last fact on both platforms:

- The kernel rejects the cap inside the `setrlimit` call in the child, before any program
  is executed. The parent sees only a child that did not start, as it does for a missing
  program. Python raises `SubprocessError` for the first and `OSError` for the second, so
  a tool that catches one alone crashes on the other.
- The call sets the hard limit as well as the soft one, and an unprivileged process cannot
  raise its hard limit again. A tool that tries the cap on itself stays capped.
- For the same reason, the kernel rejects a cap above the hard limit the child inherited.
  A tool in a sandbox that asks for more than the sandbox allows fails to start its
  command. `mutate.py` lowers each cap to the inherited hard limit first.
- With the soft and hard CPU limits equal, the cap ends the command with `SIGKILL` on
  Linux and `SIGXCPU` on macOS, so a tool that reads the signal must know both.

The maintainer works on a Mac. While every run there refuses, this repository's own rule
in [`.agents/rules/testing.md`][], to mutation-test each check before committing it,
cannot be followed on the maintainer's machine. Separately, a plugin consumer on a Mac
cannot use the skill at all, whatever [`SKILL.md`][] tells them.

The mutation tool is POSIX-only. Windows has no `resource` module, so the import fails
there. The backlog file sends the Windows question to "the ADR recording which platforms
the tool supports", and the question of keeping the fallback for a platform without
[`os.waitid`][] to the platform decision. This ADR is both, for that tool alone: another
tool's supported platforms are its own decision.

## Options

The options differ on one question: whether a bound is required on every platform a tool
runs on, where the tool's result is correct without that bound. Each is described through
the mutation tool's memory cap, the one case measured.

### Option 1: Do nothing

**Pros:** Linux behaviour and the code stay as they are.

**Cons:** The tool cannot run on macOS at all, and the refusal there names the wrong
cause. The next tool to cap a child meets the same failure with nothing to warn it.

**Risks:** A Mac user rewrites a working test command, or gives up on mutation testing,
because the refusal blames the command.

### Option 2: No bound required: apply a cap only where the system accepts it (Accepted)

Before the baseline, [`memory_cap_applies`][] starts a throwaway child through the same
`bound_child` call that the test command gets, address-space cap included. If that
child exits 0, both runs get both caps. If it fails, the tool starts a second child through
the same call without the cap. The cap is dropped only where that second child exits 0: the
cap alone is what failed. Any other failure keeps the cap, and the baseline's own refusal
reports the real fault. Each probe child is killed after 30 seconds and then counts as
failed. Where the cap is dropped, both runs get only the CPU cap, and the tool prints one
line on stderr to say that the test command runs without a cap on address space.

The probe runs the tool's own interpreter, not the test command's program. That is enough,
because the rejection happens before any program is executed, whatever that program is.
The probe is a child because a child runs exactly the call the test command gets, and
because making that call in the tool would leave the tool capped for the rest of the run.

**Pros:** The tool runs on macOS, and Linux keeps the address-space cap. A rejected cap no
longer reaches the reader as a command that failed to start.

**Cons:** On macOS a runaway mutation has no memory bound. Each run starts one or two extra
short-lived children.

**Risks:** On macOS, a mutation that allocates without end can make the host thrash until
the tool's 300-second time limit stops the test command's process group. Less likely, the
tool itself is killed, by the system or by a user stopping a host that no longer responds.
The file then stays mutated, and the caller restores it from the ref. Neither risk has been
measured on macOS.

### Option 3: Bound required, by a second mechanism: a footprint watchdog

On macOS, the tool polls the memory footprint of every process in the suite's process
group, through Apple's `libproc` via `ctypes`, and kills the group once the total passes the
cap. The backlog file's footprint watchdog item records that this works without privilege:
on that Mac, a child holding 300 MiB read as a 305 MiB footprint.

**Pros:** Every supported platform has a memory bound.

**Cons:** It is soft: a child can allocate past it between two polls. It measures
footprint, not address space, so the two platforms enforce different limits. It kills the
suite rather than failing an allocation, so a runaway mutation reports UNKNOWN on macOS
where Linux reports CAUGHT. It adds platform-specific `ctypes` code to a tool that has none.

**Risks:** A poll interval long enough to keep the overhead low lets a fast allocation get
past it.

### Option 4: Bound required, by not running: refuse on macOS by name

The tool detects macOS and refuses with a message that says the platform is not supported.

**Pros:** The message is true. No run ever goes without a memory bound.

**Cons:** The tool still cannot run on macOS, although the measured runs gave verdicts there
once the cap was removed.

**Risks:** Mac users, the maintainer included, skip the mutation step.

## Decision

Option 2, as a rule for every tool in this repository that caps a child process:

1. Set each cap in the child, after the fork and before the exec, never in the tool.
   Lower it first to the hard limit the child inherited, where that is lower.
2. Before the real run, probe any cap that a supported platform is known to reject. The
   probe is a throwaway child that goes through the same call the real command gets. Its
   program must be one known to run under the cap's value, so that a probe which fails
   means the system rejected the cap and not that the cap was set too low.
3. Drop a cap only where the probe fails with it and passes without it. Any other failure
   keeps the cap, so the real fault is the one reported.
4. Say once, where the tool's user will see it, which cap the run goes without, and say it
   in the tool's documentation. The mutation tool prints it on stderr.
5. Put no other mechanism in a dropped cap's place without a new ADR.

Rule 3 has one condition. It applies where the cap guards against a failure and the tool's
result is correct without it. A tool whose result depends on a cap refuses where the probe
shows the system rejects that cap, and the refusal names the cap and the platform, not the
command. No tool here is in that position as of this writing.

A cap that no supported platform is known to reject goes unprobed, as the mutation tool's
CPU cap does. If a platform then rejects it, the tool reports a command that failed to
start, which is the wrong cause. That is a reason to revisit, not a case these rules cover.

For the mutation tool, the address-space cap protects against one failure, a runaway
allocation. It is not what makes a verdict correct, and the measured runs on macOS gave
verdicts without it. Losing the tool on every Mac, under Options 1 and 4, costs more than
losing that one bound there.

The watchdog gives macOS a weaker bound, with different semantics from Linux. It would make
a memory bound required on every platform, which reverses this decision, so building it
needs a new ADR that supersedes this one. It stays in the backlog file's footprint watchdog
item, ~~together with a `pr.yml` job on macOS,~~ deferred there. (The `pr.yml` job on macOS
is no longer deferred, as of 2026-12-23: see the Consequences below.)

The rule binds what a tool does, not where the code lives. `bound_child` and the probe stay
in `mutate.py`, and no shared module is extracted for one caller. A second tool that needs
caps decides then whether to share that code.

The mutation tool's supported platforms are Linux and macOS, POSIX only. Windows stays
unsupported; making the tool run or refuse cleanly there is a revision of this ADR.

## Consequences

- A tool under any path in `scope` that caps a child process follows the five
  rules, and cites this ADR where it sets and where it drops a cap, as `mutate.py` does.
- A baseline that fails names the 2 GiB cap as a likely cause only where the cap was set.
- `SKILL.md` and the repository README must say that macOS has no memory cap.
- ~~The fallback in [`child_has_exited`][] for a platform without `os.waitid` stays, and is
  now reachable: Python 3.12 on macOS has no `os.waitid`. The backlog file records two
  effects. The fallback reaps the child, so [`stop_group`][] leaves the child's process
  group alone, and a process the suite left in that group runs on. And where the tool's
  parent ignores `SIGCHLD`, the fallback calls [`Popen.poll()`][], which turns `ECHILD`
  into an exit code of 0, so the tool reads a run whose tests failed as one that passed and
  can report MISSED. The Python floor stays 3.12, and 3.12 on macOS is untested.~~ No
  longer so, as of 2026-12-23: without `os.waitid`, `child_has_exited` watches for the
  child's exit through a kqueue, which leaves the child unreaped, so `stop_group` stops
  what the suite left in its group. The Python floor stays 3.12, and 3.12 on macOS is
  tested. The second effect did not hold on macOS (see the Revisit watch below).
- ~~The tests stub the system calls on Linux, and no `pr.yml` job runs on macOS. The Revisit
  watch below records the one real run there.~~ No longer so, as of 2026-12-23: the tests
  stub the system calls on Linux, and `pr.yml`'s `mutation-testing-macos` job runs the
  mutation tool's whole suite on macOS with Python 3.12.

## Revisit watch

- 2026-12-23: the first real run on a Mac (macOS 27.3.1, arm64, Python 3.13, 3.14 and
  3.15) matched the stubbed behaviour. The probe failed with the cap and passed without
  it. Every run of a valid mutation gave a verdict and printed the notice once. The CPU
  cap, shrunk to 2 seconds for the test, ended a spinning suite with `SIGXCPU`, and the
  baseline refused naming that cap, so the condition on a platform rejecting the CPU cap
  has not fired. The other runs that refused were given a `--file`
  in the wrong letter case or Unicode normalisation, and refused on that input before
  the test command ran. None of these is the run with no verdict that the condition
  means, so the condition on a real run has not fired. A run stopped with `kill -9`
  left the file mutated until the printed recovery commands restored it. That is the
  recovery ADR 038 designs for a kill the tool cannot catch, not a mutation the missing
  memory cap left behind, so the condition on a host left unusable or a file left
  mutated has not fired either. The condition on a kernel memory limit was not
  re-checked: on 27.3.1 only the probe's failure with `RLIMIT_AS` was seen, and the other
  limits were last tested on macOS 27.2. Python 3.12 was not run, so its path without
  `os.waitid` is still untested on macOS.
- 2026-12-23: Python 3.12.16 on the same Mac (macOS 27.3.1, arm64). Before the fix, the
  suite failed only on its test that a process the suite left in its group is stopped. A
  real run on a scratch repository confirmed it: the suite's background `sleep` outlived
  the run. Once `child_has_exited` used a kqueue in place of `Popen.poll()`, the whole
  suite passed on 3.12, 3.13, 3.14 and 3.15, and a real run gave CAUGHT and
  MISSED, put the file back, left no ref, and stopped the leftover process. Every run
  printed the notice once, so the probe still failed with the cap on address space and
  passed without it, and every valid run gave a verdict. The condition on a real run that
  contradicts the stubbed behaviour has not fired. Every run started under the CPU cap, so
  that condition has not fired either. No run left the host unusable or the file mutated.
  The condition on a kernel memory limit was not re-checked. The `SIGCHLD` effect this
  ADR's Consequences recorded did not hold. macOS reaps a child without a `wait` only
  where the parent set `SIG_IGN` for `SIGCHLD` in its own process, not where it inherited
  `SIG_IGN` across an `exec`, and the mutation tool sets none. A run whose parent ignored
  `SIGCHLD` reported CAUGHT for a caught mutation, with the old fallback and the new one
  alike, and with Python 3.14's `os.waitid`. That contradicts what this ADR inferred from
  stubs, but the condition on a real run names only a probe that passes or a run with no
  verdict, and this run gave the right verdict, so the condition has not fired.

[`.agents/rules/testing.md`]: ../../.agents/rules/testing.md
[ADR 038]: 038-let-a-shipped-tool-write-what-it-owns-or-reverses.md
[`bound_child`]: ../../skills/mutation-testing/mutate.py
[`child_has_exited`]: ../../skills/mutation-testing/mutate.py
[`memory_cap_applies`]: ../../skills/mutation-testing/mutate.py
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`os.waitid`]: https://docs.python.org/3/library/os.html#os.waitid
[`Popen.poll()`]: https://docs.python.org/3/library/subprocess.html#subprocess.Popen.poll
[`RLIMIT_AS`]: https://docs.python.org/3/library/resource.html#resource.RLIMIT_AS
[`RLIMIT_CPU`]: https://docs.python.org/3/library/resource.html#resource.RLIMIT_CPU
[`RLIMIT_DATA`]: https://docs.python.org/3/library/resource.html#resource.RLIMIT_DATA
[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`stop_group`]: ../../skills/mutation-testing/mutate.py
[The backlog file on generalising the tool]: ../backlog/generalise-the-mutation-tool.md
