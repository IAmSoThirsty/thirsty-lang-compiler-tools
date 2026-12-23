# Thirsty-Lang Compiler Tools

An executable toolkit for **Thirsty-Lang 0.9.25**. It exposes the release's real
lexer and parser, then lowers a checked subset into its own typed intermediate
representation. Independent passes fold safe constants and propagate immutable
values. It emits normalized Thirsty-Lang and uses the release's own backend for
**TARL-bound Node artifacts**. It never asks that backend to remove governance.

| Capability | Interface |
| --- | --- |
| Lexical and syntactic inspection | Token spans and reference AST, including function syntax. |
| Semantic analysis | Typed IR, lexical scope, type diagnostics, admission checks, and effect disclosure. |
| Optimization | Level 0 preserves expressions, level 1 folds safe constants, and level 2 also propagates immutable values. No branch or output effect is removed. |
| Code generation | Normalized Thirsty-Lang source; optional Node bundle and policy manifest. |
| Source mapping | Normalized source lines and composed Node ranges map back to original statement spans. |
| Errors | Structured lexical, parser, typing, target, and backend refusals. |

## Run the example

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
tl-compile inspect fixtures/release.thirsty --view tokens
tl-compile inspect fixtures/release.thirsty --view ast
tl-compile inspect fixtures/release.thirsty --view ir
tl-compile diagnose fixtures/release.thirsty
tl-compile build fixtures/release.thirsty --target node --opt 2 \
  --policy fixtures/allow.tarl --out artifacts
thirsty run-js artifacts/entry.js --policy artifacts/policy.tarl --authority example
```

Expected output is “release ready” and “20.” Repeat the build in a new output
directory with the deny policy; execution refuses stdout. A Node artifact will
also refuse a policy different from the one bound at build time. Bare Node
cannot run the governed output; use the official broker. To emit just source,
use the thirsty target and run it with the pinned interpreter and TARL policy.

## Scope and proof

Lowering admits exact-range Int, Bool, printable ASCII String, immutable
bindings, typed arithmetic and comparisons, Boolean branches, and explicit
governed stdout. The reference parser can inspect a broader language; dynamic
calls, imports, functions, mutation and other effects are refused by codegen.
Function code generation remains pending in the ledger; it is not silently
retired. LLVM, WASM and standalone JavaScript are not targets here. Source maps
reach original statement spans rather than exact source expression columns.

This is downstream tooling, not a replacement interpreter or machine compiler.
Optimization preserves the admitted values and effect structure exercised in
the tests. It does not promise identical step counts, timing, or behavior with
a tight runtime budget. The verified host is Linux with Node 24. Build hashes
are reproducibility evidence, not signatures or production approval.

```sh
python tests/verify.py --runtime "$(command -v thirsty)"
```

[Compiler contract](contracts/compiler.md) · [Feature ledger](feature-ledger.json) ·
[Evidence](evidence/)

MIT. See [LICENSE](LICENSE).
