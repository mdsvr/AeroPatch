# Security notes

AeroPatch reads, scans and builds code it did not write (a folder you point it at, or a public link), sends
parts of it to a model you choose, and can write a fix back. These are the trust boundaries and what holds each.
The attacks behind them are in `tests/test_security_hardening.py`, `tests/test_security_round2.py` and
`tests/test_harness_shell.py`.

| Boundary | What protects it |
|---|---|
| Test results from the sandbox | The harness prints a random nonce first; every marker carries it; the first section of a name wins; no nonce means `SANDBOX_ERROR`. Images carry the harness fingerprint (`aeropatch.harness` label) and are rebuilt when it changes. |
| Building a stranger's project | Requirements are filtered (no index or URL options, VCS or local paths, `${VAR}`, absolute or `..` includes; `--hash` kept). `uv export --no-config`. A link's copy installs binary wheels only and its own project install runs with no network. No `--network host`. |
| Code leaving the computer | `prompts.check_no_secrets` on the whole prompt (patterns, assignments, string joins, escapes, entropy). A hit blocks the request. |
| What a model may change | Gates: one allowed file, no tests/CI/settings, no new risky imports, calls or references (after alias resolution), no added URLs, IPs or encoded blobs. Gates are heuristics, not a boundary: read the diff. |
| Links you paste | https only, port 443, no redirects, every resolved address must be public (IPv6 forms that carry an IPv4 address are unwrapped), re-checked right before the clone, and the checked address is pinned. |
| Files under `runs/` read back by `apply` and `undo` | Only the finding's `.py` file, never a forbidden path, `safe_join` (no traversal, symlinks, streams, device names, 8.3 names), and the saved file must match its recorded hash. |
| Copying a stranger's repo | Symlinks and junctions are never followed; scanners and hashes ignore anything that resolves outside the folder. |
| The local page | 127.0.0.1 only; Host, Origin and token checks; the token becomes an HttpOnly, SameSite=Strict cookie; nonce CSP; the report is served sandboxed without scripts; bad `Content-Length` is refused; read timeout. |
| Keys | `.env` is replaced atomically; child processes get a scrubbed environment; custom addresses may not be link-local or metadata hosts. |

## Known limits

- Code that runs inside the test process (a hostile patch or repo) can still write its own result files. Exiting early or
  skipping tests is caught (every test that passed before must pass again, and a pass is re-run once in a fresh
  container), but a forger that writes complete, consistent results is not. It can still write its own result files or exit
  early. The gates block the usual spellings; they cannot prove absence. Read the diff before applying.
- Prompt injection from repository text is reduced (a keyed data fence and a warning when text addresses an AI),
  not eliminated.
- A user's own folder is built with network access, because its install is its own code. Only a downloaded link
  gets the locked-down build.
- On Windows the `.env` file mode is whatever the folder's ACL gives it. The cookie is also sent to other
  localhost ports (a local program can see it, a web page cannot read it).
