#!/usr/bin/env python3
"""Measures blood-vault on computed files. Standard library only; needs both programs in build/.

    python3 tests/bench.py [files, default 20000]
    python3 tests/bench.py --tree DIR      a tree of your own, reported as numbers without names

Cold means an empty vault. The files themselves are in the page cache, because dropping that needs root.
"""
import json, os, platform, random, resource, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VAULT, MAKER = REPO / "build/blood-vault", REPO / "build/fixtures"
base = Path(tempfile.mkdtemp(prefix="blood-vault-bench-"))
env = dict(os.environ, BLOOD_VAULT_HOME=str(base / "vault"), BLOOD_VAULT_LOG_FILE=str(base / "state/usage.jsonl"))


def run(*args):
    """Milliseconds, peak memory in MB, and the answer."""
    start = time.perf_counter()
    p = subprocess.Popen([VAULT, *map(str, args)], stdout=subprocess.PIPE, env=env)
    out = p.stdout.read()
    _, code, used = os.wait4(p.pid, 0)
    took = (time.perf_counter() - start) * 1000
    p.returncode = 0
    assert code == 0, args
    return took, used.ru_maxrss / 1024, json.loads(out)


def many(n, *args):
    got = [run(*(a() if callable(a) else a for a in args)) for _ in range(n)]
    return statistics.median(g[0] for g in got), max(g[1] for g in got)


def spread(xs):
    xs = sorted(xs)
    return f"p50 {xs[len(xs) // 2]:.2f} ms, p95 {xs[int(len(xs) * 0.95)]:.2f} ms"


def row(name, value): print(f"| {name} | {value} |", flush=True)


try:
    own = len(sys.argv) > 2 and sys.argv[1] == "--tree"
    if own: tree = Path(sys.argv[2])
    else:
        tree = base / "files"
        subprocess.run([MAKER, tree], check=True)
        subprocess.run([MAKER, tree, sys.argv[1] if len(sys.argv) > 1 else "20000"], check=True)
    cpu = next((l.split(":")[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), platform.machine())
    print(f"{cpu}, {os.cpu_count()} threads\n\n| What | Result |\n|---|---|")

    colds = []
    for _ in range(3):
        shutil.rmtree(base / "vault", ignore_errors=True)
        colds.append(run("scan", tree))
    took, _, r = sorted(colds, key=lambda c: c[0])[1]
    stats = run("stats")[2]
    row("Files", f"{r['files']:,} ({stats['size'] / 1e6:,.0f} MB)")
    row("Cold scan with content hashes, median of 3", f"{took:,.0f} ms, {r['files'] / took * 1000:,.0f} files/s, peak {max(c[1] for c in colds):.0f} MB")
    took, rss = many(9, "refresh")
    row("Refresh with no change", f"{took:.0f} ms, peak {rss:.0f} MB")
    if not own:
        for i in range(100): (tree / f"many/new_{i}.md").write_text(f"new {i}\n")
        took, rss, r = run("refresh")
        assert r["added"] == 100
        row("Refresh with 100 new files", f"{took:.0f} ms, peak {rss:.0f} MB")
    row("Index", f"{stats['vault_size']['index'] / 1e6:.1f} MB, {stats['vault_size']['index'] / stats['files']:.0f} bytes for each file")

    # Search: one long-lived server, as agents use it, and a new process for each.
    rnd = random.Random(1)
    words = ["rusty", "golden", "helmet", "crate", "walk", "sword", "tree", "door", "engine", "texture", "wood", "metal", "stone"]
    asks = []
    for i in range(400):
        a = {"query": " ".join(rnd.sample(words, rnd.choice((1, 2))))}
        if i % 4 == 1: a["kind"] = ["model"]
        if i % 4 == 2: a["max_width"] = 1024
        if i % 10 == 3: a["query"] = rnd.choice(("hlemet", "goldne", "enigne"))
        asks.append(a)
    server = subprocess.Popen([VAULT, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)

    def call(name, args):
        start = time.perf_counter()
        server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}).encode() + b"\n")
        server.stdin.flush()
        answer = json.loads(server.stdout.readline())
        assert not answer["result"].get("isError"), answer
        return (time.perf_counter() - start) * 1000

    call("search", {"query": "x"})
    times = [call("search", a) for a in asks]
    row("Search through MCP, exact words", spread([t for i, t in enumerate(times) if i % 10 != 3]))
    row("Search through MCP, with a typing mistake", spread([t for i, t in enumerate(times) if i % 10 == 3]))
    server.stdin.close()
    _, _, used = os.wait4(server.pid, 0)
    server.returncode = 0
    row("Peak memory of the MCP server after 401 searches", f"{used.ru_maxrss / 1024:.0f} MB")
    row("Search from the command line, process start included", spread([run("search", a["query"], "--json")[0] for a in asks[:120]]))

    if not own:
        turns = iter(range(1, 10_000))
        for name, path in (("a 512×512 texture", "textures/bricks.png"), ("a textured model of 8,800 triangles", "models/knot.glb")):
            # Another size or turn each time, so the cache does not answer.
            took, rss = many(15, "preview", tree / path, *(("--turn", lambda: next(turns)) if "models" in path else ("--size", lambda: 480 + next(turns))))
            row(f"Picture of {name}, about 512 pixels, not cached", f"{took:.0f} ms, peak {rss:.0f} MB")
        took, _ = many(15, "preview", tree / "models/knot.glb")
        row("The same from the cache", f"{took:.1f} ms")

    def sheet(*more):
        shutil.rmtree(base / "vault/cache/pictures", ignore_errors=True)
        return run("contact-sheet", "--limit", 30, *more)
    for name, more in (("30 models", ["--kind", "model"]), ("30 large images", ["--kind", "image", "--sort", "pixels"])):
        got = [sheet(*more) for _ in range(5)]
        row(f"Contact sheet of {name}, nothing cached", f"{statistics.median(g[0] for g in got):.0f} ms, peak {max(g[1] for g in got):.0f} MB")
        row(f"Contact sheet of {name}, pictures cached", f"{many(5, 'contact-sheet', '--limit', 30, *more)[0]:.0f} ms")
    row("Program", f"{VAULT.stat().st_size / 1e6:.1f} MB, " + ("no libraries beyond libc" if "libc" in subprocess.run(["ldd", VAULT], capture_output=True, text=True).stdout else "static"))
finally:
    shutil.rmtree(base, ignore_errors=True)
