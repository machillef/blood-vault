# blood-vault Agent Instructions

## Project Goal

Build a fast, native Linux asset & file indexer, inspector, and previewer in Blood with **both MCP and CLI on one shared core**.

## Architecture Rules

- Keep indexed source trees **strictly read-only** by default — never mutate or lock user project directories during indexing or querying.
- Expose **both MCP and CLI** over the exact same Blood core operations and schema — never duplicate query/filter/metadata logic between CLI and MCP.
- Design for automatic operation (incremental watch/refresh, predictable cache paths, fast cold/warm query latency, low RSS).
- Keep all tests reproducible using synthetic/procedural fixtures inside the repo.

## Public Repository Hygiene (Strict)

This is a **public** GitHub repository:
- **Never commit** personal emails, usernames/home paths, LAN IPs, private hostnames, secrets, API tokens, real user directory listings, or private notes.
- Keep repo-local `git config user.email` set to a GitHub noreply address (`13318164+machillef@users.noreply.github.com`).
- Commit **only** original, synthetic, or CC0/redistributable test fixtures (document any third-party CC0 credits in `CREDITS.md`). Keep binary fixtures tiny.
- Never add self-hosted GitHub Actions runners or unsafe `pull_request_target` workflows.
- Never commit `.claude/`, `.agents/`, scratchpads, index databases, or temporary cache files.
