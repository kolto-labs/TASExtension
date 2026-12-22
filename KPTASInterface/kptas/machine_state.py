"""Checkpoint audit for a stopped x86-64 machine. No guest bytes in the ledger."""
import hashlib
import re
import shutil
import struct
import tempfile
from pathlib import Path

from .libtas_session import digest
from .supervisor import TelosError

BLOCK = 16 << 20


def ram_map(path,ram):
    """Validate the ELF physical extents before hashing any guest pages."""
    with path.open("rb") as image:
        header = image.read(64)
        if len(header)!=64 or header[:6]!=b"\x7fELF\x02\x01":
            raise TelosError("expected little-endian ELF64 physical memory")
        offset, = struct.unpack_from("<Q",header,32)
        stride,count = struct.unpack_from("<HH",header,54)
        if not 0<count<65535 or stride != 56:
            raise TelosError("unsupported guest memory directory")
        length = path.stat().st_size
        spans = []
        for i in range(count):
            image.seek(offset+i*stride)
            record = image.read(stride)
            if len(record)!=stride:
                raise TelosError("short guest memory directory")
            kind,flags,pos,virt,phys,size,memsz,align = struct.unpack("<IIQQQQQQ",record)
            if kind!=1:
                continue
            if pos+size>length or size!=memsz or not size:
                raise TelosError("incomplete physical memory extent")
            spans.append((phys,pos,size))
        # The pc machine can map legacy VGA and ROM in place of low RAM.
        if sum(s for _,_,s in spans) < ram*1024*1024-0x60000:
            raise TelosError("guest RAM coverage below configured capacity")
        chunks = {}
        end = 0
        for base,pos,size in sorted(spans):
            if base<end:
                raise TelosError("overlapping physical memory")
            end = base+size
            image.seek(pos)
            for delta in range(0,size,BLOCK):
                n = min(size-delta,BLOCK)
                data = image.read(n)
                if len(data)!=n:
                    raise TelosError("short guest RAM read")
                chunks[f"{base+delta:x}+{n:x}"] = hashlib.sha256(data).hexdigest()
    return chunks


def capture(monitor,work,ram):
    if monitor.execute("query-status")["running"]:
        raise TelosError("checkpoint audit requires a stopped CPU")
    if shutil.disk_usage(work).free < (ram+512)*1024*1024:
        raise TelosError("insufficient scratch space for RAM coverage")
    # Never expose the dump, QMP socket, or private machine to the browser.
    with tempfile.TemporaryDirectory(dir=work,prefix=".checkpoint-") as tmp:
        dest = Path(tmp)/"physical.elf"
        monitor.execute("dump-guest-memory",paging=False,protocol="file:"+str(dest),
                        detach=False,format="elf")
        result = monitor.execute("query-dump")
        if result["status"]!="completed" or result["completed"]!=result["total"]:
            raise TelosError("incomplete QEMU physical dump")
        pages = ram_map(dest,ram)
        dest.unlink()
        screen = Path(tmp)/"display.ppm"
        monitor.execute("screendump",filename=str(screen),format="ppm")
        registers = monitor.execute("human-monitor-command",**{"command-line":"info registers"})
        # Ignore TCG internal lazy condition-code bookkeeping. Compare the
        # guest architectural flags, SIMD, x87 and control registers.
        lines = [line.rstrip() for line in registers.splitlines() if "CCS=" not in line]
        if not re.search(r"\b[RE]IP=",registers):
            raise TelosError("guest registers unavailable")
        cpu = hashlib.sha256("\n".join(lines).encode()).hexdigest()
        return dict(display=digest(screen),cpu=cpu,ram=pages)


def verify(monitor,work,ram,slot):
    if "state" not in slot:
        raise TelosError("checkpoint lacks physical state evidence")
    before = slot["state"]
    after = capture(monitor,work,ram)
    for field in ("cpu","display"):
        if before[field]!=after[field]:
            raise TelosError(f"restored machine differs in {field} at frame {slot['frame']}")
    for address in sorted(before["ram"].keys() | after["ram"].keys()):
        if before["ram"].get(address)!=after["ram"].get(address):
            raise TelosError(f"restored physical RAM differs at {address}, frame {slot['frame']}")
