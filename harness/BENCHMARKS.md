# Benchmarks

A small, rerunnable benchmark set for evaluating the skills on non-trivial targets with explicit replication rules and a public results matrix.

This file is the public surface for replication evidence. It defines benchmarks, lists current results, and is the place new evaluator-family runs are recorded.

## Replication Rules (required)

A benchmark run counts as replication evidence only if all conditions are met:

1. Fresh session (no prior evaluator context in the same chat/thread).
2. One unchanged artifact identity is recorded: commit SHA, exact prompt, and
   local skill versions read. A checkout, prompt, Goal, or skill change, or any
   other change to evaluated content, invalidates that round for silence.
   Recording an evaluation is not such a change (PRINCIPLES, Convergence Is
   Silence: "The only output is the evaluation record"). In legacy in-repo
   memory, a later commit whose only difference is the append-only trail and
   its generated aids keeps the evaluated identity; exit 0 from
   `git diff --quiet <voted-sha> <sha> -- . ':(exclude).acm/audit-trail.md' ':(exclude).acm/records' ':(exclude).acm/generated'`
   means the same artifact. `learning.md` is evaluated content, so Learn
   refreshes wait until the round closes; a stale `learning.md` is read as
   stale, not rewritten. With memory in a separate bound repository, recording
   leaves the work commit unchanged.
3. Evaluators do not read or message each other, and none inherits repair context
   from another evaluator in the same round.
4. Evaluator family and a session identifier are recorded (for example: Claude,
   GPT, Gemini).
5. Target and task are the same benchmark ID and acceptance criteria.
6. The evaluator runs the local Improve contract and returns structured material
   findings or bounded silence. A review-only method does not count.
7. A record is appended with outcome, delta, artifact SHA, prompt hash/identifier,
   skill versions, model family and session link/reference.
8. Material findings invalidate silence for that artifact. Repair is performed
   and committed separately.
9. The next convergence round starts with new fresh sessions on the new
   unchanged commit; continuing the old sessions is useful repair context but
   is not independent evidence.
10. At least three distinct evaluator families must independently report
    silence on the same repaired artifact before the result is marked
    **Replicated**.

## Improvement relay and silence lease

The full loop supports a writable model relay:

1. A model runs the repository's Improve contract and may checkpoint, change,
   verify, record, Learn and commit.
2. The next model starts a fresh session on that exact resulting commit and
   reads the updated local skills. Its run counts as a new Improve iteration.
3. If it changes the artifact, all earlier silence claims on the previous
   revision are invalidated and the relay continues.
4. When a model reports silence, it records and commits only its evaluation
   (rule 2). If the next model also reports silence and then the third distinct
   family reports silence, the three evaluations count because the evaluated
   artifact identity is unchanged.
5. If any evaluator changes the artifact, that evaluator's completion resets
   the round, and another three-family silence sequence is required.
6. Findings are not counted again as new silence failures once the repair
   commit closes them. A later report of the same issue must reproduce an
   actual remaining bypass or stale surface on the current commit.

This separates useful sequential improvement from independent convergence:
repair runs may inherit the artifact, but no silence vote may silently inherit
a different revision.

## Historical-Era Policy

The verifier enforces structural fidelity rules forward-only, from `SESSION_FIDELITY_CONTRACT_DATE` in `verify.py`. Entries strictly before that date are the **pre-contract era**.

- Pre-contract evidence may be cited as background but does not count toward Replicated status on its own.
- Replicated status requires at least one in-era run (on or after the contract date) for the same benchmark, by an evaluator family distinct from the seed.
- Pre-contract sessions are not retroactively rewritten; they remain as historical artifacts.

## Benchmark Set v0.1

| ID | Benchmark | Target class | Required skills | Acceptance criteria |
|---|---|---|---|---|
| B1 | External improve correctness pass | Foreign codebase (not authored by operator) | Improve + Record | One verifiable correctness improvement landed; trail entry with prediction and outcome |
| B2 | External cross-session learning carry-forward | Same foreign codebase across at least 2 sessions | Improve + Learn + Record | Session 2 acts on a Session 1 `[!REALIZATION]` without re-diagnosing it |
| B3 | Cold-target goal inference | Foreign codebase with no pre-seeded goal/trail | Goal + Record | Operator confirms at least one inferred direction was correct and previously unwritten |
| B4 | Independent evaluator convergence check | Skills repo convergence pass under protocol | Improve + Record | Three distinct evaluator families declare silence in succession under protocol |
| B5 | Benchmark target existence check | Local filesystem | verify.py | `verify.py` checks for the existence of `benchmark-b5-target/main.py` |

## Results Matrix v0.1

Status legend:
1. **Seed** — initial in-repo evidence, single evaluator family.
2. **In progress** — additional evaluator family run started, not yet completed.
3. **Replicated** — meets the replication rules and historical-era policy above.
4. **Pending** — no run by this evaluator family yet on this benchmark.

| Benchmark | Claude family | GPT family | Gemini family | Status |
|---|---|---|---|---|
| B1 | Seed (audit-trail entry `external-proof-vectorium-improve-run`) | Pending | Pending | Seed |
| B2 | Seed (audit-trail entry `external-proof-vectorium-arc`) | Pending | Pending | Seed |
| B3 | Seed (audit-trail Goal-on-cold-target entries) | Pending | Pending | Seed |
| B4 | Historical seed (silence-1, invalidated pre-contract) | Historical seed (silence-2, invalidated pre-contract) | Historical seed (silence-3, invalidated pre-contract) | Pending (current Goal lease open) |
| B5 | Seed (audit-trail entry `harness-finalize-arf-b5-seed`) | Pending | Pending | Seed |

## How to Add a New Run

1. Pick a benchmark ID from the set above.
2. Run it in a fresh session under the listed evaluator family.
3. Append an audit entry to `.acm/audit-trail.md` with the fields of rule 7.
4. When a round closes, update the matching cell in the Results Matrix above with a short anchor to the audit entries and the evaluated SHA. During an open round leave it unchanged (rule 2); the closing update records the round and is not part of what it evaluated.
5. If a benchmark reaches the replication rules and historical-era policy, mark its Status as **Replicated**.

## Out of Scope

- Confidential professional deployments are not published here unless de-identified and legally publishable.
- Benchmarks whose pass/fail is only inferable from narrative claims (no artifact-level evidence) are not added.
