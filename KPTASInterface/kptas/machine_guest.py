"""Single outstanding libTAS input boundary over a dedicated emulated UART."""
import json
import os
import termios
import tty
from contextlib import contextmanager

from .libtas_session import digest
from .supervisor import TelosError


@contextmanager
def link(info):
    fd = os.open("/dev/ttyS0", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        tty.setraw(fd)
        mode = termios.tcgetattr(fd)
        mode[4] = mode[5] = termios.B115200
        mode[2] |= termios.CLOCAL | termios.CREAD
        mode[2] &= ~termios.CRTSCTS
        termios.tcsetattr(fd, termios.TCSAFLUSH, mode)
        os.set_blocking(fd, True)
        packet = memoryview(("KPTAS1 "+json.dumps(info,separators=(",",":"))+"\n").encode("ascii"))
        while packet:
            packet = packet[os.write(fd,packet):]
        termios.tcdrain(fd)
        if os.read(fd,1) != b"+":
            raise TelosError("machine controller rejected session")
        yield
    finally:
        os.close(fd)


def start(info, work, argv, env, cwd):
    import subprocess
    hello = dict(pin=info["pin"], movie=info["source_sha256"],
                 host=info["host_sha256"],files=info["initial_files_sha256"],
                 prefix=info["initialized_prefix_sha256"], script=digest(work/"session.lua"))
    hello["events"] = []
    if info["pin"]["signals"]:
        rules = json.loads((work/"signals.json").read_text())["events"]
        hello["events"] = [r["name"]+(" "+r["arg"] if r.get("arg") else "") for r in rules]
    with link(hello):
        result = subprocess.run(argv,env=env,cwd=cwd,check=False)
        fd = os.open("/dev/ttyS0",os.O_WRONLY | os.O_NOCTTY)
        try:
            os.write(fd,f"EXIT {result.returncode}\n".encode())
            termios.tcdrain(fd)
        finally:
            os.close(fd)
        return result


# Stop inside the frontend after movie lookup and before sending AllInputs.
# The host consumes the complete line before issuing savevm. There is no
# queued future input to drain or merge on load.
def gate(profile,signals):
    if profile:
        address,size = 0x78d000,0xa8498
    elif signals and signals.get("image_range"):
        address,size = signals["image_range"]
    else:
        raise TelosError("machine mode needs K1 GOG or a pinned --signals profile with image_range")
    return (GATE.replace("@RANGE@",f"{address},{size}")
            .replace("@READY@","k1sample" if profile else "signalSample"))


GATE = r"""
local receive = assert(io.open("/dev/ttyS0","rb"))
local send = assert(io.open("/dev/ttyS0","wb"))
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
    if not input.wheel or not runtime.stopPlayback or not memory.checkedDigest or not @READY@ then
        send:write("ERROR missing_game_sample_or_frontend_patch\n")
        if runtime.stopPlayback then runtime.stopPlayback() end
        error("machine profile unavailable")
    end
    local sec,ns = movie.time()
    local function report(token)
        send:write("F ",token," ",n," ",sec," ",ns," ",image()," ",
                   k1sample and table.concat(k1sample,",") or "-"," ",signalSample or "-"," ",
                   engineSample or "-"," ",signalEvents and #signalEvents > 0 and
                   table.concat(signalEvents,",") or "-","\n")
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
