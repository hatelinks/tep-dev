---
title: Code navigation for terf-firmware
tags: [firmware, tooling, clangd, serena]
---

# Code navigation for terf-firmware

Free, local tooling for symbol search, references and call sites in
`hatelinks/terf-firmware` (ESP-IDF 5.4.1, ESP32-S3, about 2500 translation units).
Everything here is open source and needs no paid plan or server.

Stack, in order of preference:

1. clangd (language server, accurate, needs `compile_commands.json`)
2. Serena (MCP server that gives an MCP client the clangd features as tools)
3. Universal Ctags + cscope (lightweight fallback, no build needed)

## 1. compile_commands.json

clangd and Serena need the exact compiler flags per file. ESP-IDF writes
`build_t_embed/compile_commands.json` during configure; a full build is not needed.

### Option A: generate locally (needs ESP-IDF 5.4.1 on the machine)

```bash
cd terf-firmware
tools/codenav/gen_compile_commands.sh
```

It runs `set-target` and `reconfigure` for `lilygo_t_embed_cc1101`, then symlinks
`compile_commands.json` into the repository root. Override the IDF location with
`ESP_IDF_EXPORT_SCRIPT=/path/to/export.sh`.

### Option B: download the CI result

The workflow `Compile commands` (`.github/workflows/compile-commands.yml`) runs on
every push to `main` and on demand, and publishes the artifact `compile-commands`
(paths normalized, plus generated `config/sdkconfig.h`).

```bash
cd terf-firmware
tools/codenav/fetch_compile_commands.sh
```

Needs an authenticated `gh` and ESP-IDF 5.4.1 installed in `~/esp/esp-idf`
(`IDF_PATH` and `IDF_TOOLS_PATH` are respected). The script rewrites the paths
to your machine.

Regenerate after changing `CMakeLists.txt`, `sdkconfig*` or adding source files.
Generated outputs are git-ignored.

## 2. clangd

The repository ships `.clangd`. It points clangd at `build_t_embed`, strips GCC-only
flags (`-m*`, `-f*`, `-W*`) that clang rejects for Xtensa, and silences related noise.

- VS Code: extension `llvm-vs-code-extensions.vscode-clangd`; disable the
  Microsoft C/C++ IntelliSense to avoid conflicts.
- Query the Xtensa toolchain for system headers:
  `--query-driver=$HOME/.espressif/tools/xtensa-esp-elf/**/bin/xtensa-esp32s3-elf-*`
  (clangd argument; in VS Code add it to `clangd.arguments`).
- Install clangd 18 or newer (`brew install llvm` on macOS).
- First open builds a background index; it takes a few minutes.

Known limits: files generated at build time (not at configure time) are missing until
you do a real build, so some includes show errors. Xtensa-specific inline assembly can
produce stray diagnostics; they are harmless.

## 3. Serena (MCP)

[Serena](https://github.com/oraios/serena) exposes symbol search, references and
symbol-level edits to an MCP client, backed by clangd that it downloads and manages.
It requires `compile_commands.json` in the repository root (section 1).
The repository contains `.serena/project.yml` with `languages: [cpp]`.

### Install (macOS)

```bash
brew install uv            # if uv is missing
uv tool install -p 3.13 serena-agent
serena init
```

Do not install Serena through a plugin marketplace.

### Connect an MCP client

Register the server in your MCP client with this command (per project is recommended; run it from the repository root):

```bash
serena start-mcp-server --project "$(pwd)"
```

For a global entry that works in any project, use `--project-from-cwd` instead.
Pick the Serena `--context` that matches your client (see the Serena docs).
If startup is slow, raise the client's MCP startup timeout (for example `MCP_TIMEOUT=60000`).

### Index once (faster first queries)

```bash
cd terf-firmware
serena project index
serena project health-check
```

### Use from cloud threads

A cloud container has no Xtensa toolchain, but clangd still works from the CI
`compile-commands` artifact: run `tools/codenav/fetch_compile_commands.sh` with
`IDF_PATH` and `IDF_TOOLS_PATH` pointed at any directory (system headers will be
missing, project-level navigation works). Install Serena the same way
(`uv tool install -p 3.13 serena-agent`) and register the same server command in your client.

### Limits

- Files created after the server started are not indexed until reopened or the
  server is restarted.
- Serena rewrites relative paths into `.serena/compile_commands.json`; do not commit it.

## 4. Fallback: Universal Ctags and cscope

No build or toolchain needed. Works on any checkout.

```bash
brew install universal-ctags cscope     # macOS
sudo apt install universal-ctags cscope # Debian/Ubuntu
tools/codenav/gen_tags.sh
```

This writes `tags` and `cscope.out` in the repository root.

```bash
cscope -d                      # interactive; callers: "Find functions calling this function"
cscope -dL -3 furi_thread_alloc   # non-interactive: callers of a symbol
vim -t furi_thread_alloc       # jump to a definition via tags
```

Most editors read `tags` directly (Vim, Neovim, Emacs, VS Code with a ctags extension).
Less precise than clangd: no macro or type resolution, name-based only.

## Quick reference

| Task | Tool |
|------|------|
| Definition, references, rename | clangd or Serena |
| An MCP client navigates code by symbol | Serena |
| No toolchain, quick jump | ctags |
| Who calls function X | Serena (`find_referencing_symbols`) or `cscope -dL -3 X` |
