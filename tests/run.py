#!/usr/bin/env python3
"""Integration tests: the built program against computed files. Standard library only.

    ./blood.sh build vault.main -o build/blood-vault
    BLOOD_PKG=fixtures ./blood.sh build fixtures.main -o ../build/fixtures
    python3 tests/run.py [name ...]

Every test has its own copy of the files and its own vault, so all of them run at the same time.
"""
import base64, concurrent.futures, fcntl, hashlib, json, os, random, resource, shutil, stat, struct, subprocess, sys, tempfile, time, traceback, zlib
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
        self.log = self.dir / "state/usage.jsonl"
        self.env = dict(os.environ, BLOOD_VAULT_HOME=str(self.dir / "vault"), BLOOD_VAULT_LOG_FILE=str(self.log))
        self.env.pop("BLOOD_VAULT_NO_LOG", None)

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


# Two bytes for the last letter, a letter alone, no number, no unit, and what floats call numbers.
BAD_TIMES = ["7д", "д", "7日", "d", "7", "-1d", "7dd", "nand", "infd"]


@test
def a_bad_time_is_refused(b):
    b.ask("scan", b.art)
    for x in BAD_TIMES: assert f'"within" cannot be "{x}"' in b.fails("search", "--within", x), x


@test
def the_server_goes_on_after_a_bad_time(b):
    b.ask("scan", b.art)
    # One server gets them all, with a good request after each.
    got = b.mcp([c for x in BAD_TIMES for c in (("search", {"within": x}), ("search", {"query": "robot", "within": "7d"}))])
    for x, refused, good in zip(BAD_TIMES, got[::2], got[1::2]):
        assert refused["isError"] and json.loads(refused["content"][0]["text"])["error"]["code"] == "bad_argument", (x, refused)
        assert not good.get("isError") and json.loads(good["content"][0]["text"])["total"] == 1, (x, good)
    assert b.mcp([("contact-sheet", {"within": "7д"})])[0]["isError"]


@test
def typing_mistakes_in_names_with_separators(b):
    pit = b.dir / "pit"
    for n in ("props/rusty_helmet.png", "props/rusty_bucket.png", "helmet_stand.png", "rusty/chain.png", "tile-v2.final.png", "tile-v3.final.png", "oldlamp.png"):
        (pit / n).parent.mkdir(parents=True, exist_ok=True)
        (pit / n).write_bytes(b"x")
    b.ask("scan", pit)

    def found(q):
        r = b.ask("search", q)
        return [os.path.relpath(a["path"], pit) for a in r["assets"]], "note" in r

    helmet = ["props/rusty_helmet.png"]
    for q in ("rusty_helmt", "rusty-helmt", "rusty.helmt", "Rutsy_Helmet", "rusty_helmt.png", "_rusty__helmt_", "props rusty_helmt"): assert found(q) == (helmet, True), (q, found(q))
    # A part of two letters has to be right, and the parts keep their order.
    assert found("tiel-v2") == (["tile-v2.final.png"], True), found("tiel-v2")
    for q in ("helmt_rusty", "rusty_sword", "rusty_chian_x", "___", "a_" * 60 + "b"): assert found(q) == ([], False), (q, found(q))
    # Exact matches and a separator too many work as before.
    assert found("rusty_helmet") == (helmet, False)
    assert found("old_lamp") == (["oldlamp.png"], True)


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
    assert set(tools) == {"scan", "refresh", "search", "inspect", "preview", "contact-sheet", "duplicates", "tag", "stats", "usage"}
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


def grey_png(w, h):
    """The first half black, the second white, along the longer side."""
    chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"\0" + bytes(w // 2) + b"\xff" * (w - w // 2) if h == 1 else b"\0\0" * (h // 2) + b"\0\xff" * (h - h // 2)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


@test
def very_long_pictures(b):
    pit = b.dir / "pit"
    pit.mkdir()
    for w, h in ((3_000_000, 1), (1, 3_000_000), (5_000_000, 1), (40_000_000, 1)): (pit / f"{w}x{h}.png").write_bytes(grey_png(w, h))
    # As a texture it goes through the shrinking that models use.
    (pit / "a.bin").write_bytes(triangle((0, 0, 0), (1, 0, 0), (0, 1, 0)))
    for name, art in (("long", "5000000x1.png"), ("bare", "none.png")):
        (pit / f"{name}.gltf").write_text(json.dumps(gltf(images=[{"uri": art}], textures=[{"source": 0}], materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                                                          meshes=[{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}])))
        (pit / f"{name}.mtl").write_text(f"newmtl a\nmap_Kd {art}\n")
        (pit / f"{name}.obj").write_text(f"mtllib {name}.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nusemtl a\nf 1/1 2/1 3/1\n")
    b.ask("scan", pit)
    for name, size, want in (("3000000x1", 2048, (2048, 1)), ("3000000x1", 64, (64, 1)), ("1x3000000", 2048, (1, 2048)), ("5000000x1", 2048, (2048, 1))):
        got = b.ask("preview", pit / f"{name}.png", "--size", size)
        assert "not_drawn" not in got and png_size(open(got["picture"], "rb").read()) == want, (name, size, got)
    # Too many pixels for the library: a card with the true size.
    assert "40000000 x 1 pixels" in b.ask("preview", pit / "40000000x1.png", "--size", 2048)["not_drawn"]
    # A texture that cannot be read is left out without a word, so the black one has to show.
    for ext in ("gltf", "obj"):
        (long, trouble, _), (bare, _, _) = shown(b, pit / f"long.{ext}"), shown(b, pit / f"bare.{ext}")
        assert not trouble and long != bare, ext
    assert b.ask("contact-sheet", "--kind", "image", "--cell", 512)["shown"] == 4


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


FIELDS = ["ts", "tool", "surface", "cmd", "ms", "ok", "err", "count"]


def noted(b, path=None):
    """The lines of the usage record, each checked for its shape."""
    lines = [json.loads(x) for x in (path or b.log).read_text().splitlines()]
    for x in lines:
        assert list(x) == FIELDS and x["tool"] == "blood-vault" and x["surface"] in ("cli", "mcp") and x["ok"] == (x["err"] == ""), x
        assert all(type(x[k]) is int and x[k] >= 0 for k in ("ts", "ms", "count")) and abs(x["ts"] / 1000 - time.time()) < 120, x
    return lines


@test
def every_command_is_noted(b):
    calls = [("scan", {"roots": [str(b.art)]}, ["scan", b.art], ""), ("search", {"query": "crate"}, ["search", "crate"], ""), ("search", {"query": "crate", "limit": 0}, ["search", "crate", "--limit", 0], ""),
             ("stats", {}, ["stats"], ""), ("duplicates", {}, ["duplicates"], ""), ("refresh", {}, ["refresh"], ""), ("preview", {"path": "models/crate.glb", "size": 64}, ["preview", "models/crate.glb", "--size", 64], ""),
             ("contact-sheet", {"kind": ["model"], "limit": 1, "cell": 64}, ["contact-sheet", "--kind", "model", "--limit", 1, "--cell", 64], ""), ("tag", {"paths": ["models/crate.glb"], "add": ["t"]}, ["tag", "models/crate.glb", "--add", "t"], ""),
             ("inspect", {"path": "nope.png"}, ["inspect", "nope.png"], "no_asset"), ("inspect", {}, ["inspect"], "bad_argument"), ("search", {"colour": "red"}, ["search", "--colour", "red"], "bad_argument"),
             ("search", {"min_width": "wide"}, ["search", "--min-width", "wide"], "bad_argument"), ("crate", {}, ["crate"], "bad_command"), ("usage", {}, ["usage"], "")]
    for _, _, line, _ in calls: b.raw(*line)
    b.mcp([(n, a) for n, a, _, _ in calls])
    got = noted(b)
    assert [(x["surface"], x["err"]) for x in got] == [(s, e) for s in ("cli", "mcp") for *_, e in calls], got
    names = [n if n != "crate" else "unknown" for n, *_ in calls]
    assert [x["cmd"] for x in got] == names * 2
    assert [x["count"] for x in got[:15]] == [x["count"] for x in got[15:]], got
    files, crates = b.ask("stats")["files"], b.ask("search", "crate")["total"]
    assert [x["count"] for x in got[:3]] == [files, crates, crates] and crates > 0
    # Help, the version and the start of a server are no commands.
    before = b.log.read_bytes()
    for line in ([], ["--help"], ["search", "--help"], ["help", "scan"], ["--version"]): assert b.raw(*line).returncode == 0
    b.mcp([])
    assert b.log.read_bytes() == before


@test
def the_usage_record_tells_nothing_private(b):
    secret = b.dir / "zq_folder"
    secret.mkdir()
    shutil.copy(b.art / "models/crate.glb", secret / "zq_file.glb")
    calls = [("scan", {"roots": [str(secret)]}, ["scan", secret]), ("search", {"query": "zq_words", "under": "/zq_under", "tags": ["zq_tag"]}, ["search", "zq_words", "--under", "/zq_under", "--tags", "zq_tag"]),
             ("tag", {"paths": ["zq_file.glb"], "add": ["zq_tag"]}, ["tag", "zq_file.glb", "--add", "zq_tag"]), ("inspect", {"path": "zq_file.glb"}, ["inspect", "zq_file.glb"]), ("inspect", {"path": "zq_none"}, ["inspect", "zq_none"]),
             ("preview", {"path": "zq_file.glb", "size": 64, "out": str(b.dir / "zq_out.png")}, ["preview", "zq_file.glb", "--size", 64, "--out", b.dir / "zq_out.png"]),
             ("contact-sheet", {"title": "zq_title", "cell": 64}, ["contact-sheet", "--title", "zq_title", "--cell", 64]), ("zq_command", {"zq_name": 1}, ["zq_command", "--zq-name", "1"]),
             ("search", {"zq_name": "zq_value"}, ["search", "--zq-name", "zq_value"]), ("search", {"sort": "zq_sort"}, ["search", "--sort", "zq_sort"]), ("scan", {"roots": ["/zq_missing"]}, ["scan", "/zq_missing"])]
    for _, _, line in calls: b.raw(*line)
    b.mcp([(n, a) for n, a, _ in calls])
    assert len(noted(b)) == 2 * len(calls)
    body = b.log.read_text()
    assert "zq" not in body.lower() and "/" not in body, body


@test
def the_usage_record_never_gets_in_the_way(b):
    b.ask("scan", b.art)
    want = b.ask("search", "crate")
    lines = lambda: len(noted(b))
    n = lines()
    for off, more in (("1", 0), ("yes", 0), ("0", 1), ("", 1)):
        assert b.raw("search", "crate", env=b.env | {"BLOOD_VAULT_NO_LOG": off}).returncode == 0
        b.mcp([("search", {"query": "crate"})], env=b.env | {"BLOOD_VAULT_NO_LOG": off})
        n += 2 * more
        assert lines() == n, off
    # Places that cannot take a line: a folder, a pipe nobody reads, a file above, no rights, none at all.
    os.mkfifo(b.dir / "pipe")
    (b.dir / "locked").mkdir()
    (b.dir / "locked").chmod(0o500)
    (b.dir / "readonly").write_text("")
    (b.dir / "readonly").chmod(0o400)
    homeless = {k: v for k, v in b.env.items() if k not in ("HOME", "XDG_STATE_HOME", "BLOOD_VAULT_LOG_FILE")}
    for env in [b.env | {"BLOOD_VAULT_LOG_FILE": str(p)} for p in (b.dir, b.dir / "pipe", b.log / "x/usage.jsonl", b.dir / "locked/x/usage.jsonl", b.dir / "readonly", "/dev/full")] + [homeless]:
        p = b.raw("search", "crate", "--json", env=env)
        assert p.returncode == 0 and p.stderr == b"" and json.loads(p.stdout) == want, p
        assert not b.mcp([("search", {"query": "crate"})], env=env)[0].get("isError")
        assert json.loads(b.raw("usage", env=env).stdout)["calls"] == 0
    (b.dir / "locked").chmod(0o700)


@test
def the_usage_record_is_private(b):
    env = {k: v for k, v in b.env.items() if k != "BLOOD_VAULT_LOG_FILE"}
    old = os.umask(0)
    try:
        for more, top in (({"XDG_STATE_HOME": str(b.dir / "s1")}, "s1"), ({"XDG_STATE_HOME": "", "HOME": str(b.dir / "h")}, "h/.local/state"), ({"XDG_STATE_HOME": "relative", "HOME": str(b.dir / "i")}, "i/.local/state")):
            b.raw("stats", env=env | more)
            f = b.dir / top / "blood-vault/usage.jsonl"
            assert len(noted(b, f)) == 1 and stat.S_IMODE(f.stat().st_mode) == 0o600 and stat.S_IMODE(f.parent.stat().st_mode) == 0o700
    finally:
        os.umask(old)


@test
def usage_lines_stay_whole(b):
    b.ask("scan", b.art)
    b.log.unlink()
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        jobs = [pool.submit(b.mcp, [("search", {"query": "crate"})] * 50) if i % 4 == 0 else pool.submit(b.raw, "search", "robot") for i in range(48)]
        for j in jobs: j.result()
    got = noted(b)
    assert len(got) == 12 * 50 + 36 and sum(x["surface"] == "mcp" for x in got) == 600


@test
def usage_adds_up_the_same_both_ways(b):
    now = int(time.time() * 1000)
    rnd = random.Random(5)
    rows = [dict(ts=now - rnd.randrange(20 * 86_400_000), tool="blood-vault", surface=rnd.choice(["cli", "mcp"]), cmd=rnd.choice(["search", "inspect", "preview"]), ms=rnd.randrange(500), ok=True, err="", count=1) for _ in range(501)]
    for x in rows[::7]: x.update(ok=False, err=rnd.choice(["no_asset", "bad_argument"]))
    b.log.parent.mkdir()
    b.log.write_text("".join(json.dumps(x) + "\n" for x in rows) + '{"ts":1,"to')

    def want(rows):
        def tally(rows):
            ms = sorted(x["ms"] for x in rows)
            return dict(calls=len(ms), failed=sum(not x["ok"] for x in rows), median_ms=(ms[(len(ms) - 1) // 2] + ms[len(ms) // 2]) / 2, p95_ms=ms[-(-len(ms) * 95 // 100) - 1])

        count = lambda key, rows: {k: sum(x[key] == k for x in rows) for k in {x[key] for x in rows}}
        return tally(rows) | count("surface", rows) | dict(commands={c: tally([x for x in rows if x["cmd"] == c]) for c in count("cmd", rows)}, errors=count("err", [x for x in rows if not x["ok"]]), unreadable_lines=1)

    env = b.env | {"BLOOD_VAULT_NO_LOG": "1"}
    for days in (None, 7, 2.5):
        line = json.loads(b.raw("usage", *(["--days", days] if days else []), env=env).stdout)
        tool = json.loads(b.mcp([("usage", {"days": days} if days else {})], env=env)[0]["content"][0]["text"])
        assert line == tool == want([x for x in rows if not days or x["ts"] >= now - days * 86_400_000]), (days, line)
    assert "days" in b.fails("usage", "--days", "week")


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


def gltf(positions=3, **more):
    """A document with one triangle mesh; `more` replaces or adds parts."""
    return {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": positions, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]}],
            "bufferViews": [{"buffer": 0, "byteLength": positions * 12}], "buffers": [{"uri": "a.bin", "byteLength": positions * 12}]} | more


def triangle(*corners): return b"".join(struct.pack("<3f", *c) for c in corners)


def shown(b, path, *more):
    got = b.ask("preview", path, "--size", 96, *more)
    return open(got["picture"], "rb").read(), got.get("not_drawn", ""), got["picture"]


def peak(b, *args):
    """The answer of a command and its peak memory in MB. A limit keeps a failure from taking the machine down."""
    p = subprocess.Popen([VAULT, *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=b.env, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30)))
    out = p.stdout.read()
    _, code, used = os.wait4(p.pid, 0)
    p.returncode = code
    assert code == 0, (args, code, p.stderr.read()[-300:])
    return json.loads(out), used.ru_maxrss / 1024


def glb(doc, body):
    def chunk(tag, data, pad):
        data += pad * (-len(data) % 4)
        return struct.pack("<I4s", len(data), tag) + data
    parts = chunk(b"JSON", json.dumps(doc).encode(), b" ") + chunk(b"BIN\0", body, b"\0")
    return struct.pack("<4sII", b"glTF", 2, 12 + len(parts)) + parts


DRACO = "KHR_draco_mesh_compression"
EXT, KHR = "EXT_meshopt_compression", "KHR_meshopt_compression"


def grid(codec):
    """Our 5x5 grid. The two tiny streams are the BIN chunks of the plain grid encoded with Needle v0.1.0."""
    doc = gltf(25)
    part = doc["meshes"][0]["primitives"][0]
    part["indices"] = 1
    doc["accessors"][0]["max"] = [4, 4, 0]
    doc["accessors"].append(dict(bufferView=1, componentType=5123, count=96, type="SCALAR"))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=300, byteLength=192))
    doc["buffers"] = [dict(byteLength=492)]
    if not codec:
        vertices = triangle(*[(x, y, 0) for y in range(5) for x in range(5)])
        indices = [i + d for i in range(20) if i % 5 < 4 for d in (0, 1, 5, 1, 6, 5)]
        return doc, vertices + struct.pack("<96H", *indices)
    doc["extensionsUsed"] = doc["extensionsRequired"] = [codec]
    if codec == DRACO:
        body = base64.b64decode("RFJBQ08CAgEBAAAAGSAAIAMACu/T6lOt6lPVqhr/AREB/wAAAQAJAwAAAgEBAQAPAxUuPQonIQWRAgaopnTq/6H///8PAPx//w8AAED/BwBAgAgAAEQABAQCAAAAAP8/AAAAAAAAAAAAAAAAAAAAAIBADgA=")
        for a in doc["accessors"]: del a["bufferView"]
        part["extensions"] = {codec: dict(bufferView=0, attributes=dict(POSITION=0))}
        doc["bufferViews"] = [dict(buffer=0, byteLength=115)]
    else:
        body = base64.b64decode("oAAHAEA/QEB/gD+AAD9/QIA/gA//AAA/f0B/wEAAAAAHAABAAD+AP0B/QEBAAD9Av/8DwABAQEBAP0AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAPMAAADzAAAA8wAAAOHwEBAgIDARUABAEaAQEmAgEfQgAxCQEf4AEvYCUOABEHUAdodWZ3iphmWJaJgBaQAAAAA=")
        doc["buffers"].append(dict(byteLength=492, extensions={codec: dict(fallback=True)}))
        v, i = doc["bufferViews"]
        v.update(buffer=1, byteStride=12, extensions={codec: dict(buffer=0, byteLength=97, byteStride=12, count=25, mode="ATTRIBUTES", filter="EXPONENTIAL")})
        i.update(buffer=1, extensions={codec: dict(buffer=0, byteOffset=100, byteLength=50, byteStride=2, count=96, mode="TRIANGLES")})
    doc["buffers"][0]["byteLength"] = len(body)
    return doc, body


@test
def compressed_models(b):
    pit = b.dir / "models"
    pit.mkdir()
    for codec in ("", DRACO, EXT, KHR):
        doc, data = grid(codec)
        doc["nodes"][0]["rotation"] = [0, 0.3827, 0, 0.9239]
        (pit / f"{codec or 'plain'}.glb").write_bytes(glb(doc, data))
    before = snapshot(pit)
    b.ask("scan", pit)
    sheet = b.ask("contact-sheet", "--kind", "model", "--cell", 80)
    assert sheet["shown"] == 4 and all("not_drawn" not in a for a in sheet["assets"]), sheet
    plain, error, _ = shown(b, pit / "plain.glb")
    assert not error and png_size(plain) == (96, 96)
    for codec in (DRACO, EXT, KHR):
        p = pit / f"{codec}.glb"
        info = b.ask("inspect", p)
        # The scan uses the transformed accessor box even though the stream is decodable.
        assert (info["vertices"], info["triangles"], info.get("note")) == (25, 32, "bounds are rough"), info
        image, error, _ = shown(b, p)
        assert not error and image == plain, (codec, error)
        assert shown(b, p, "--turn", 80)[0] != plain
    assert snapshot(pit) == before


@test
def shared_meshopt_view(b):
    # Many instances use a slice of one index stream. Expanding it per instance
    # would exhaust the 512 MiB load budget. Its first three indices are degenerate.
    path = b.dir / "triangle.glb"
    data = triangle((0, 0, 0), (1, 0, 0), (0, 1, 0))
    doc = gltf(buffers=[dict(byteLength=len(data))])
    path.write_bytes(glb(doc, data))
    expected, error, _ = shown(b, path)
    assert not error
    count = 1 << 20
    stream = b"\xd1\x00\x00\x04\x04" + bytes(count)  # 0, 0, 1, 2, then repeated 2 and four tail bytes
    doc["extensionsUsed"] = doc["extensionsRequired"] = [KHR]
    doc["nodes"] = [{"mesh": 0}] * 180
    doc["scenes"][0]["nodes"] = list(range(180))
    doc["meshes"][0]["primitives"][0]["indices"] = 1
    doc["accessors"].append(dict(bufferView=1, byteOffset=2, count=3, componentType=5123, type="SCALAR"))
    source = dict(buffer=0, byteOffset=len(data), byteLength=len(stream), byteStride=2, count=count, mode="INDICES")
    doc["bufferViews"].append(dict(buffer=1, byteLength=2 * count, extensions={KHR: source}))
    doc["buffers"] = [dict(byteLength=len(data + stream)), dict(byteLength=2 * count, extensions={KHR: dict(fallback=True)})]
    path.write_bytes(glb(doc, data + stream))
    assert shown(b, path)[:2] == (expected, "")


@test
def draco_attribute_ids(b):
    """Sequential Draco 2.2: normals first, different IDs from field and accessor indices."""
    doc, plain = grid("")
    part = doc["meshes"][0]["primitives"][0]
    part["attributes"]["NORMAL"] = 2
    doc["accessors"].append(dict(bufferView=2, componentType=5126, count=25, type="VEC3"))
    normals = triangle(*([(0, 1, 0)] * 25))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=len(plain), byteLength=len(normals)))
    doc["buffers"][0]["byteLength"] += len(normals)
    path = b.dir / "grid.glb"
    path.write_bytes(glb(doc, plain + normals))
    expected, error, _ = shown(b, path)
    assert not error
    header = b"DRACO" + bytes([2, 2, 1, 0, 0, 0, 32, 25, 1])
    fields = bytes([1, 2, 1, 9, 3, 0, 2, 0, 9, 3, 0, 7, 0, 0])
    body = header + bytes(struct.unpack("<96H", plain[300:])) + fields + normals + plain[:300]
    doc["extensionsUsed"] = doc["extensionsRequired"] = [DRACO]
    part["extensions"] = {DRACO: dict(bufferView=0, attributes=dict(POSITION=7, NORMAL=2))}
    for a in doc["accessors"]: del a["bufferView"]
    doc["buffers"] = [dict(byteLength=len(body))]
    doc["bufferViews"] = [dict(buffer=0, byteLength=len(body))]
    path.write_bytes(glb(doc, body))
    assert shown(b, path)[:2] == (expected, "")
    part["extensions"][DRACO]["attributes"]["POSITION"] = 8
    path.write_bytes(glb(doc, body))
    assert "Draco" in shown(b, path)[1]


@test
def bad_compressed_models(b):
    pit = b.dir / "models"
    pit.mkdir()
    for codec in (DRACO, EXT, KHR):
        doc, data = grid(codec)
        # Preserve both headers and valid GLB ranges. The decoder sees a truncated stream.
        stream = doc["bufferViews"][0] if codec == DRACO else doc["bufferViews"][0]["extensions"][codec]
        stream["byteLength"] -= 16
        (pit / f"bad-{codec}.glb").write_bytes(glb(doc, data))
        stream["byteLength"] += 16
        if codec == DRACO:
            doc["accessors"][1]["count"] = 300_000_000
        else:
            # Even a tiny slice of an enormous view needs the full decoded buffer.
            doc["bufferViews"][0]["extensions"][codec]["count"] = 50_000_000
            doc["bufferViews"][0]["byteLength"] = 600_000_000
            doc["buffers"][1]["byteLength"] = 600_000_000
        (pit / f"large-{codec}.glb").write_bytes(glb(doc, data))
    (pit / "good.glb").write_bytes(glb(*grid(DRACO)))
    b.ask("scan", pit)
    for p in pit.glob("large-*"):
        got, mb = peak(b, "preview", p, "--size", 64)
        assert "memory" in got["not_drawn"] and mb < 120, (got, mb)
    sheet, good = b.mcp([("contact-sheet", {"cell": 96}), ("preview", {"path": "good.glb", "size": 128})])
    rows = json.loads(sheet["content"][0]["text"])["assets"]
    assert len(rows) == 7
    for row in rows:
        name = Path(row["path"]).name
        if name == "good.glb": assert "not_drawn" not in row
        elif name.startswith("large-"): assert "memory" in row["not_drawn"]
        else: assert ("Draco" if DRACO in name else "meshopt") in row["not_drawn"]
    assert "not_drawn" not in json.loads(good["content"][0]["text"])
    assert png_size(base64.b64decode(good["content"][1]["data"])) == (128, 128)


@test
def compressed_companions(b):
    pit = b.dir / "models"
    pit.mkdir()
    for codec in (DRACO, EXT):
        doc, data = grid(codec)
        outside = b.dir / "outside.bin"
        outside.write_bytes(data)
        path, buf = pit / f"{codec}.gltf", pit / f"{codec}.bin"
        doc["buffers"][0]["uri"] = buf.name
        path.write_text(json.dumps(doc))
        buf.symlink_to(outside)
        assert "outside" in shown(b, path)[1]
        buf.unlink()
        buf.write_bytes(data)
        alias = b.dir / f"{codec}.png"
        os.link(buf, alias)
        image = pit / f"{codec}.png"
        shutil.copy(b.art / "textures/bricks.png", image)
        doc.update(images=[dict(uri=image.name)], textures=[dict(source=0)],
                   materials=[dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))])
        doc["meshes"][0]["primitives"][0]["material"] = 0
        path.write_text(json.dumps(doc))
        before = snapshot(pit)
        # The model is outside the index. Protect its inputs on fresh and cached draws.
        for out in (image, alias):
            assert "source file" in b.fails("preview", path, "--size", 96, "--out", out)
        assert not shown(b, path)[1]
        assert not shown(b, path, "--out", b.dir / "copy.png")[1]
        assert snapshot(pit) == before
        buf.write_bytes(bytes(len(data)))
        assert shown(b, path)[1]
        # An early failure must protect images even before the material is read.
        buf.unlink()
        before = snapshot(pit)
        for _ in range(2):  # newly drawn and cached failure cards
            assert "source file" in b.fails("preview", path, "--size", 128, "--out", image)
        assert snapshot(pit) == before


@test
def small_models_cannot_fill_the_memory(b):
    pit = b.dir / "pit"
    pit.mkdir()
    # One file of 8 MB under many names.
    with open(pit / "big.bin", "wb") as f:
        f.write(triangle((0, 0, 0), (1, 0, 0), (0, 1, 0)))
        f.truncate(8 << 20)
    names = ["big.bin", "./big.bin", "../pit/big.bin", "%62ig.bin"]
    turned = {"nodes": [{"mesh": 0, "rotation": [0, 0.3827, 0, 0.9239]}]}
    (pit / "same.gltf").write_text(json.dumps(gltf(buffers=[{"uri": names[i % 4], "byteLength": 8 << 20} for i in range(120)], **turned)))
    # Files that are large together, with holes, so they take no room on disk.
    for i in range(4):
        with open(pit / f"huge{i}.bin", "wb") as f: f.truncate(200 << 20)
    (pit / "sum.gltf").write_text(json.dumps(gltf(buffers=[{"uri": f"huge{i}.bin", "byteLength": 200 << 20} for i in range(4)], **turned)))
    # One large texture for many materials.
    shutil.copy(b.art / "textures/bricks.png", pit / "t.png")
    art = {"images": [{"uri": "t.png"}], "textures": [{"source": 0}] * 400, "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": i}}} for i in range(400)]}
    (pit / "art.gltf").write_text(json.dumps(gltf(buffers=[{"uri": "big.bin", "byteLength": 36}], **art)))
    (pit / "art.mtl").write_text("".join(f"newmtl m{i}\nmap_Kd t.png\n" for i in range(400)))
    (pit / "art.obj").write_text("mtllib art.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\n" + "".join(f"usemtl m{i}\nf 1 2 3\n" for i in range(400)))
    _, mb = peak(b, "scan", pit)
    assert mb < 200, mb
    for name, words in (("same.gltf", ""), ("sum.gltf", "memory"), ("art.gltf", ""), ("art.obj", "")):
        got, mb = peak(b, "preview", pit / name, "--size", 64)
        assert words in got.get("not_drawn", "") and bool(words) == ("not_drawn" in got) and mb < 120, (name, mb, got)
    # One mesh in many places.
    many = gltf(100_000, nodes=[{"mesh": 0}] * 5000, scenes=[{"nodes": list(range(5000))}], buffers=[{"uri": "big.bin", "byteLength": 8 << 20}])
    (pit / "crowd.gltf").write_text(json.dumps(many))
    b.ask("refresh")
    got, mb = peak(b, "preview", pit / "crowd.gltf", "--size", 64)
    assert "memory" in got["not_drawn"] and mb < 1500, (mb, got)


@test
def pictures_never_land_in_followed_sources(b):
    far, other = b.dir / "outside", b.dir / "elsewhere"
    for d in (far / "sub", far / "empty", other): d.mkdir(parents=True)
    png = b.art / "sprites/hero.png"
    for p in (far / "source.png", far / "sub/deep.png", other / "more.png", b.dir / "single.png"): shutil.copy(png, p)
    (b.art / "far").symlink_to(far)
    (b.art / "one.png").symlink_to(b.dir / "single.png")
    (far / "nested").symlink_to(other)
    os.link(png, b.dir / "hard.png")
    b.ask("scan", b.art, "--follow")
    assert {"far/source.png", "far/sub/deep.png", "far/nested/more.png", "one.png"} <= set(b.names())
    before = [snapshot(d) for d in (b.art, far, other)], (b.dir / "single.png").read_bytes()
    for out in (b.art / "far/source.png", far / "source.png", b.art / "far/new.png", far / "sub/new.png", far / "empty/new.png", far / "nested/more.png",
                other / "more.png", other / "new.png", b.art / "one.png", b.dir / "single.png", b.dir / "hard.png"):
        assert "indexed" in b.fails("preview", "models/crate.glb", "--size", 64, "--out", out), out
        assert "indexed" in b.fails("contact-sheet", "--limit", 2, "--cell", 64, "--out", out), out
    assert ([snapshot(d) for d in (b.art, far, other)], (b.dir / "single.png").read_bytes()) == before
    # A place beside them is fine.
    b.ask("preview", "models/crate.glb", "--size", 64, "--out", b.dir / "mine.png")
    b.ask("preview", "models/crate.glb", "--size", 64, "--out", b.dir / "mine.png")


@test
def refresh_reads_its_folders_under_the_lock(b):
    """Else a scan that ends in between loses its folder from the index."""
    b.ask("scan", b.art)
    state = b.dir / "vault/vault.json"
    body = state.read_bytes()
    state.unlink()
    # Reading a pipe waits for its writer, so the refresh stops right where it reads the folders.
    os.mkfifo(state)
    late = subprocess.Popen([VAULT, "refresh"], env=b.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(2000):
            try: pipe = os.open(state, os.O_WRONLY | os.O_NONBLOCK); break
            except OSError: time.sleep(0.005)
        with open(b.dir / "vault/lock") as lock:
            try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB); free = True
            except BlockingIOError: free = False
        os.write(pipe, body)
        os.close(pipe)
        out, err = late.communicate(timeout=20)
    finally:
        late.kill()
    assert not free and late.returncode == 0, (free, late.returncode, out, err)


@test
def many_tags(b):
    b.ask("scan", b.art)
    state = b.dir / "vault/vault.json"
    v = json.loads(state.read_text())
    v["tags"] = {f"/no/such/{i}": ["x"] for i in range(40_000)}
    state.write_text(json.dumps(v))
    start = time.time()
    assert b.ask("search", "robot")["total"] == 1
    assert time.time() - start < 1.5


@test
def edits_of_named_files_redraw_a_model(b):
    pit = b.dir / "pit"
    pit.mkdir()
    flat, tall = triangle((0, 0, 0), (1, 0, 0), (0, 1, 0)), triangle((0, 0, 0), (1, 0, 0), (0, 3, 0))
    bricks, plate = (b.art / "textures/bricks.png").read_bytes(), (b.art / "textures/plate.png").read_bytes()
    (pit / "a.bin").write_bytes(flat)
    (pit / "t.png").write_bytes(bricks)
    (pit / "m.gltf").write_text(json.dumps(gltf(images=[{"uri": "t.png"}], textures=[{"source": 0}], materials=[{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                                               meshes=[{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}])))
    (pit / "m.mtl").write_text("newmtl a\nKd 1 0 0\n")
    (pit / "u.png").write_bytes(bricks)
    (pit / "o.obj").write_text("mtllib m.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 0 1\nusemtl a\nf 1/1 2/2 3/3\n")
    b.ask("scan", pit)
    sheet = lambda: open(b.ask("contact-sheet", "--kind", "model", "--cell", 64)["picture"], "rb").read()

    def edit(model, name, body):
        first, says, path = shown(b, pit / model)
        assert shown(b, pit / model)[2] == path, "an unchanged model comes from the cache"
        before = sheet()
        if body is None: (pit / name).unlink()
        else: (pit / name).write_bytes(body)
        now = shown(b, pit / model)
        assert now[0] != first and sheet() != before, (model, name, now[1])
        return now

    edit("m.gltf", "a.bin", tall)
    edit("m.gltf", "t.png", plate)
    assert edit("m.gltf", "a.bin", None)[1]
    assert not edit("m.gltf", "a.bin", flat)[1]
    edit("o.obj", "m.mtl", b"newmtl a\nKd 0 0 1\n")
    # The new material file names a picture, which is then watched too.
    edit("o.obj", "m.mtl", b"newmtl a\nmap_Kd u.png\n")
    edit("o.obj", "u.png", plate)
    edit("o.obj", "u.png", None)


@test
def edits_that_keep_size_and_time_are_drawn(b):
    def tga(shade): return bytes([0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 8, 0, 8, 0, 24, 32]) + bytes([shade]) * 192

    p = b.art / "sprites/tone.tga"
    p.write_bytes(tga(40))
    b.ask("scan", b.art)
    sheet = lambda: open(b.ask("contact-sheet", "tone", "--cell", 64)["picture"], "rb").read()
    first, one, s = shown(b, p)[0], sheet(), p.stat()
    p.write_bytes(tga(200))
    os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))
    assert (p.stat().st_size, p.stat().st_mtime_ns) == (s.st_size, s.st_mtime_ns)
    # Both before the index knows of it and after.
    second, two = shown(b, p)[0], sheet()
    assert second != first and two != one
    b.ask("refresh")
    assert shown(b, p)[0] == second and sheet() == two


@test
def hard_links_are_no_copies(b):
    pit = b.dir / "pit"
    pit.mkdir()
    for n in ("a.bin", "b.bin"): (pit / n).write_bytes(b"x" * 1000)
    os.link(pit / "b.bin", pit / "c.bin")
    os.link(pit / "a.bin", pit / "d.bin")
    os.link(pit / "b.bin", pit / "e.bin")
    b.ask("scan", pit)
    got = b.ask("duplicates")
    assert (got["total"], got["wasted"]) == (1, 1000) and [os.path.basename(p) for p in got["groups"][0]["paths"]] == ["a.bin", "b.bin"], got
    assert b.ask("stats")["duplicates"] == {"groups": 1, "wasted": 1000}
    (pit / "a.bin").unlink()
    (pit / "d.bin").unlink()
    b.ask("refresh")
    assert b.ask("duplicates")["total"] == 0


@test
def wav_codings(b):
    pit = b.dir / "pit"
    pit.mkdir()

    def wav(name, tag, bits, frame, data, extra=b"", fact=None, rate=8000):
        fmt = struct.pack("<HHIIHH", tag, 1, rate, rate * frame, frame, bits) + extra
        parts = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + (b"fact" + struct.pack("<II", 4, fact) if fact else b"") + b"data" + struct.pack("<I", len(data)) + data
        (pit / name).write_bytes(b"RIFF" + struct.pack("<I", len(parts)) + parts)

    def g711(x, a):
        # The definition, written apart from the program: chord, step and sign.
        x ^= 0x55 if a else 0xFF
        chord, step = x >> 4 & 7, x & 15
        v = (step * 2 + 1 + (32 if chord else 0)) * 8 * 2 ** max(chord - 1, 0) if a else ((step * 2 + 33) * 2 ** chord - 33) * 4
        return v if bool(x & 128) == a else -v

    rnd = random.Random(3)
    body = bytes(rnd.randrange(256) for _ in range(4000))
    same = {}
    for name, tag in (("alaw", 6), ("ulaw", 7)):
        pcm = [g711(x, tag == 6) for x in body]
        wav(f"{name}.wav", tag, 8, 1, body, fact=4000)
        wav(f"{name}_pcm.wav", 1, 16, 2, struct.pack("<4000h", *pcm))
        same[f"{name}.wav"] = f"{name}_pcm.wav"
    tail = b"\0\0\0\0\x10\0\x80\0\0\xaa\0\x38\x9b\x71"
    long = lambda tag: struct.pack("<HHIH", 22, 16, 4, tag) + tail
    wav("long.wav", 65534, 16, 2, struct.pack("<4000h", *pcm), long(1))
    wav("long_law.wav", 65534, 8, 1, body, long(7))
    wav("double.wav", 3, 64, 8, struct.pack("<4000d", *(v / 32768 for v in pcm)))
    same |= {n: "ulaw_pcm.wav" for n in ("long.wav", "long_law.wav", "double.wav")}
    wav("adpcm.wav", 17, 4, 256, body, struct.pack("<HH", 2, 505), fact=16000)
    wav("mystery.wav", 2, 4, 256, body)
    wav("long_other.wav", 65534, 16, 2, body, long(1)[:-1] + b"?")
    b.ask("scan", pit)
    assert b.names("--damaged") == []
    for name, plain in same.items():
        assert b.ask("inspect", pit / name)["seconds"] == 0.5, name
        assert shown(b, pit / name)[:2] == shown(b, pit / plain)[:2] == (shown(b, pit / plain)[0], ""), name
    for name, seconds in (("adpcm.wav", 2), ("mystery.wav", None), ("long_other.wav", None)):
        got = b.ask("inspect", pit / name)
        assert got.get("seconds") == seconds and got["sample_rate"] == 8000 and "not supported" in got["note"], got
        assert "not supported" in shown(b, pit / name)[1]


@test
def direct_files_outside_the_index(b):
    loose = b.dir / "zq_loose"
    loose.mkdir()
    pic = loose / "zq_bricks.png"
    model = loose / "zq_crate.glb"
    shutil.copy(b.art / "textures/bricks.png", pic)
    shutil.copy(b.art / "models/crate.glb", model)
    os.mkfifo(loose / "pipe.png")
    # Even before the first scan, an existing file path works directly; missing paths and non-files do not.
    info = b.ask("inspect", model)
    assert info["indexed"] is False and "root" not in info and info["triangles"] == 12 and info["blake3_128"], info
    prev = b.ask("preview", pic, "--size", 64)
    assert prev["indexed"] is False and max(png_size(open(prev["picture"], "rb").read())) == 64, prev
    assert "no files yet" in b.fails("inspect", loose / "missing.png").lower()
    b.fails("inspect", loose)
    b.fails("preview", loose / "pipe.png")

    b.ask("scan", b.art)
    # A new file inside an indexed root works immediately, without waiting for refresh.
    fresh = b.art / "textures/fresh_unindexed.png"
    shutil.copy(b.art / "textures/bricks.png", fresh)
    fi = b.ask("inspect", fresh)
    assert fi["indexed"] is False and fi["root"] == str(b.art) and fi["width"] == 512, fi
    fp = b.ask("preview", fresh, "--size", 64)
    assert fp["indexed"] is False and max(png_size(open(fp["picture"], "rb").read())) == 64, fp
    b.fails("preview", fresh, "--out", b.art / "out.png")

    # Outside indexed roots: CLI and MCP agree, and --out can never overwrite the source file or a hard link to it.
    before = pic.read_bytes()
    hard = b.dir / "hard_loose.png"
    os.link(pic, hard)
    b.fails("preview", pic, "--size", 64, "--out", pic)
    b.fails("preview", pic, "--size", 64, "--out", hard)
    assert pic.read_bytes() == before
    cli_info = b.ask("inspect", model)
    cli_prev = b.ask("preview", model, "--size", 64)
    mcp_info, mcp_prev = b.mcp([("inspect", {"path": str(model)}), ("preview", {"path": str(model), "size": 64})])
    assert not mcp_info.get("isError") and json.loads(mcp_info["content"][0]["text"]) == cli_info
    assert not mcp_prev.get("isError") and json.loads(mcp_prev["content"][0]["text"]) == cli_prev
    assert mcp_prev["content"][1]["type"] == "image" and png_size(base64.b64decode(mcp_prev["content"][1]["data"]))

    # A direct glTF outside indexed roots still cannot read companion buffers above its own folder.
    (b.dir / "secret.bin").write_bytes(triangle((0, 0, 0), (1, 0, 0), (0, 1, 0)))
    esc = loose / "escape.gltf"
    esc.write_text(json.dumps(gltf(buffers=[{"uri": "../secret.bin", "byteLength": 36}])))
    assert "outside" in b.ask("preview", esc, "--size", 64)["not_drawn"]

    # Usage log never records the direct path.
    assert "zq_loose" not in b.log.read_text().lower()


@test
def tga_corners_and_palettes(b):
    pit = b.dir / "pit"
    pit.mkdir()
    rnd = random.Random(4)
    w, h = 6, 5
    colors = [bytes(rnd.randrange(256) for _ in range(3)) for _ in range(7)]
    grid = [[rnd.randrange(7) for _ in range(w)] for _ in range(h)]

    def head(kind, bits, corner, start=0, n=0): return struct.pack("<BBBHHBHHHHBB", 0, n > 0, kind, start, n, 24 if n else 0, 0, 0, w, h, bits, corner)

    for corner in (0, 16, 32, 48):
        rows = [r[::-1] if corner & 16 else r for r in (grid if corner & 32 else grid[::-1])]
        flat = [x for r in rows for x in r]
        (pit / f"plain{corner}.tga").write_bytes(head(2, 24, corner) + b"".join(colors[x] for x in flat))
        for start in (0, 9, 249):
            (pit / f"map{corner}_{start}.tga").write_bytes(head(1, 8, corner, start, 7) + b"".join(colors) + bytes(x + start for x in flat))
            (pit / f"rle{corner}_{start}.tga").write_bytes(head(9, 8, corner, start, 7) + b"".join(colors) + b"".join(bytes([128, x + start]) for x in flat))
    b.ask("scan", pit)
    want = shown(b, pit / "plain32.tga")[0]
    wrong = [p.name for p in sorted(pit.iterdir()) if shown(b, p)[:2] != (want, "")]
    assert not wrong, wrong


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
