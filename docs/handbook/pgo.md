# Profile-guided optimisation

`similang profile prog.simi -- args` runs an instrumented build and writes a
JSON profile: one counter per function entry, two per branch (reached, taken)
and one per call site. Probes are numbered per function in a fixed walk of the
tree, and the file stores a hash of the source, so a profile that no longer
matches is noticed per function and ignored with a warning, never misapplied.
Profiles from several inputs merge with `--merge`. A run that fails writes no
profile.

With `--profile`, codegen emits branch weights, function entry counts and a
module profile summary, which is what switches on LLVM's own profile-aware
passes. On top of that, a small policy chosen with
`--objective speed|size|balanced`:

- functions that never ran are marked cold and compiled for size;
- hot call sites to small, non-recursive functions are inlined;
- under `size`, everything except the hot functions gets size attributes.

`similang tune` searches LLVM pipeline settings (optimisation level, inlining
threshold, unrolling, vectorisation, interleaving, and whether to use the
profile at all) on the training input, keeps a change only if it wins by 2%,
and checks that the result prints exactly what the `-O0` build prints. Plain
-O2 is always a candidate, and the winning settings are written to a file that
`run` and `build` accept with `--config`.

## Does it help? Mostly not yet.

Six programs in `bench/`, each profiled and tuned on a small **training**
input and then timed on a different, larger **evaluation** input (the median
of 7 runs of the native executable; `python bench/run.py` reproduces it).
Ryzen 5 5600X, Linux container on WSL2, Python 3.12. Every build printed the
same output as plain -O2. The table shows the change against plain -O2, which
took 0.214 s (dispatch), 0.211 s (cold_code), 0.310 s (collatz), 0.216 s
(mandelbrot), 0.226 s (fib) and 0.054 s (sieve).

| program | PGO speed: time / code | PGO size: time / code | tuned: time / code |
| --- | ---: | ---: | ---: |
| dispatch | +1.4% / +2.5% | +52.2% / -31.0% | 0.0% / 0.0% |
| cold_code | -4.2% / +1.8% | +8.4% / +1.0% | -0.8% / +15.4% |
| collatz | -0.5% / +8.0% | +18.0% / -3.1% | +17.3% / +3.1% |
| mandelbrot | +1.8% / +5.2% | +0.9% / +5.2% | +1.1% / 0.0% |
| fib | +3.3% / -4.0% | +3.7% / -4.0% | -6.8% / -7.3% |
| sieve | +14.6% / +10.3% | +15.9% / +10.3% | +3.3% / 0.0% |

What this says, plainly:

- The speed objective does not beat plain -O2 on these programs. The results
  scatter between about -7% and +17% with no pattern, which looks like noise
  and code alignment, not optimisation.
- The size objective is the one clear effect: `dispatch` shrinks by 31% and
  runs 52% slower. That trade is what it is built to make; it is only
  interesting for code that is mostly cold.
- The tuner is not reliable yet. On `collatz` it picked a setting that was 17%
  slower on the evaluation input than plain -O2, so its short training runs
  are fooled by noise. Getting this right needs longer, repeated measurements
  with variance estimates, and programs where a profile should matter.

The mechanism works and is tested (exact counters, stale-profile handling,
policy decisions, byte-identical output under every objective); the benefit is
unproven.

## Measuring it honestly

The numbers above came from a sequential, unpaired timing method, and that turned
out to be too noisy to tune with. Working out why produced a better method, and
a few findings worth keeping:

- **Noise.** Timing build A, then build B, then comparing swings by 5% or more.
  Timing them in interleaved pairs, pinned to one CPU, is far steadier, and timing
  a build against itself gives the noise floor to compare any difference with
  (`similang.measure.compare_times`, `bench/confirm.py`).
- **The machine has two speeds.** In the Docker-on-WSL2 setup used here a process
  runs at one of two speeds, about 15% apart, at random (it isn't address-space
  randomisation; turning that off changed nothing). A median, or a median of pair
  ratios, lands in either mode, so one `fib` comparison said "15% faster" and the
  next said "no difference". Comparing each build's **best** run is repeatable, so
  that is what the tools report, with a bootstrap interval and a 1% minimum effect.
- **Instruction counts are exact but can mislead.** Under valgrind's cachegrind a
  native executable's instruction count repeats to the digit, which makes a search
  noise-free. But on `fib`, `-O1` executes 13% fewer instructions than `-O2` and is
  7% smaller, and its best run time is identical to `-O2`'s (268 ms in each of three
  independent rounds). A recursive, call-bound program doesn't get faster by
  executing fewer instructions, so a winner on the count must still be confirmed on
  the clock.
- **Nothing beats -O2 yet.** `bench/explore.py` builds about 55 variants of each
  benchmark (levels, inlining thresholds, loop unrolling and vectorising switches,
  random extra passes after the pipeline) and counts instructions. For five of six
  programs none executes fewer instructions than plain `-O2`; the sixth is the
  `fib` case above. These programs are small, and -O2 is already close to the best
  LLVM can do on them.

So the optimiser's machinery (profiles, branch weights, a pass-sequence pipeline,
a tuner, and a way to measure it) works and is tested, but a speedup over -O2 has
not been demonstrated. What would show one is larger, branchier, call-heavy
programs, and a search that treats code size and instruction count together as a
trade-off, which is the one thing here that has measurably moved.

## A search over optimiser settings

`similang.search` hill-climbs from plain `-O2`: one change at a time (pipeline
level, inlining threshold, loop switches, extra passes, and forcing or forbidding
inlining at individual call sites), scored on exact instruction counts plus
simulated branch mispredicts on a small training input. A change must cut the
cost by 0.1% to count, and every candidate's output is checked against an
unoptimised build. `bench/search.py` then re-checks the winner on a different
input and on the clock against `-O2`, with the noise floor beside it, and adopts
it only if the clock says "faster". `bench/vm.simi`, a register bytecode
interpreter, was added as a branchy, call-heavy workload.

Result, 80 candidates per program, one seed: **no winner was adopted.**

| program | model's best vs -O2 (held-out input) | clock |
| --- | ---: | --- |
| vm | -2.9% cost, code 1233 -> 3425 bytes | 6% to 16% slower |
| cold_code | -4.1% cost (forbid one call's inlining) | no difference |
| dispatch, collatz, mandelbrot, sieve | no gain found | no difference |

Two lessons. The cost model can be wrong in the direction that matters: on `vm`
it prefers `-O3`, which is slower on the clock. And a model gain isn't a speed
gain: `cold_code`'s 4% fewer instructions didn't show up in time. The search
therefore only proposes; the clock decides. Standard `-O2` is hard to beat on
programs this small, and a speedup is still unproven.

---

[Previous: How it works](how-it-works.md) | [Contents](README.md) | [Next: Testing and performance](testing.md)
