#!/usr/bin/env python3
"""Reproduce the Litematica 26.4 outline case with Python 3.10+ and JDK 25.

Run python3 gallery.py to create out/ beside this script. On each checkout,
run ./gradlew -I /path/to/outlines.gradle outlineProbe --console=plain
and save stdout to its own file. Run python3 gallery.py --check A.log B.log.
A is 044bfb9a and B is 02acc3d7. No game launch is needed. The optional
-PoutlineSamples=20 records writer and mesh disposal time after 10 warmups.
An offline build with the compile cache can use -PoutlineNatives=PATH
pointing to the matching org/lwjgl directory in the launcher libraries.

Optional in-game check: only use a NEW, disposable single-player flat world,
seed 5019123, no structures, commands on, render distance >= 7. The function
overwrites blocks near spawn. Copy gallery.zip to datapacks/, run /reload,
enable the pack if needed, switch to spectator and teleport to 0 80 0.
After the chunks load, use /function gallery:setup. Load Gallery.litematic at
-48 64 -9 without pasting. Enable schematic blocks, missing overlays, culling,
model outlines and sides. Disable placement boxes, reduced inner sides,
render-through and translucent inner sides. Keep the camera stationary.
"""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import re
import struct
import zipfile

def schematic():
    # A v6 schematic with three palette entries, packed in Y,Z,X order.
    size = 96, 24, 80
    volume = size[0] * size[1] * size[2]
    words = [0] * (volume // 32)
    count = 0
    for y in range(size[1]):
        for z in range(size[2]):
            for x in range(size[0]):
                slab = y % 6 == 0 and (x // 16 + z // 16 + y // 6) % 3 != 1
                pier = x % 8 < 2 and z % 8 < 2
                wall = (x % 16 == 0 or z % 16 == 0) and (x + z) % 8 < 5
                if slab or pier or wall:
                    index = (y * size[2] + z) * size[0] + x
                    words[index // 32] |= (1 if pier else 2) << (2 * (index % 32))
                    count += 1
    if count != 38400:
        raise ValueError('Wrong gallery size')

    def string(text):
        data = text.encode("ascii")
        return struct.pack(">H", len(data)) + data

    def tag(kind, name, data):
        return bytes([kind]) + string(name) + data

    def integer(name, val):
        return tag(3, name, struct.pack(">i", val))

    def vec(name, coords):
        return tag(10, name, b"".join(integer(k, v) for k, v in zip("xyz", coords)) + b"\0")

    palette = ("air", "stone_bricks", "quartz_block")
    states = b"".join(tag(8, "Name", string("minecraft:" + block)) + b"\0" for block in palette)
    region = (vec("Position", (0, 0, 0)) + vec("Size", size)
              + tag(9, "BlockStatePalette", struct.pack(">Bi", 10, len(palette)) + states)
              + tag(12, "BlockStates", struct.pack(">i", len(words)) + struct.pack(f">{len(words)}Q", *words))
              + b"".join(tag(9, name, struct.pack(">Bi", 10, 0)) for name in
                         ("Entities", "TileEntities", "PendingBlockTicks", "PendingFluidTicks")) + b"\0")
    metadata = (tag(8, "Name", string("Gallery")) + tag(8, "Author", string("Renderer"))
                + integer("TotalVolume", volume) + integer("TotalBlocks", count)
                + integer("RegionCount", 1) + vec("EnclosingSize", size) + b"\0")
    root = (integer("Version", 6) + integer("SubVersion", 1) + integer("MinecraftDataVersion", 5141)
            + tag(10, "Metadata", metadata) + tag(10, "Regions", tag(10, "Gallery", region) + b"\0") + b"\0")
    return gzip.compress(tag(10, "", root), mtime=0)



def generate(folder):
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "Gallery.litematic").write_bytes(schematic())
    meta = {"pack": {"description": "Gallery", "min_format": [129, 0], "max_format": [129, 0]}}
    commands = """gamemode spectator @s
gamerule minecraft:advance_time false
gamerule minecraft:advance_weather false
weather clear
time set 3000
tp @s 0.25 84.5 -38.75 0 12
fill -64 63 -64 63 63 63 polished_andesite
"""
    with zipfile.ZipFile(folder / "gallery.zip", "x") as archive:
        archive.writestr(zipfile.ZipInfo("pack.mcmeta"), json.dumps(meta))
        archive.writestr(zipfile.ZipInfo("data/gallery/function/setup.mcfunction"), commands)


def expected():
    # Count undirected grid segments geometrically, independent of the mod's vertex writer.
    blocks = {(x - 48, y, z - 9) for x in range(96) for y in range(24) for z in range(80)
              if (x % 8 < 2 and z % 8 < 2)
              or ((x % 16 == 0 or z % 16 == 0) and (x + z) % 8 < 5)
              or (y % 6 == 0 and (x // 16 + z // 16 + y // 6) % 3 != 1)}
    neighbours = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    chunks = defaultdict(list)
    for x, y, z in blocks:
        if not all((x + i, y + j, z + k) in blocks for i, j, k in neighbours):
            chunks[x // 16, z // 16].append((x, y, z))
    for chunk, positions in chunks.items():
        edges = set()
        for pos in positions:
            for axis in range(3):
                for i in (0, 1):
                    for j in (0, 1):
                        start = list(pos)
                        start[(axis + 1) % 3] += i
                        start[(axis + 2) % 3] += j
                        edges.add((*start, axis))
        # Six faces × four lines before. Keep both normals of each distinct edge after.
        yield chunk, (len(positions), len(positions) * 24 * 6, len(edges) * 2 * 6)


def read_log(path):
    result = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "OUTLINE " not in line:
            continue
        x, z, n, count, distinct, raw, unique = line.split("OUTLINE ", 1)[1].split()
        key = int(x), int(z)
        if key in result or not all(re.fullmatch("[0-9a-f]{64}", h) for h in (raw, unique)):
            raise ValueError(f"Invalid or repeated mesh {key} in {path}")
        result[key] = int(n), int(count), int(distinct), raw, unique
    return result


def check(original, patched):
    a, b = read_log(original), read_log(patched)
    reference = dict(expected())
    if not (a.keys() == b.keys() == reference.keys() and len(reference) == 36):
        raise ValueError("Incomplete mesh set. Use a separate fresh log for each build.")
    for key, (blocks, before, after) in reference.items():
        if a[key][:3] != (blocks, before, after) or b[key][:3] != (blocks, after, after):
            raise ValueError(f"Index mismatch at {key} (expected {before} -> {after})")
        if not a[key][4] == b[key][3] == b[key][4]:
            raise ValueError(f"Ordered vertex stream mismatch at {key}")
    blocks, before, after = map(sum, zip(*reference.values()))
    print(f"{len(a)} meshes, {blocks:,} exposed cubes, {before:,} -> {after:,} indices")
    print("Each patched stream matches the original's first occurrences in order.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", type=Path, nargs=2, metavar=("ORIGINAL", "PATCHED"))
    parser.add_argument("--out", type=Path, help="New directory, default ./out next to the script")
    args = parser.parse_args()
    if args.check:
        if args.out:
            parser.error("--out cannot be used with --check")
        check(*args.check)
    else:
        try:
            generate(args.out or Path(__file__).resolve().with_name("out"))
        except FileExistsError:
            parser.error("Output exists. Use --out to select a new directory.")
