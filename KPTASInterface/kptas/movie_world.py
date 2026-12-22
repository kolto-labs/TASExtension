"""Host-side boundaries for experimental same-process slots on Linux."""
import ctypes
import json
import os
import struct
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .libtas_session import digest
from .supervisor import TelosError

WRITABLE = {"saves","gameinprogress","currentgame","temp","tempclient","localvault","dmvault","servervault"}


def file_world(root):
    files = {}
    for directory in root.iterdir():
        if directory.name.casefold() not in WRITABLE:
            continue
        for path in [directory,*directory.rglob("*")]:
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise TelosError("unsupported link or device in staged file world")
            st = path.stat()
            files[path.relative_to(root).as_posix()] = {
                "mtime_ns":st.st_mtime_ns,"mode":st.st_mode,
                "sha256":digest(path) if path.is_file() else None}
    return files


def save_world(work, label):
    path = work/(label+"-files.json")
    path.write_text(json.dumps(file_world(work/"game"),sort_keys=True))
    return digest(path)


def display_census(env):
    # Read only the configured X display. Keep incomplete entries explicit.
    result = {}
    for name,args in (("glxinfo",["-B"]),("xrandr",["--current"]),
                      ("setxkbmap",["-query"]),("xset",["q"])):
        path = shutil.which(name,path=env.get("PATH"))
        if not path:
            result[name] = None
            continue
        try:
            proc = subprocess.run([path,*args],env=env,timeout=8,capture_output=True,
                                  stdin=subprocess.DEVNULL,text=True,errors="replace")
            if proc.returncode:
                result[name] = None
                continue
            lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            if name == "xset":
                lines = [s for s in lines if s.startswith(("auto repeat delay","acceleration:"))]
            elif name == "xrandr":
                lines = [s for s in lines if " connected" in s or "*" in s or s.startswith("Screen ")]
            elif name == "glxinfo":
                # Driver memory counters may change with each launch.
                lines = [s for s in lines if s.startswith(("OpenGL","direct rendering","Device:",
                                                          "Accelerated:","Vendor:","Version:"))]
            result[name] = dict(tool=digest(Path(path)),values=lines)
        except (subprocess.TimeoutExpired,OSError):
            result[name] = None
    return result


def profile(work,env):
    """Record display selection and CPU capabilities. No portability inference."""
    cpu = Path("/proc/cpuinfo")
    host = dict(display=display_census(env),byte_order=sys.byteorder,page_size=os.sysconf("SC_PAGE_SIZE"))
    if cpu.is_file():
        for line in cpu.read_text().partition("\n\n")[0].splitlines():
            key,_,value = line.partition(":")
            if key.strip() in ("model name","vendor_id","flags","microcode","cpu family","stepping"):
                host[key.strip()] = value.strip()
    host["env"] = {key:env.get(key) for key in
        ("DISPLAY","LIBGL_ALWAYS_SOFTWARE","__GLX_VENDOR_LIBRARY_NAME","LP_NUM_THREADS",
         "WINEDLLOVERRIDES","WINEARCH","TZ","LC_ALL","MESA_LOADER_DRIVER_OVERRIDE")}
    prefix = work/"prefix"
    links = {}
    for path in prefix.rglob("*"):
        if path.is_symlink():
            dest = path.resolve()
            if dest.is_relative_to(prefix):
                target = "prefix/"+str(dest.relative_to(prefix))
            elif dest.is_relative_to(work):
                target = "session/"+str(dest.relative_to(work))
            elif path == prefix/"dosdevices"/"z:" and dest==Path("/"):
                target = "host root"
            else:
                raise TelosError(f"external Wine link after initialization: {path.relative_to(prefix)}")
            links[str(path.relative_to(prefix))]=target
    host["mappings"] = links
    dest = work/"host.json"
    dest.write_text(json.dumps(host,sort_keys=True))
    return digest(dest)


class FileFence:
    """Consume kernel events before admitting any live slot. Never restore file handles."""
    def __init__(self,work):
        self.work = work
        self.game = work/"game"
        self.generation = 0
        self.paths = {}
        self.libc = ctypes.CDLL(None,use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd<0:
            raise TelosError("inotify unavailable for live file tracking")
        try:
            self.watch(self.game)
            for folder in self.game.iterdir():
                if folder.name.casefold() in WRITABLE and folder.is_dir():
                    self.watch_tree(folder)
            self.log = (work/"file-events.jsonl").open("x",buffering=1)
            self.publish()
        except BaseException:
            os.close(self.fd)
            raise

    def publish(self):
        tmp = self.work/"generation.tmp"
        tmp.write_text(str(self.generation))
        tmp.replace(self.work/"generation")

    def watch(self,folder):
        # modify, attrib, close-write, move, create, delete, self, onlydir, dont_follow
        wd = self.libc.inotify_add_watch(self.fd,os.fsencode(folder),0x03000fce)
        if wd<0:
            raise TelosError("cannot monitor staged file tree")
        self.paths[wd] = folder

    def watch_tree(self,folder):
        self.watch(folder)
        for child in folder.rglob("*"):
            if child.is_symlink():
                raise TelosError("symlink in live save tree")
            if child.is_dir():
                self.watch(child)

    def drain(self,frame):
        while True:
            try:
                data = os.read(self.fd,65536)
            except BlockingIOError:
                return self.generation
            pos=0
            while pos<len(data):
                wd,mask,cookie,size = struct.unpack_from("iIII",data,pos)
                pos+=16
                name = os.fsdecode(data[pos:pos+size].partition(b"\0")[0])
                pos+=size
                if mask & 0x6000 or wd not in self.paths:
                    raise TelosError("file observation lost, replay from boot")
                folder = self.paths[wd]
                path = folder/name
                if folder==self.game and name and name.casefold() not in WRITABLE:
                    continue
                self.generation+=1
                self.log.write(json.dumps(dict(generation=self.generation,observed_at=frame,
                    host_ns=time.monotonic_ns(),path=str(path.relative_to(self.game)),
                    mask=mask,rename_cookie=cookie))+"\n")
                if mask & 0x8000:
                    self.paths.pop(wd)
                if mask & 0x180 and path.is_dir() and not path.is_symlink():
                    self.watch_tree(path)
            self.publish()

    def close(self):
        os.close(self.fd)
        self.log.close()


def module_script(work):
    from .libtas_session import lua_path
    return MODULES.replace("@PATH@",lua_path(work/"mapped.tsv"))


MODULES = r"""
local mapsLog = assert(io.open("@PATH@","w"))
mapsLog:setvbuf("line")
local lastPid, mappedFiles = nil,{}
callback.onStartup(function() lastPid,mappedFiles = nil,{} end)
callback.onFrame(function()
    if not runtime.gamePid then return end
    local pid,n = runtime.gamePid(),movie.currentFrame()
    if pid == lastPid and n%60 ~= 0 then return end
    if pid ~= lastPid then lastPid,mappedFiles = pid,{} end
    local maps = io.open("/proc/"..pid.."/maps","r")
    if not maps then mapsLog:write(n,"\t",pid,"\t?\n"); return end
    for line in maps:lines() do
        local path = line:match("^%S+ %S%Sx%S %S+ %S+ %S+ +(/.*)$")
        if path and not mappedFiles[path] then
            mappedFiles[path] = true
            mapsLog:write(n,"\t",pid,"\t",path,"\n")
        end
    end
    maps:close()
end)
"""


def modules(work,info):
    records={}
    with (work/"mapped.tsv").open(errors="surrogateescape") as f:
        for row in f:
            frame,pid,path=row.rstrip("\n").split("\t",2)
            p = Path(path)
            key = str(p.relative_to(work)) if p.is_relative_to(work) else path
            if key in records:
                continue
            # Only fingerprint regular file-backed executable mappings.
            try:
                stamp = digest(p) if p.is_absolute() and p.is_file() else None
            except OSError:
                stamp = None
            records[key] = stamp
    path=work/"modules.json"
    path.write_text(json.dumps(records,sort_keys=True))
    info.update(modules_sha256=digest(path),observed_modules=len(records),
                module_gaps=sum(v is None for v in records.values()))
