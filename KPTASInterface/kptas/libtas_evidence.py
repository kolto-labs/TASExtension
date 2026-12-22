"""Build-scoped, read-only observations. No portable or full-state claims."""
from __future__ import annotations

import hashlib
import json
import struct
from itertools import zip_longest
from pathlib import Path

from .supervisor import TelosError

K1_TEXT = "7f3fba60ecc641347e38de046be047239dd8ccb463ffca5e45fe889dd56ba3d3"
FIELDS = ("frame", "mapped", "reinitializing", "vsync", "lock_rate_bits",
          "movie_rate_bits", "ambient_available", "ambient0", "ambient1",
          "client", "server", "mm", "cmod", "cpid", "pause", "mtm")


def identify(exe: Path):
    """Match the native shim's image layout and virtual section length."""
    if exe.name.lower() != "swkotor.exe" or exe.stat().st_size != 4042752:
        return None
    data = exe.read_bytes()
    pe, = struct.unpack_from("<I", data, 60)
    if data[pe:pe+6] != b"PE\0\0\x4c\x01" or pe+64 > len(data):
        return None
    sections, = struct.unpack_from("<H", data, pe+6)
    size, = struct.unpack_from("<H", data, pe+20)
    base, = struct.unpack_from("<I", data, pe+52)
    table = pe+24+size
    if base != 0x400000 or table+40*sections > len(data):
        return None
    for i in range(sections):
        name, length, va, raw, offset = struct.unpack_from("<8sIIII", data, table+40*i)
        if (name.rstrip(b"\0"), va, length) != (b".text", 4096, 0x33c000):
            continue
        image = data[offset:offset+min(raw, length)].ljust(length,b"\0")
        if hashlib.sha256(image).hexdigest() == K1_TEXT:
            return {"build":"k1_gog_103", "text":K1_TEXT, "observer":2,
                    "sentinel":int.from_bytes(image[0x31f0:0x31f4],"little")}
    return None


def observer(work, profile, count):
    from .libtas_session import lua_path
    if not profile:
        return "local k1sample = nil\n"
    return OBSERVE.replace("@PATH@",lua_path(work/"observations.tsv")).replace(
        "@WORD@",str(profile["sentinel"])).replace("@END@",str(count or 2**53))


OBSERVE = r"""
local k1sample = nil
local observations = assert(io.open("@PATH@","w"))
observations:setvbuf("line")
local sampleMissing = false
local function field(ptr)
    if ptr < 65536 or ptr > 2147483388 or ptr % 4 ~= 0 then return 0 end
    if memory.checkedU32 then
        local v = memory.checkedU32(ptr)
        if v == nil then sampleMissing = true; return 0 end
        return v
    end
    return memory.readu32(ptr)
end
local function readK1(n)
    if memory.readu16(0x400000) ~= 0x5a4d or memory.readu32(0x4041f0) ~= @WORD@ then
        return nil
    end
    sampleMissing = false
    local exo = field(0x7a39e0)
    local rng = field(field(exo+16))
    local available = rng >= 65536 and rng < 2147483388 and rng % 4 == 0
    local app = field(0x7a39fc)
    local client = field(field(app+4)+4)
    local server = field(field(app+8)+4)
    local function member(base,offset)
        if base < 65536 then return 0 end
        return field(base+offset)
    end
    local row = {n,1,field(0x7a3a2c),field(0x78d438),field(0x7a3c64),
        field(0x832904),available and 1 or 0,field(rng),field(rng+4),
        client >= 65536 and 1 or 0,server >= 65536 and 1 or 0,
        member(client,0x280) ~= 0 and 1 or 0,member(client,0x18) ~= 0 and 1 or 0,
        member(client,0x20),member(server,0x10078)%256,member(server,0x10080)}
    if sampleMissing then return nil end
    return row
end
callback.onFrame(function()
    local n = movie.currentFrame()
    k1sample = nil
    if n >= @END@ then return end
    k1sample = readK1(n)
    if not k1sample then
        observations:write(n,string.rep("\t0",15),"\n")
        return
    end
    observations:write(table.concat(k1sample,"\t"),"\n")
end)
"""


def save_manifest(game):
    """File identity after Wine exits. This does not rewind a live wineserver."""
    from .libtas_session import digest
    files = {}
    for folder in game.iterdir():
        if folder.name.casefold() not in {"saves","gameinprogress","currentgame","temp"}:
            continue
        if folder.is_symlink():
            raise TelosError("unexpected link in staged save tree")
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise TelosError("unexpected link in staged save tree")
            if p.is_file():
                files[p.relative_to(game).as_posix()] = digest(p)
    return files


def seal_observations(work, info):
    from .libtas_session import digest
    files = save_manifest(work/"game")
    out = work/"saves.json"
    out.write_text(json.dumps(files,sort_keys=True),encoding="ascii")
    info["saves_sha256"] = digest(out)
    if not info["pin"]["observer"]:
        return
    path = work/"observations.tsv"
    mapped = rows = 0
    with path.open() as source:
        for line in source:
            fields = line.split()
            if len(fields) != len(FIELDS):
                raise TelosError("truncated observer record")
            rows += 1
            mapped += fields[1] == "1"
    info["observed_frames"] = mapped
    info["observer_sha256"] = digest(path)
    if rows != info["observations"]["rows"]:
        raise TelosError("observer and frame counts differ")


def compare_observations(left, right, a, b):
    from .libtas_session import digest
    mapped = True
    if a["pin"].get("observer"):
        for root, manifest in ((left,a),(right,b)):
            if digest(root/"observations.tsv") != manifest.get("observer_sha256"):
                raise TelosError("observer data changed")
        with (left/"observations.tsv").open() as x, (right/"observations.tsv").open() as y:
            for i,(one,two) in enumerate(zip_longest(x,y),1):
                if not one or not two:
                    raise TelosError(f"observer trace length differs at row {i}")
                first, second = one.split(), two.split()
                if len(first)!=len(FIELDS) or len(second)!=len(FIELDS):
                    raise TelosError("malformed observation")
                mapped &= first[1] == "1"
                for name,v,w in zip(FIELDS,first,second):
                    if v != w:
                        raise TelosError(f"frame {first[0]} first differing observation {name}: {v} vs {w}")
        print("K1 observer samples match." if mapped else "Partial K1 coverage, some samples unavailable.")
    else:
        print("No supported game observer for this recording.")
    for root, manifest in ((left,a),(right,b)):
        if not manifest.get("saves_sha256") or digest(root/"saves.json") != manifest["saves_sha256"]:
            raise TelosError("missing or changed final save manifest")
    if a["saves_sha256"] != b["saves_sha256"]:
        first, second = (json.loads((root/"saves.json").read_text()) for root in (left,right))
        for path in sorted(first.keys() | second.keys()):
            if first.get(path) != second.get(path):
                raise TelosError(f"final game files differ at {path}")
        raise TelosError("final save manifests differ")
