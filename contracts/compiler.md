# Compiler and target contract

## Input and views

The toolkit accepts up to 32,768 UTF-8 bytes and up to 4,096 tokens. Lexical
and AST positions come from the pinned 0.9.25 frontend. Token lexemes are
decoded for string literals, but spans still identify their original source
locations. All views are JSON. Coordinates are one-based, including the
frontend's end coordinates. Inspection does not run code or resolve imports.
The compiler checks admitted nodes before calling the reference checker and
does not handle a transitive source graph.

Diagnosis returns stage, code, message, span, and severity. Successful
diagnosis lists potential stdout effects by original span and branch path.
This is static disclosure, not permission.

## Lowering and passes

The independent IR represents bindings, expression evaluation, branches,
and stdout. Every expression has a span and a resolved type. Scope is lexical;
shadowing, uninitialized bindings, and mutability are refused. Exact integer
values are bounded to ±(2^53−1), including intermediate results. Unsupported
values or operations are refused. Constant folding and immutable-value
propagation do not eliminate branches or output statements. Both branches
are always checked, including statically unreachable ones.

## Targets and artifacts

The thirsty target emits normalized source. Its hash does not bind a runtime
policy; run it through the pinned interpreter to enforce your chosen policy.
The node target calls the exact 0.9.25 backend with an explicit TARL policy.
The official broker validates artifact binding and enforces policy at runtime.
Unsupported targets produce no lossy fallback. An existing output directory
is never overwritten. A new directory lacking a build receipt is incomplete;
the receipt is placed last.

The source map records input and generated hashes. Normalized source lines
link to original statement spans. Node ranges are composed with the
reference backend's own map; the bound artifact is not rewritten. The typed
IR and build receipt expose the actual optimized representation, effect
footprint, artifact digests and optimization counts. They are not production
signatures, a sandbox, or approval evidence.
