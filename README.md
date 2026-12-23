# blood-vault

A fast, native Linux asset & file indexer, metadata inspector, and preview generator with one shared **MCP + CLI** core written in [Blood](https://github.com/anomalyco/blood).

> Personal experiment — no support or maintenance commitment; external PRs and issues are disabled.

## Goals

- Instant indexing and search across project files and game/creative assets (3D glTF/GLB, textures/images, audio, video, shaders, documents).
- Rich metadata extraction (dimensions, formats, mesh/node/triangle/animation counts for glTF/GLB, audio/video duration & codecs, content hashes, tags) and on-demand visual thumbnails / contact sheets.
- Strictly read-only over indexed roots by default, automatic background refresh, and **both MCP and CLI on one shared Blood core** so both humans and coding agents can find and inspect assets in milliseconds.

## Status

Early exploration (Milestone 1).
