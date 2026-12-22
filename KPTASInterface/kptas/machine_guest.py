"""Single outstanding libTAS input boundary over a dedicated emulated UART."""
import json
import select
import subprocess
from pathlib import Path
import os
import termios
import tty
from contextlib import contextmanager

from .libtas_session import digest,lua_path
from .supervisor import TelosError


PORT = Path("/dev/virtio-ports/org.kptas.movie")


def write_all(fd,data):
    pending = memoryview(data)
    while pending:
        size = os.write(fd,pending)
        if size<=0:
            raise TelosError("guest transport disconnected")
        pending = pending[size:]


@contextmanager
def link(info):
    fast = PORT.exists()
    fd = os.open(PORT if fast else "/dev/ttyS0",os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK)
    try:
        if not fast:
            tty.setraw(fd)
            mode = termios.tcgetattr(fd)
            mode[4] = mode[5] = termios.B115200
            mode[2] |= termios.CLOCAL | termios.CREAD
            mode[2] &= ~termios.CRTSCTS
            termios.tcsetattr(fd,termios.TCSAFLUSH,mode)
        os.set_blocking(fd,True)
        info["virtio"] = fast
        write_all(fd,("KPTAS2 "+json.dumps(info,separators=(",",":"))+"\n").encode("ascii"))
        if os.read(fd,1) != b"+":
            raise TelosError("machine controller rejected session")
        yield fd
    finally:
        os.close(fd)


def relay(work,fd,argv,env,cwd):
    # A virtio port allows one open file description. Keep it in this
    # supervisor and give the Lua frontend separate input and output FIFOs.
    from contextlib import ExitStack
    with ExitStack() as stack:
        def fifo(name):
            path = work/name
            os.mkfifo(path,0o600)
            stack.callback(path.unlink)
            pipe = os.open(path,os.O_RDWR)
            stack.callback(os.close,pipe)
            return pipe
        incoming,outgoing = fifo("incoming"),fifo("outgoing")
        with subprocess.Popen(argv,env=env,cwd=cwd) as proc:
            try:
                while True:
                    ready,_,_ = select.select([fd,outgoing],[],[],.2)
                    if not ready and proc.poll() is not None:
                        return proc
                    for src in ready:
                        block = os.read(src,65536)
                        if not block:
                            raise TelosError("machine controller disconnected")
                        write_all(incoming if src==fd else fd,block)
            finally:
                if proc.poll() is None:
                    proc.terminate()


def start(info, work, argv, env, cwd):
    hello = dict(pin=info["pin"], movie=info["source_sha256"],
                 host=info["host_sha256"],files=info["initial_files_sha256"],
                 prefix=info["initialized_prefix_sha256"], script=digest(work/"session.lua"))
    hello["fields"] = []
    hello["events"] = []
    if info["pin"]["signals"]:
        profile = json.loads((work/"signals.json").read_text())
        hello["fields"] = list(profile["fields"])
        rules = profile["events"]
        hello["events"] = [r["name"]+(" "+r["arg"] if r.get("arg") else "") for r in rules]
    with link(hello) as fd:
        if hello["virtio"]:
            result = relay(work,fd,argv,env,cwd)
        else:
            result = subprocess.run(argv,env=env,cwd=cwd,check=False)
        write_all(fd,f"EXIT {result.returncode}\n".encode())
        if not hello["virtio"]:
            termios.tcdrain(fd)
        return result


# Stop inside the frontend after movie lookup and before sending AllInputs.
# The host consumes the complete line before issuing savevm. There is no
# queued future input to drain or merge on load.
def gate(profile,signals,count,work):
    if profile:
        address,size = 0x78d000,0xa8498
    elif signals and signals.get("image_range"):
        address,size = signals["image_range"]
    else:
        raise TelosError("machine mode needs K1 GOG or a pinned --signals profile with image_range")
    return (GATE.replace("@END@",str(count))
            .replace("@IN@",lua_path(work/"incoming") if PORT.exists() else "/dev/ttyS0")
            .replace("@OUT@",lua_path(work/"outgoing") if PORT.exists() else "/dev/ttyS0")
            .replace("@RANGE@",f"{address},{size}")
            .replace("@READY@","k1sample" if profile else "signalSample"))


GATE = r"""
local receive = assert(io.open("@IN@","rb"))
local send = assert(io.open("@OUT@","wb"))
send:setvbuf("no")
local activeBranch = 0
local function abortGate(reason)
    send:write("ERROR ",reason,"\n")
    runtime.stopPlayback()
    error(reason)
end
local function image()
    return memory.checkedDigest(@RANGE@) or abortGate("image_unreadable")
end
callback.onInput(function()
    local n = movie.currentFrame()
    if n >= @END@ then return end
    if not input.wheel or not runtime.stopPlayback or not memory.checkedDigest or not @READY@ then
        send:write("ERROR missing_game_sample_or_frontend_patch\n")
        if runtime.stopPlayback then runtime.stopPlayback() end
        error("machine profile unavailable")
    end
    local sec,ns = movie.time()
    local function report(token)
        if token ~= "-" then
            if not gui.stasisRecheck then return abortGate("missing_media_recheck") end
            if k1sample and table.concat(readK1(n) or {},",") ~= table.concat(k1sample,",") then
                return abortGate("restored_k1_changed")
            end
            if engineSample and table.concat(engineFields(n),",") ~= engineSample then
                return abortGate("restored_engine_changed")
            end
            if signalSample and table.concat(readSignals(),",") ~= signalSample then
                return abortGate("restored_signals_changed")
            end
            local picture,audio = gui.stasisRecheck()
            if picture ~= mediaImageHash then return abortGate("restored_picture_changed") end
            if audio ~= mediaAudioHash then return abortGate("restored_pcm_changed") end
        end
        send:write("F ",token," ",n," ",sec," ",ns," ",image()," ",
                   k1sample and table.concat(k1sample,",") or "-"," ",signalSample or "-"," ",
                   engineSample or "-"," ",signalEvents and #signalEvents > 0 and
                   table.concat(signalEvents,",") or "-"," ",mediaSample or "?","\n")
        if mediaPCM then assert(send:write(mediaPCM)) end
    end
    report("-")
    local line = assert(receive:read("*l"))
    while line:sub(1,1) == "?" do
        report(line:sub(2))
        line = assert(receive:read("*l"))
    end
    local frame,branch,row = line:match("^I (%d+) (%d+) (|.*)$")
    if tonumber(frame) ~= n then return abortGate("sequence") end
    activeBranch = tonumber(branch)
    input.clear()
    for field in row:gmatch("[^|]+") do
        local kind = field:sub(1,1)
        if kind == "K" then
            for code in field:sub(2):gmatch("%x+") do
                local k = tonumber(code,16)
                input.setKey(k,1)
                if input.getKey(k) ~= 1 then return abortGate("key") end
            end
        elseif field == "FF" then
            input.setFlag(5,1)
            if input.getFlag(5) ~= 1 then return abortGate("focus") end
        elseif kind == "T" then
            local hz = tonumber(field:match("^T(%d+):1$"))
            input.setFramerate(hz,1)
            local a,b = input.getFramerate()
            if a ~= hz or b ~= 1 then return abortGate("rate") end
        elseif kind == "M" then
            local x,y,m,mask,w = field:match("^M(%-?%d+):(%-?%d+):([AR]):([.123]+):?(%-?%d*)$")
            x,y,m,w = tonumber(x),tonumber(y),m == "R" and 1 or 0,tonumber(w) or 0
            input.setMouseCoords(x,y,m)
            local a,b,c = input.getMouseCoords()
            if a ~= x or b ~= y or c ~= m or input.wheel(w) ~= w then return abortGate("mouse") end
            for i=1,3 do
                local down = mask:sub(i,i) == "." and 0 or 1
                input.setMouseButtons(i-1,down)
                if input.getMouseButtons(i-1) ~= down then return abortGate("button") end
            end
        else return abortGate("channel") end
    end
    send:write("A ",n," ",activeBranch," ",row,"\n")
end)
"""
