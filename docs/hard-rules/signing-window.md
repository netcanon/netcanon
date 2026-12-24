# Nothing failable between publishing an artifact and signing it

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let a failable step sit between publishing an artifact and
  signing it.  The push of a release image makes every tag it names
  live — `:latest` included — the instant it completes, and a failing step
  aborts the job *with the tag still moved*, so the unsigned window is
  permanent rather than transient.  Install prerequisite tooling BEFORE the
  push; put sign / SBOM / attest / verify immediately after it; demote
  scanning and reporting to the end and mark them `continue-on-error`.
  Failure mode: three failable steps once sat in that window and a GitHub
  Code Scanning outage alone was sufficient to ship an unsigned release
  (#441).  Note `if: always()` does NOT make a step non-fatal — it governs
  whether the step RUNS after an earlier failure, not whether its own
  failure propagates.  This rule is GENERAL, not about one job: the
  demo's publishing workflow had drifted into all three violations while
  the guard named only the product's, so nothing caught it.  Those were
  GitHub workflows, and releases are now made on GitLab.com alone.
  Guarded by `tests/unit/test_docker_publish_signing_window.py`, job by
  job (`_GITLAB_CASES`: the signing tools in `before_script`, the
  signing item right after the last item that pushes, scans in jobs of
  their own that may fail); a job that pushes and is not in that table
  fails the test.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
