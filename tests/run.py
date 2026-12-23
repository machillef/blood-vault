#!/usr/bin/env python3
"""Integration tests: the built program against computed files. Standard library only.

    ./blood.sh build vault.main -o build/blood-vault
    BLOOD_PKG=fixtures ./blood.sh build fixtures.main -o ../build/fixtures
    python3 tests/run.py [name ...]

Every test has its own copy of the files and its own vault, so all of them run at the same time.
"""
import base64, concurrent.futures, contextlib, hashlib, json, os, random, shutil, stat, struct, subprocess, sys, tempfile, time, traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VAULT, MAKER = REPO / "build/blood-vault", REPO / "build/fixtures"
TESTS = {}


def test(f):
    TESTS[f.__name__] = f
    return f


class Box:
    """A folder of files and a vault for one test."""

    def __init__(self, base, name):
        self.dir = base / name
        self.art = self.dir / "art"
        shutil.copytree(base / "made", self.art, symlinks=True)
        self.env = dict(os.environ, BLOOD_VAULT_HOME=str(self.dir / "vault"))

    def raw(self, *args, stdin=None, env=None):
        return subprocess.run([VAULT, *map(str, args)], input=stdin, capture_output=True, env=env or self.env, timeout=60)

    def ask(self, *args):
        """The JSON answer of a command that must work."""
        p = self.raw(*args, *(["--json"] if args[0] in ("search", "duplicates") else []))
        assert p.returncode == 0, (args, p.returncode, p.stderr[-600:])
        return json.loads(p.stdout)

    def fails(self, *args):
        p = self.raw(*args)
        assert p.returncode == 1, (args, p.returncode, p.stdout[-300:], p.stderr[-300:])
        return p.stderr.decode()

    def mcp(self, calls, env=None):
        """One server for many calls; the answers in order."""
        lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        lines += [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]
        p = self.raw("mcp", stdin="".join(json.dumps(x) + "\n" for x in lines).encode(), env=env)
        got = {x["id"]: x for x in map(json.loads, p.stdout.splitlines())}
        assert p.returncode == 0 and len(got) == len(calls) + 1, (p.returncode, len(got), len(calls), p.stderr[-600:])
        return [got[i + 1]["result"] for i in range(len(calls))]

    def names(self, *args):
        return sorted(os.path.relpath(a["path"], self.art) for a in self.ask("search", *args, "--limit", 1000)["assets"])


def snapshot(top):
    """Everything about a tree except when it was last read."""
    out = {}
    for d, dirs, files in os.walk(top):
        for n in [".", *dirs, *files]:
            p = os.path.join(d, n)
            s = os.lstat(p)
            body = os.readlink(p) if stat.S_ISLNK(s.st_mode) else hashlib.sha256(open(p, "rb").read()).hexdigest() if stat.S_ISREG(s.st_mode) else ""
            out[p] = (s.st_mode, s.st_uid, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink, s.st_ino, body)
    return out


def png_size(b):
    assert b[:8] == b"\x89PNG\r\n\x1a\n", b[:16]
    return struct.unpack(">II", b[16:24])


@test
def facts(b):
    r = b.ask("scan", b.art)
    want = {
        "models/crate.glb": dict(format="GLB", meshes=1, nodes=1, vertices=24, triangles=12, materials=1, textures=1, dimensions=[1.2, 1.2, 1.2]),
        "models/robot.glb": dict(meshes=8, triangles=96, clips=["idle", "walk", "run", "attack"]),
        "models/goblet.obj": dict(format="OBJ", meshes=2, triangles=960, materials=2),
        "models/stairs.obj": dict(triangles=50, vertices=40),
        "textures/bricks.png": dict(format="PNG", width=512, height=512, bits_per_channel=8, alpha=False),
        "textures/planks.jpg": dict(format="JPEG", width=512, height=512, channels=3, alpha=False),
        "textures/marble.webp": dict(format="WebP", width=384, height=384),
        "textures/tiles.bmp": dict(format="BMP", width=256, height=256),
        "textures/ember.tga": dict(format="TGA", width=256, height=256, channels=4),
        "sprites/leaf.png": dict(width=200, height=256, channels=4, alpha=True),
        "audio/chord.wav": dict(format="WAV", seconds=2, sample_rate=44100, sound_channels=2),
        "audio/wind.flac": dict(format="FLAC", seconds=3, sample_rate=32000, sound_channels=1),
        "audio/silence.mp3": dict(format="MP3", sample_rate=44100, seconds=2.612),
        "audio/theme.ogg": dict(format="OGG", seconds=95, sample_rate=48000, sound_channels=2),
        "shaders/water.wgsl": dict(kind="shader", lines=15),
        "docs/readme.md": dict(kind="doc", lines=3),
    }
    wrong = []
    for path, facts in want.items():
        got = b.ask("inspect", b.art / path)
        wrong += [(path, k, v, got.get(k)) for k, v in facts.items() if got.get(k) != v]
    assert not wrong, wrong
    box = b.ask("inspect", "models/stairs.obj")["bounds"]
    assert box["min"][:2] == [-0.6, 0] and box["max"] == [0.6, 1, 1], box
    assert r["files"] == b.ask("stats")["files"]


@test
def damaged_files_are_reported_not_fatal(b):
    b.ask("scan", b.art)
    bad = b.names("--damaged")
    assert {"damaged/" + n for n in ("cut.glb", "cut.png", "cut.wav", "empty.glb", "huge_count.glb", "noise.jpg", "not_a_picture.png")} == set(bad), bad
    for n in os.listdir(b.art / "damaged"):
        got = b.ask("preview", b.art / "damaged" / n, "--size", 64)
        assert max(png_size(open(got["picture"], "rb").read())) == 64
        assert "not_drawn" in got or n == "cut.wav", (n, got)
    # Told again from the cache.
    assert "outside" in b.ask("preview", "damaged/escape.gltf", "--size", 64)["not_drawn"]


@test
def nothing_in_the_sources_changes(b):
    for d, dirs, files in os.walk(b.art):
        for f in files:
            if not os.path.islink(os.path.join(d, f)): os.chmod(os.path.join(d, f), 0o444)
        os.chmod(d, 0o555)
    before = snapshot(b.art)
    try:
        b.ask("scan", b.art, "--all", "--hidden")
        b.ask("refresh")
        b.ask("search", "crate")
        b.ask("tag", "models/crate.glb", "--add", "wood")
        b.ask("contact-sheet", "--limit", 60)
        b.ask("preview", "models/knot.glb")
        b.ask("duplicates")
        for n in ("models/crate.glb", "textures/bricks.png"): b.ask("inspect", n)
        assert snapshot(b.art) == before
    finally:
        for d, _, _ in os.walk(b.art): os.chmod(d, 0o755)


@test
def links(b):
    outside = b.dir / "outside"
    outside.mkdir()
    shutil.copy(b.art / "sprites/hero.png", outside / "far.png")
    (outside / "back").symlink_to(b.art)
    (b.art / "far").symlink_to(outside)
    (b.art / "models/loop").symlink_to("..")
    (b.art / "self").symlink_to("self")
    (b.art / "near.png").symlink_to("textures/bricks.png")
    (b.art / "gone.png").symlink_to("nowhere.png")
    os.mkfifo(b.art / "pipe.png")
    plain = b.ask("scan", b.art)
    assert plain["links_skipped"] == dict(inside=2, outside=1, broken=2), plain
    assert not [n for n in b.names() if "far" in n or "loop/" in n or "near" in n or "pipe" in n]
    followed = b.ask("scan", b.art, "--follow")
    assert followed["files"] == plain["files"] + 1, (plain, followed)
    assert "far/far.png" in b.names()
    # A plain rescan keeps the options of the folder.
    assert b.ask("refresh")["files"] == followed["files"]


@test
def ignored_files(b):
    b.ask("scan", b.art)
    base = b.names()
    assert "old/keep.tmp.png" in base
    assert not {"old/skip.tmp.png", "cache/baked.png", ".hidden/secret.png", "build/main.o"} & set(base), base
    b.ask("scan", b.art, "--all")
    assert {"old/skip.tmp.png", "cache/baked.png"} <= set(b.names())
    b.ask("scan", b.art, "--hidden", "--build")
    assert {".hidden/secret.png", "build/main.o"} <= set(b.names())
    b.ask("scan", b.art, "--ignore", "textures/,*.glb")
    now = b.names()
    assert not [n for n in now if n.startswith("textures/") or n.endswith(".glb")] and "models/stairs.obj" in now


@test
def refresh_reads_only_what_changed(b):
    b.ask("scan", b.art)
    n = b.ask("stats")["files"]
    r = b.ask("refresh")
    assert (r["added"], r["changed"], r["removed"], r["hashed"]) == (0, 0, 0, 0), r
    (b.art / "new.md").write_text("one\ntwo\n")
    (b.art / "docs/readme.md").unlink()
    (b.art / "sprites/hero.png").rename(b.art / "sprites/boss.png")
    # The same size and time, other content: the change time gives it away.
    p = b.art / "data/level.json"
    s = p.stat()
    p.write_text(p.read_text().replace("cave", "city"))
    os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))
    r = b.ask("refresh")
    assert (r["files"], r["added"], r["changed"], r["removed"]) == (n, 2, 1, 2), r
    assert b.ask("inspect", "new.md")["lines"] == 2
    b.fails("inspect", "docs/readme.md")
    # A file that changed after the refresh is read again.
    (b.art / "new.md").write_text("one\ntwo\nthree\n")
    assert b.ask("inspect", "new.md")["lines"] == 3


@test
def exact_copies(b):
    b.ask("scan", b.art, "--all", "--hidden")
    os.link(b.art / "textures/plate.png", b.art / "old/plate_link.png")
    (b.art / "old/edited.png").write_bytes((b.art / "textures/bricks.png").read_bytes()[:-1] + b"x")
    b.ask("refresh")
    groups = {}
    for n in b.names():
        s = os.stat(b.art / n)
        groups.setdefault((s.st_size, hashlib.sha256((b.art / n).read_bytes()).hexdigest()), {}).setdefault(s.st_ino, n)
    want = sorted(sorted(g.values()) for g in groups.values() if len(g) > 1)
    got = sorted(sorted(os.path.relpath(p, b.art) for p in g["paths"]) for g in b.ask("duplicates")["groups"])
    assert got == want and len(want) == 1 and len(want[0]) == 6, (got, want)
    # When the copies go, so does the mark.
    for n in want[0]:
        if n != "textures/bricks.png": (b.art / n).unlink()
    b.ask("refresh")
    assert b.ask("duplicates")["total"] == 0 and b.names("--duplicates") == []


@test
def filters(b):
    b.ask("scan", b.art)
    everything = b.ask("search", "--limit", 1000)["assets"]
    rel = lambda a: os.path.relpath(a["path"], b.art)
    where = lambda f: sorted(rel(a) for a in everything if f(a))
    for args, f in [
        (["--kind", "model"], lambda a: a["kind"] == "model"),
        (["--kind", "image,audio"], lambda a: a["kind"] in ("image", "audio")),
        (["--ext", "png,.TGA"], lambda a: a["path"].endswith((".png", ".tga"))),
        (["--min-width", 300, "--max-height", 300], lambda a: a.get("width", 0) >= 300 and a["height"] <= 300),
        (["--min-triangles", 500], lambda a: a.get("triangles", 0) >= 500),
        (["--max-triangles", 100], lambda a: 0 < a.get("triangles", 0) <= 100),
        (["--min-size", "100KB"], lambda a: a["size"] >= 102400),
        (["--min-seconds", 2.5], lambda a: a.get("seconds", 0) >= 2.5),
        (["--animated"], lambda a: a.get("clips")),
        (["--under", b.art / "old"], lambda a: rel(a).startswith("old/")),
        (["--under", b.art / "ol"], lambda a: False),
        (["bricks"], lambda a: "bricks" in a["path"]),
        (["walk"], lambda a: "walk" in a.get("clips", [])),
        (["textures/", "plate"], lambda a: rel(a) == "textures/plate.png"),
    ]:
        assert b.names(*args) == where(f), (args, b.names(*args), where(f))
    sizes = [a["size"] for a in b.ask("search", "--sort", "size", "--limit", 9)["assets"]]
    assert sizes == sorted((a["size"] for a in everything), reverse=True)[:9]
    pages = [rel(a) for o in range(0, len(everything), 7) for a in b.ask("search", "--offset", o, "--limit", 7)["assets"]]
    assert pages == [rel(a) for a in everything]
    r = b.ask("search", "brciks")
    assert r["note"] and all("bricks" in a["path"] for a in r["assets"]) and r["total"] == 3
    assert b.ask("search", "qqqqqq")["total"] == 0
    assert b.names("--within", "1h") == where(lambda a: True)
    os.utime(b.art / "docs/readme.md", (1e9, 1e9))
    b.ask("refresh")
    assert "docs/readme.md" not in b.names("--within", "1h")


@test
def tags_live_in_the_vault(b):
    b.ask("scan", b.art)
    b.ask("tag", "models/robot.glb", "models/gear.glb", "--add", "steel,for later")
    assert b.names("--tags", "steel") == ["models/gear.glb", "models/robot.glb"] == b.names("steel")
    b.ask("tag", "models/robot.glb", "--remove", "steel")
    assert b.names("--tags", "steel,for later") == ["models/gear.glb"]
    assert b.ask("stats")["tags"] == {"for later": 2, "steel": 1}
    shutil.rmtree(b.dir / "vault/cache")
    b.ask("refresh")
    assert b.names("--tags", "steel") == ["models/gear.glb"]
    b.fails("tag", "models/robot.glb")
    b.fails("tag", "no/such.glb", "--add", "x")


@test
def private_files(b):
    old = os.umask(0)
    try:
        b.ask("scan", b.art)
        b.ask("contact-sheet", "--limit", 4)
        b.ask("tag", "models/robot.glb", "--add", "x")
    finally:
        os.umask(old)
    for d, dirs, files in os.walk(b.dir / "vault"):
        assert stat.S_IMODE(os.stat(d).st_mode) == 0o700, d
        for f in files: assert stat.S_IMODE(os.stat(os.path.join(d, f)).st_mode) == 0o600, f
    env = {k: v for k, v in b.env.items() if k != "BLOOD_VAULT_HOME"} | dict(XDG_DATA_HOME=str(b.dir / "d"), XDG_CACHE_HOME=str(b.dir / "c"))
    assert b.raw("scan", b.art, env=env).returncode == 0
    assert (b.dir / "d/blood-vault/vault.json").exists() and (b.dir / "c/blood-vault/index.bv").exists()


@test
def command_line_and_mcp_agree(b):
    b.ask("scan", b.art)
    calls = [
        ("search", {"query": "bricks"}, ["search", "bricks", "--json"]),
        ("search", {"kind": ["model"], "sort": "triangles", "limit": 3, "min_triangles": 100}, ["search", "--kind", "model", "--sort", "triangles", "--limit", 3, "--min-triangles", 100, "--json"]),
        ("search", {"query": "zzzz"}, ["search", "zzzz", "--json"]),
        ("inspect", {"path": "models/robot.glb"}, ["inspect", "models/robot.glb"]),
        ("tag", {"paths": ["models/robot.glb"], "add": ["a", "b"]}, ["tag", "models/robot.glb", "--add", "a,b"]),
        ("duplicates", {}, ["duplicates", "--json"]),
        ("preview", {"path": "models/robot.glb", "size": 128, "turn": 90}, ["preview", "models/robot.glb", "--size", 128, "--turn", 90]),
        ("contact-sheet", {"kind": ["model"], "limit": 6, "cell": 96}, ["contact-sheet", "--kind", "model", "--limit", 6, "--cell", 96]),
        ("stats", {}, ["stats"]),
        ("scan", {"roots": [str(b.art)], "ignore": ["old/"]}, ["scan", b.art, "--ignore", "old/"]),
        ("refresh", {}, ["refresh"]),
        ("inspect", {"path": "nope.png"}, ["inspect", "nope.png"]),
        ("inspect", {}, ["inspect"]),
        ("search", {"limit": "many"}, ["search", "--limit", "many"]),
        ("search", {"kind": ["dog"]}, ["search", "--kind", "dog"]),
        ("scan", {"roots": ["/no/such/folder"]}, ["scan", "/no/such/folder"]),
    ]
    # Twice, so that both sides see the same state.
    b.mcp([(n, a) for n, a, _ in calls])
    b.ask("scan", b.art)
    volatile = lambda v: {k: volatile(x) for k, x in v.items() if k not in ("ms", "at", "last_refresh", "added", "removed", "changed", "hashed")} if isinstance(v, dict) else v
    pictures = 0
    for name, args, line in calls:
        answer = b.mcp([(name, args)])[0]
        p = b.raw(*line)
        assert (p.returncode == 1) == bool(answer.get("isError")), (line, p.returncode, answer)
        if p.returncode:
            says = json.loads(answer["content"][0]["text"])["error"]["says"]
            assert name == "search" and "limit" in args or says in p.stderr.decode(), (says, p.stderr)
            continue
        assert volatile(json.loads(p.stdout)) == volatile(json.loads(answer["content"][0]["text"])), (line, p.stdout[:400], answer)
        for c in answer["content"][1:]:
            assert c["type"] == "image" and png_size(base64.b64decode(c["data"])) and c["mimeType"] == "image/png"
            pictures += 1
    assert pictures == 2
    lines = b.raw("mcp", stdin=b'{"jsonrpc":"2.0","id":"a","method":"tools/list"}\nnot json\n[]\n{"jsonrpc":"2.0","id":2,"method":"no/such"}\n\n{"jsonrpc":"2.0","id":3,"method":"ping"}').stdout.splitlines()
    got = [json.loads(x) for x in lines]
    tools = {t["name"]: t for t in got[0]["result"]["tools"]}
    assert set(tools) == {"scan", "refresh", "search", "inspect", "preview", "contact-sheet", "duplicates", "tag", "stats"}
    assert [g.get("error", {}).get("code") for g in got[1:]] == [-32700, -32600, -32601, None], got[1:]
    usage = b.raw("help").stdout.decode()
    for n, t in tools.items():
        shown = b.raw(n, "--help").stdout.decode()
        assert n in usage and all(k.replace("_", "-") in shown.lower() for k in t["inputSchema"]["properties"]), n


@test
def pictures(b):
    b.ask("scan", b.art)
    out = b.dir / "x.png"
    for n in ("models/crate.glb", "models/goblet.obj", "models/lantern.glb", "textures/ember.tga", "textures/marble.webp", "textures/tiles.bmp", "audio/wind.flac", "audio/chord.wav", "shaders/water.wgsl"):
        got = b.ask("preview", n, "--size", 200, "--out", out)
        body = out.read_bytes()
        assert max(png_size(body)) == 200 and len(body) > 1000 and "not_drawn" not in got, (n, len(body), got)
    first = b.ask("preview", "models/crate.glb", "--size", 200)["picture"]
    one = open(first, "rb").read()
    assert open(b.ask("preview", "models/crate.glb", "--size", 200, "--turn", 45)["picture"], "rb").read() != one
    # A new file under an old name gets a new picture, without a refresh.
    shutil.copy(b.art / "models/gear.glb", b.art / "models/crate.glb")
    assert open(b.ask("preview", "models/crate.glb", "--size", 200)["picture"], "rb").read() != one
    s = b.ask("contact-sheet", "--kind", "model,image", "--limit", 12, "--columns", 4, "--cell", 100, "--out", out)
    assert s["shown"] == 12 and png_size(out.read_bytes()) == (s["width"], s["height"])
    assert [a["number"] for a in b.ask("contact-sheet", "--offset", 12, "--limit", 3, "--cell", 64)["assets"]] == [13, 14, 15]


@test
def pictures_never_land_in_the_sources(b):
    b.ask("scan", b.art)
    (b.dir / "door").symlink_to(b.art)
    before = snapshot(b.art)
    for out in (b.art / "x.png", b.art / "models/../x.png", b.dir / "door/x.png", b.dir / "door/models/crate.glb"):
        b.fails("preview", "models/crate.glb", "--out", out)
        b.fails("contact-sheet", "--limit", 2, "--out", out)
    (b.dir / "link.png").symlink_to(b.art / "textures/bricks.png")
    b.raw("preview", "models/crate.glb", "--out", b.dir / "link.png")
    assert snapshot(b.art) == before


@test
def a_folder_that_is_away_keeps_its_records(b):
    b.ask("scan", b.art)
    n = b.ask("stats")["files"]
    b.art.rename(b.dir / "unplugged")
    assert b.ask("refresh")["files"] == n
    assert b.ask("search", "robot")["total"] == 1
    (b.dir / "unplugged").rename(b.art)
    r = b.ask("refresh")
    assert (r["files"], r["added"], r["removed"]) == (n, 0, 0), r
    b.ask("scan", b.art, "--forget")
    assert b.ask("stats")["files"] == 0


@test
def many_folders(b):
    two = b.dir / "two"
    shutil.copytree(b.art / "models", two / "models")
    b.ask("scan", b.art, two)
    assert "end in" in b.fails("inspect", "models/robot.glb")
    assert b.ask("inspect", two / "models/robot.glb")["root"] == str(two)
    b.fails("scan", b.art / "models")
    assert b.ask("search", "robot", "--under", two)["total"] == 1
    b.ask("scan", two, "--forget")
    assert b.ask("search", "robot")["total"] == 1


@test
def hostile_names(b):
    names = ["with space.png", "new\nline.png", "-dash.png", "--kind.png", "Ελλάδα.png", "日本.png", "quote\"'.png", "tab\t.png", "$(x).png", "%2e.png", "a" * 250 + ".png"]
    odd = b.dir / "odd"
    odd.mkdir()
    for n in names: shutil.copy(b.art / "sprites/hero.png", odd / n)
    deep = odd / "/".join(["d" * 40] * 30)
    deep.mkdir(parents=True)
    (deep / "deep.png").write_bytes((b.art / "sprites/hero.png").read_bytes())
    with open(os.fsencode(odd) + b"/bad\xff.png", "wb") as f: f.write(b"x")
    b.ask("scan", odd)
    got = {os.path.basename(a["path"]) for a in b.ask("search", "--limit", 100)["assets"]}
    assert set(names) | {"deep.png"} <= got, set(names) - got
    for n in names: assert b.ask("inspect", odd / n)["width"] == 12
    assert b.ask("search", "ελλάδα")["total"] == 1
    b.ask("contact-sheet", "--cell", 64)
    for q in ("x" * 5000, "é" * 300, "a/b/../c", "\\", "*", "\0"[:0] or "[", "x " * 400): b.ask("search", q)
    # The plain list has one line for each file.
    assert len(b.raw("search", "--limit", 100).stdout.decode().strip().split("\n")) == len(got) + 1


@test
def a_broken_vault(b):
    b.ask("scan", b.art)
    n = b.ask("stats")["files"]
    index = b.dir / "vault/cache/index.bv"
    whole = index.read_bytes()
    rnd = random.Random(5)
    for i in range(40):
        bad = bytearray(whole)
        if i % 2: bad = bad[:rnd.randrange(len(bad))]
        else:
            for _ in range(6): bad[rnd.randrange(len(bad))] = rnd.randrange(256)
        index.write_bytes(bad)
        for line in (["search", "robot"], ["duplicates"], ["stats"]):
            assert b.raw(*line).returncode in (0, 1), (i, line, b.raw(*line))
    index.write_bytes(b"junk")
    assert b.ask("refresh")["files"] == n and b.ask("search", "robot")["total"] == 1
    state = b.dir / "vault/vault.json"
    state.write_text("{ broken")
    b.fails("scan", b.art)
    assert state.read_text() == "{ broken"


@test
def at_the_same_time(b):
    b.ask("scan", b.art)
    n = b.ask("stats")["files"]
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        jobs = [pool.submit(b.raw, *(["refresh"] if i % 3 == 0 else ["search", "robot", "--json"] if i % 3 == 1 else ["contact-sheet", "--limit", 6, "--cell", 64])) for i in range(45)]
        for i, j in enumerate(jobs):
            p = j.result()
            if i % 3 == 0: assert p.returncode == 0 or b"busy" in p.stderr or b"another" in p.stderr, p.stderr
            else: assert p.returncode == 0, p.stderr
            if i % 3 == 1: assert json.loads(p.stdout)["total"] == 1
    # Tags wait for each other, so none is lost.
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for p in pool.map(lambda i: b.raw("tag", "models/robot.glb", "--add", f"t{i}"), range(16)): assert p.returncode == 0, p.stderr
    assert len(b.ask("inspect", "models/robot.glb")["tags"]) == 16
    assert b.ask("refresh")["files"] == n


@test
def video_through_ffprobe(b):
    tools = b.dir / "bin"
    tools.mkdir()
    (b.art / "clip.mp4").write_bytes(b"\0\0\0\x18ftypmp42" + bytes(100))
    b.env["PATH"] = str(tools)
    b.ask("scan", b.art)
    assert "ffprobe" in b.ask("inspect", "clip.mp4")["note"]
    probe = tools / "ffprobe"
    probe.write_text("#!/bin/sh\necho '" + json.dumps({"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1280, "height": 720}, {"codec_type": "audio", "sample_rate": "48000", "channels": 2}], "format": {"duration": "12.5"}}) + "'\n")
    probe.chmod(0o755)
    os.utime(b.art / "clip.mp4")
    b.ask("refresh")
    got = b.ask("inspect", "clip.mp4")
    assert (got["width"], got["height"], got["seconds"], got["sample_rate"]) == (1280, 720, 12.5, 48000), got


def fuzz(b, seed):
    """Random damage to every kind of file must never stop the program."""
    rnd = random.Random(seed)
    whole = [p for d in ("models", "textures", "sprites", "audio") for p in sorted((b.art / d).iterdir()) if p.stat().st_size < 400_000]
    pit = b.dir / "pit"
    pit.mkdir()
    for i in range(240):
        p = whole[i % len(whole)]
        body = bytearray(p.read_bytes())
        # Most damage goes where the sizes and counts are.
        reach = len(body) if i % 3 == 0 else min(len(body), 2500)
        for _ in range(rnd.choice((1, 2, 8, 40))):
            k = rnd.randrange(reach)
            body[k] = rnd.choice((0, 1, 255, 127, 128, rnd.randrange(256), body[k] ^ (1 << rnd.randrange(8)), ord("9")))
        if i % 5 == 0: body = body[:rnd.randrange(1, len(body))]
        (pit / f"{i:03}_{p.name}").write_bytes(body)
    assert b.ask("scan", pit)["files"] == 240
    for r in b.mcp([("preview", {"path": str(p), "size": 48}) for p in sorted(pit.iterdir())]):
        assert r["content"][0]["type"] == "text"


for s in range(4): TESTS[f"damage_{s}"] = lambda b, s=s: fuzz(b, s)


def main():
    names = sys.argv[1:] or list(TESTS)
    base = Path(tempfile.mkdtemp(prefix="blood-vault-test-"))
    subprocess.run([MAKER, base / "made"], check=True)
    failed = []

    def one(name):
        start = time.time()
        try:
            TESTS[name](Box(base, name))
            return name, time.time() - start, None
        except Exception:
            return name, time.time() - start, traceback.format_exc()

    with concurrent.futures.ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
        for name, took, bad in pool.map(one, names):
            print(f"{'FAIL' if bad else 'ok  '} {name} ({took:.1f} s)")
            if bad: failed.append(name); print(bad)
    shutil.rmtree(base, ignore_errors=True)
    print(f"{len(names) - len(failed)} of {len(names)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
