"""Private, single-disk software machine and serialized monitor operations."""
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

from .libtas_session import digest, tool
from .supervisor import TelosError


class Monitor:
    def __init__(self, sock, reader):
        self.sock = sock
        self.reader = reader
        self.sequence = 0
        self.version = self.read()["QMP"]["version"]
        self.execute("qmp_capabilities")

    def read(self):
        line = self.reader.readline(1 << 20)
        if not line.endswith(b"\n"):
            raise TelosError("lost QEMU monitor")
        return json.loads(line)

    def execute(self, name, **args):
        self.sequence += 1
        packet = {"execute":name,"arguments":args,"id":self.sequence}
        self.sock.sendall(json.dumps(packet).encode()+b"\n")
        while True:
            reply = self.read()
            if "event" in reply:
                continue
            if reply.get("id") != self.sequence or "return" not in reply:
                raise TelosError(f"QEMU {name} failed: {reply}")
            return reply["return"]

    def pause(self):
        self.execute("stop")
        self.require_stopped()

    def require_stopped(self):
        if self.execute("query-status")["status"] != "paused":
            raise TelosError("machine did not remain paused")

    def resume(self):
        self.execute("cont")
        if not self.execute("query-status")["running"]:
            raise TelosError("machine did not resume")

    def snapshot(self, action, number):
        self.require_stopped()
        tag = f"stasis{number:08d}"
        message = self.execute("human-monitor-command", **{"command-line":f"{action} {tag}"})
        if message.strip():
            raise TelosError(f"snapshot {action} {tag}: {message}")
        self.require_stopped()
        disks = [d["inserted"] for d in self.execute("query-block")
                 if "inserted" in d and not d["inserted"]["ro"]]
        if len(disks) != 1 or disks[0]["drv"] != "qcow2":
            raise TelosError("unexpected writable machine storage")
        entries = disks[0]["image"].get("snapshots",[])
        found = [s for s in entries if s["name"] == tag]
        if action == "delvm":
            if found:
                raise TelosError("checkpoint deletion not confirmed")
        elif len(found) != 1 or not found[0]["vm-state-size"]:
            raise TelosError("missing machine snapshot")
        else:
            return found[0]


def connect(stack, proc, path):
    deadline = time.monotonic()+30
    while proc.poll() is None and time.monotonic() < deadline:
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            sock.close()
            time.sleep(.05)
            continue
        sock.settimeout(300)
        return stack.enter_context(sock)
    raise TelosError("QEMU failed to start, see qemu.log")


@contextmanager
def machine(work, image, ram, headless, parent=None,virtio=False):
    binary, img = tool("qemu-system-x86_64"), tool("qemu-img")
    # Reject external backing graphs. Keep an independent copy so a later
    # write to the source image cannot change a live checkpoint.
    details = json.loads(subprocess.check_output([img,"info","-f","qcow2","--output=json",image]))
    if details.get("backing-filename") or details["format-specific"]["data"].get("data-file"):
        raise TelosError("use a standalone Linux qcow2 image")
    disk = work/"machine.qcow2"
    boot = []
    if parent:
        shutil.copyfile(image,disk)
        if digest(disk) != parent["disk_sha256"]:
            raise TelosError("saved machine disk changed")
        tag = int(parent["slots"]["1"]["tag"])
        boot = ["-loadvm",f"stasis{tag:08d}"]
    else:
        subprocess.run([img,"convert","-f","qcow2","-O","qcow2",image,disk],check=True)
    flags = ["-machine","pc","-accel","tcg,thread=single","-cpu","qemu64","-smp","1",
             "-m",str(ram),"-icount","shift=3,align=off,sleep=off",
             "-rtc","base=2025-01-01T00:00:00,clock=vm","-nic","none",
             "-vga","std","-display","none" if headless else "gtk,gl=off","-no-reboot",
             "-audiodev","none,id=silent","-device","intel-hda",
             "-device","hda-duplex,audiodev=silent",
             "-fw_cfg","name=opt/org.kptas/movie,file=movie.ltm",
             "-drive","file=machine.qcow2,if=virtio,format=qcow2,cache=writeback"]
    if virtio:
        flags += ["-serial","none","-device","virtio-serial-pci,id=stasis",
                  "-device","virtserialport,bus=stasis.0,chardev=movie,name=org.kptas.movie"]
    identity = dict(binary=digest(binary),disk=parent["pin"]["machine"]["disk"] if parent else digest(disk),flags=flags)
    if parent and any(parent["pin"]["machine"][k] != v for k,v in identity.items()):
        raise TelosError("restore requires the original QEMU build and machine configuration")
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/tmp")))
        log = stack.enter_context((work/"qemu.log").open("wb"))
        transport = (["-chardev",f"socket,id=movie,path={tmp}/uart,server=on,wait=on"] if virtio
                     else ["-serial",f"unix:{tmp}/uart,server=on,wait=off"])
        proc = subprocess.Popen([binary,*transport,*flags,*boot,"-S","-monitor","none",
            "-qmp",f"unix:{tmp}/qmp,server=on,wait=off",
            ],
            cwd=work,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            uart = connect(stack,proc,tmp/"uart")
            control = connect(stack,proc,tmp/"qmp")
            monitor = Monitor(control,stack.enter_context(control.makefile("rb")))
            identity["version"] = monitor.version
            if parent and identity != parent["pin"]["machine"]:
                raise TelosError("QEMU version changed")
            if parent and parent["audit_state"]:
                from .machine_state import verify
                verify(monitor,work,ram,parent["slots"]["1"])
            monitor.resume()
            uart.settimeout(1200)
            yield monitor, uart, stack.enter_context(uart.makefile("rb")), identity
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
