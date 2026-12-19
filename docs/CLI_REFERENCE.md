# SPD Headless CLI Reference

The supported command is `split-probe-headless`. It runs the same preparation,
scientific worker, verification, and export contracts used by the product. It
does not expose the historical research run manager.

## Identity

```bash
split-probe-headless --identity
```

This prints a JSON event containing the admitted source identity. Use it when
creating a request because `package_sha256` must match the executing package.

## Execute a request

```bash
split-probe-headless \
  --request /absolute/request.json \
  --workspace /absolute/new/attempt-workspace \
  --attempt-id target-a-001 \
  --timeout 600
```

All three path/identity arguments are required. The workspace must not already
exist, its parent must be owned by the current user and not group/world
writable, and the attempt ID must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,127}`.

The request schema is `SPD_HEADLESS_REQUEST_V1`. A request contains the admitted
package digest, prepared target records, a frozen preparation object, the
absolute asset-database source and checksum, absolute reference-file identities,
and exact executable identities for the required scientific tools. Requests
are normally produced from a configured GUI workflow; hand-editing hashes or
tool paths invalidates the request.

## Verify a completed receipt

```bash
split-probe-headless --verify-status /absolute/attempt-workspace/complete_status.json
```

Verification checks source identity, run context, scientific completion,
selected results, exports, and recorded artifact hashes.

## Exit codes

| Code | Meaning |
| ---: | --- |
| 0 | `COMPLETE_VERIFIED` or qualified `COMPLETE_ZERO` |
| 10 | technical worker failure |
| 11 | timeout; cleanup was attempted and the run is deferred |
| 12 | cancelled |
| 13 | blocked validation or refused receipt |
| 14 | incomplete export |

Events are emitted as JSON lines on standard output. Preserve the final status,
worker log, request, context, and provenance artifacts together.
