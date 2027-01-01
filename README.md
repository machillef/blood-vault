# blood-vault

A fast, native Linux indexer, inspector and previewer for asset files: textures, 3D models, sounds, shaders, documents. One program, written in [Blood](https://github.com/anomalyco/blood), is both a command line tool and an MCP server for coding agents.

> Personal experiment. No support or maintenance commitment; external PRs and issues are disabled.

![A contact sheet with models, textures, sounds and shaders](docs/showcase.png)

Everything on this sheet is computed by [`fixtures/main.blood`](fixtures/main.blood) and drawn by `blood-vault contact-sheet` on the CPU.

- **Finds** files by words in paths, animation clip names and tags, forgives typing mistakes, and filters by kind, size in pixels, triangles, length, age, copies and more.
- **Knows** the size, channels and bit depth of images; meshes, nodes, vertices, triangles, materials, clip names and bounds of glTF, GLB and OBJ; the length, rate and channels of WAV, FLAC, OGG and MP3; the lines of text files; and exact copies by content hash.
- **Shows** any of it as a PNG without a GPU, alone or as a numbered contact sheet that a person or an agent can look over at once.
- **Only reads** the folders it indexes. Its index, pictures and tags live in its own private folder.

## Build

Needs Blood 0.0.30 and what it needs to link programs.

```sh
./blood.sh pkg fetch
./blood.sh build vault.main --offline --frozen -o build/blood-vault
install -Dm755 build/blood-vault ~/.local/bin/blood-vault
```

`pkg fetch` installs the versions in `package.lock`, including the two [Needle](NOTICE.md) decoders. Builds then work offline. `blood.sh` runs the compiler with a memory cap where systemd allows it. `BLOOD` names another compiler, and `BLOOD_ENV` a file to source first.

## Use

```sh
blood-vault scan ~/art ~/game                     # add folders and index them
blood-vault search rusty helmet --kind model
blood-vault search --kind image --min-width 2048 --sort size
blood-vault inspect props/crate.glb               # a unique ending of the path is enough
blood-vault preview props/crate.glb --turn 90 --out crate.png
blood-vault contact-sheet trees --out trees.png
blood-vault duplicates
blood-vault tag props/crate.glb --add wood,done
blood-vault refresh                               # opens only new and changed files
blood-vault usage --days 7                        # which commands ran, how long they took, how they failed
```

`blood-vault COMMAND --help` lists every argument. Answers are JSON; `search` and `duplicates` print lines unless `--json` is given.

`preview` and `contact-sheet` draw glTF and GLB models with `KHR_draco_mesh_compression` (Draco 2.2), `EXT_meshopt_compression` or `KHR_meshopt_compression`. They decode geometry in memory when drawing. Scans and `inspect` use the JSON counts and bounds for these models; a rotated or skinned model can report `bounds are rough`. A damaged or oversized stream gets a card with a `not_drawn` reason.

Companion files must stay inside the indexed folder, or inside the model's folder for a direct path outside the index. `preview --out` also protects the model's buffers and textures from being overwritten, including on cache hits.

Hidden files, what `.gitignore` names, and build output are left out; `--hidden`, `--all` and `--build` bring them in, and `--ignore` leaves out more. Symbolic links are skipped and counted; `--follow` follows those that lead out of the folder, once each, so loops end.

### As an MCP server

`blood-vault mcp` speaks MCP on stdin and stdout, for example:

```sh
claude mcp add blood-vault -- ~/.local/bin/blood-vault mcp
```

The tools are the commands above with the same arguments and the same JSON. Both come from one table in [`src/tools.blood`](src/tools.blood) and one function in [`src/ops.blood`](src/ops.blood). `preview` and `contact-sheet` also return the picture itself.

### Automatic refresh

[`systemd/`](systemd) holds a user service and a timer. They expect the program in `~/.local/bin` and a first `scan` done by hand:

```sh
cp systemd/blood-vault-refresh.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now blood-vault-refresh.timer
```

## Where things are

| What | Where |
|---|---|
| Folders, their options, tags | `$XDG_DATA_HOME/blood-vault/vault.json` |
| Index, cached pictures (512 MB at most after a refresh) | `$XDG_CACHE_HOME/blood-vault/` |
| Usage record | `$XDG_STATE_HOME/blood-vault/usage.jsonl` |

`BLOOD_VAULT_HOME` puts the first two in one folder. Folders have mode 0700 and files 0600. The cache can be deleted at any time; `refresh` builds it again.

### The usage record

Every command, from the command line or through MCP, adds one line that stays on this machine:

```json
{"ts":1700000000123,"tool":"blood-vault","surface":"mcp","cmd":"search","ms":2,"ok":true,"err":"","count":14}
```

`err` is a code such as `no_asset` or `bad_argument`, and `count` the number of matches or files, 0 for commands without one. Paths, search words, tags and unknown command names are never written. `usage` adds the lines up. `BLOOD_VAULT_NO_LOG=1` turns the record off, as the timer's service does, and `BLOOD_VAULT_LOG_FILE` names another file. A record that cannot be written never stops a command. Nothing trims it: a thousand calls take about 120 KB, and it can be deleted at any time.

## Speed

20,043 computed files on an Intel(R) Core(TM) i5-10500T CPU @ 2.30GHz, 12 threads, from `python3 tests/bench.py`. The files are small and in the page cache, so a first scan of large files on a cold disk takes longer.

| What | Result |
|---|---|
| Files | 20,043 (25 MB) |
| Cold scan with content hashes, median of 3 | 89 ms, 225,526 files/s, peak 29 MB |
| Refresh with no change | 32 ms, peak 23 MB |
| Refresh with 100 new files | 43 ms, peak 30 MB |
| Index | 5.5 MB, 274 bytes for each file |
| Search through MCP, exact words | p50 1.27 ms, p95 9.58 ms |
| Search through MCP, with a typing mistake | p50 11.17 ms, p95 13.57 ms |
| Peak memory of the MCP server after 401 searches | 16 MB |
| Search from the command line, process start included | p50 2.09 ms, p95 13.22 ms |
| Picture of a 512×512 texture, about 512 pixels, not cached | 17 ms, peak 16 MB |
| Picture of a textured model of 8,800 triangles, about 512 pixels, not cached | 128 ms, peak 28 MB |
| The same from the cache | 1.0 ms |
| Contact sheet of 30 models, nothing cached | 314 ms, peak 65 MB |
| Contact sheet of 30 models, pictures cached | 69 ms |
| Contact sheet of 30 large images, nothing cached | 103 ms, peak 37 MB |
| Contact sheet of 30 large images, pictures cached | 88 ms |
| Program | 3.1 MB, no libraries beyond libc |

## Tests

```sh
./blood.sh test                                   # the pure parts
BLOOD_PKG=fixtures ./blood.sh build fixtures.main -o ../build/fixtures
python3 tests/run.py                              # the program against computed files
```

For the compressed model checks alone, run `python3 tests/run.py compressed_models shared_meshopt_view draco_attribute_ids bad_compressed_models compressed_companions`. They compare previews with plain geometry, check a mixed contact sheet, exercise corrupt and oversized streams, and verify companion file handling.

`tests/run.py` covers damaged files (960 with random damage), link loops, copies, filters, private modes, a damaged index, small models that name large files, edits that keep size and time, pictures aimed at sources through links, commands at the same time, what the usage record holds and that it never gets in the way, equal answers from the command line and MCP, and that no source file changes in content, mode, owner or times other than the time of last access.

## Limits

- Models show their rest pose. Sparse glTF accessors are not supported.
- WAV works with whole numbers, floats, A-law and mu-law. Other codings such as ADPCM are named, and get a card. So do OGG and MP3.
- A model has a 512 MiB load budget for files, geometry and textures. It includes compressed bytes, whole decoded meshopt views and an allowance for Draco's working memory. A larger one gets a card that says so.
- SVG, video and fonts get no picture of their own.
- Video sizes and lengths need `ffprobe` on the `PATH`. Everything else works without it.
- Tags belong to a path, so a moved or renamed file loses them.
- Names that are not UTF-8 are left out. Letters outside ASCII are drawn as a box on sheets, but searched and reported in full.
- There is no file watcher; the timer or `refresh` picks up changes. `inspect`, `preview` and `contact-sheet` always read the file as it is now, and for a picture of a model also the files that it names.
- Facts of a model come from its own file at the last refresh. An edit to a buffer or material file that it names redraws the picture but does not update its bounds or counts.
- Reading files can change their time of last access, as with any program, depending on how the disk is mounted.

## Licence

MIT. All test assets are computed, and the label font is drawn for this project. See [NOTICE.md](NOTICE.md) for the decoder licences to include with binary distributions.
