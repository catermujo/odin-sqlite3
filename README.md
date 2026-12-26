# Odin SQLite

Root package provides typed SQLite helpers:

```odin
import sqlite "vendor/sqlite"
```

- `open` and `open_with_flags` open connections.
- `execute` runs statements with typed `Query_Param` values.
- `query` fills tagged structs into dynamic arrays. Pass `result_allocator` when results must have a lifetime that differs
  from the ambient context allocator.
- `prepare` and `read_all_rows` support manual statement ownership.

Query results own cloned strings and blobs in `result_allocator`. Delete those fields and the result array after use, or
release their shared arena when an arena allocator was supplied.

Raw C bindings live in `vendor/sqlite/raw`:

```odin
import sqlite_raw "vendor/sqlite/raw"
```

Use `SQLITE_LINK=shared`, `static`, or `system` to select the library. Build
scripts clone the official `sqlite/sqlite` source into the ignored `sqlite/`
checkout, generate the amalgamation there, and produce platform-specific
artifacts. No SQLite C source is tracked in this repository.

Native shared and static artifacts are built from SQLite tag `version-3.45.1`, commit
`189e44dfecdc7868bb860dfb5d98eab371318c37`, with `SQLITE_ENABLE_RTREE` and `SQLITE_ENABLE_FTS5`. The build scripts
reject a source checkout whose commit differs from that pin. R*Tree and FTS5 support are therefore available for
spatial and ranked full-text indexes through SQLite's `rtree` and `fts5` virtual-table modules in repository-built
libraries; `SQLITE_LINK=system` depends on the host SQLite build.

Run `python3 build.py` on macOS, Linux, or from an MSVC developer shell on Windows (use `--mode shared`,
`--mode static`, or `--verify-only` as needed). The script rebuilds only the current host architecture. Verify a rebuilt library with
`sqlite_compileoption_used('ENABLE_RTREE')` and `sqlite_compileoption_used('ENABLE_FTS5')`, then create and query both
virtual-table kinds; compile-option flags alone do not prove the modules can execute.

On macOS arm64, verify both locally tracked artifacts after rebuilding:

```sh
cc -O2 -I sqlite test/rtree.c darwin_arm64/sqlite3.darwin.a -o /tmp/sqlite-rtree-static
/tmp/sqlite-rtree-static
cc -O2 -I sqlite test/rtree.c darwin_arm64/libsqlite3.dylib \
  -Wl,-rpath,"$PWD/darwin_arm64" -o /tmp/sqlite-rtree-shared
/tmp/sqlite-rtree-shared
cc -O2 -I sqlite test/fts5.c darwin_arm64/sqlite3.darwin.a -o /tmp/sqlite-fts5-static
/tmp/sqlite-fts5-static
cc -O2 -I sqlite test/fts5.c darwin_arm64/libsqlite3.dylib \
  -Wl,-rpath,"$PWD/darwin_arm64" -o /tmp/sqlite-fts5-shared
/tmp/sqlite-fts5-shared
```

The R*Tree probes print `version=3045001 ENABLE_RTREE=1 query_count=1`; the FTS5 probes print
`version=3045001 ENABLE_FTS5=1 query_count=1`. The tracked macOS arm64 rebuild from the pinned source has these
SHA-256 digests:

```text
8df9f1b58c71776ccae29352d30db60215477245496bd6ae117c77a5846691d9  darwin_arm64/libsqlite3.dylib
b7eca05517b3fce762d02524ffceb23db71fc60b5e8f81a89a0b5cfea56d6a5f  darwin_arm64/sqlite3.darwin.a
```

The tracked Linux x64 libraries were cross-built from the same pinned source. The FTS5 probe was cross-built and
executed in the repository's amd64 production-candidate container:

```text
a00b4c88601226c8fc98e165c3cc04fca105ffe9bbe80c3af84d2a98e66caeb0  linux_x64/libsqlite3.so
e45904eb097c2b36902248a2880ba3179e8e1132dc108a14cfad6d7b896016e7  linux_x64/sqlite3.linux.a
```

The Windows x64 libraries were cross-built from the pinned source and inspected as x86-64 PE/COFF artifacts. They
were not executed on a Windows runtime during this regeneration:

```text
b22f01cf5b1a448866d743d2a4463b52ef7bdee6d47b27d6e593133539a1be40  windows_x64/sqlite3.dll
a8bd590e48d66e4e5d2906d77221694dfc3cef0fcdb0fecd082ffeda00cbc67e  windows_x64/sqlite3.lib
b537dc0d7eecb17ecc7f7f0098e9f5e31810de92cd0104c7ccc1e9b88b0203ab  windows_x64/sqlite3_shared.lib
```

## WebAssembly runtime

`wasm/` contains the unmodified official SQLite 3.45.1 (`3045001`) JavaScript/WASM distribution files required by
the `sqlite3.oo1.OpfsDb` browser adapter. They come from:

```text
https://www.sqlite.org/2024/sqlite-wasm-3450100.zip
SHA-256: d496c97ec66ad1d4f73ef216f7ece611adac94f38f28a97a2f58cb6babe409a6
```

The extracted files and their SHA-256 digests are:

```text
053a9230ce44becbce2782c5efb6c22d00702a70c092d9dd35164881ef926ee3  wasm/sqlite3.js
69c4f043fbae0d35b9068c00c9885367ca739d79f9835be3e1beb8a7b8ae2d9b  wasm/sqlite3.wasm
871905da5666c48bb4e15405d86bb602da7ff819a1b7db6b8f31a38d2b23b76c  wasm/sqlite3-opfs-async-proxy.js
```

To regenerate them, download the pinned archive, verify its archive digest, and extract those three names from
`sqlite-wasm-3450100/jswasm/` into `wasm/` without rewriting them. SQLite dedicates its source code to the public
domain, and the upstream notices remain embedded in the distributed JavaScript files.

The OPFS VFS requires a secure browser context and cross-origin isolation so `SharedArrayBuffer` is available. Serve
`sqlite3-opfs-async-proxy.js` alongside `sqlite3.js` and `sqlite3.wasm`; SQLite loads the proxy in a dedicated Worker.
