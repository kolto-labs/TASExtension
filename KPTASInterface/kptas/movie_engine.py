"""K1-only observation channel for patched libTAS. No native wire mode."""
from .libtas_session import digest,lua_path
from .supervisor import TelosError

COLUMNS = ("frame","gates","draws","seeds","last_seed","rng_order","polls",
           "client_passes","server_passes","updates","depth","loads","devices","ring",
           "provider_mask","clock_order","worker_reads",
           *(f"{api}_{field}" for api in ("qpc","qpf","ticks","filetime","millis")
             for field in ("count","lo","hi")),
           "join_mode","created","joins","parks","exits","schedule","running_slot","scheduler_error",
           "crt_available","holdrand","player_id","player_present","area",
           "x_bits","y_bits","z_bits","ox_bits","oy_bits","oz_bits","rng_present",
           "rng0","rng1","rng2","rng3","sample_gate","sample_update","parked_workers")
POLL = ("frame","visit","serial","gate","update","device","method","result","flags","count",
        "digest0","digest1","digest2","digest3")


def script(work,count,join=False):
    return (TRACE.replace("@JOIN@",str(int(join))).replace("@ROOT@",lua_path(work)).replace("@END@",str(count or 2**53)))


TRACE = r"""
local counters = assert(io.open("@ROOT@/engine.tsv","w"))
local polls = assert(io.open("@ROOT@/polls.tsv","w"))
counters:setvbuf("line")
polls:setvbuf("line")
local traceBase, ring = 0x69000000, 0x69000038
local engineVisit = 0
local lastPoll, lastFrame, lastProcess, engineSample = 0,-1,nil,nil
callback.onStartup(function()
    lastPoll,lastFrame,lastProcess = 0,-1,nil
end)
local function traceRead(p)
    return assert(memory.checkedU32(p),"unreadable game telemetry")
end
local function engineFields(n)
    assert(traceRead(traceBase) == 0x4b314d34 and traceRead(traceBase+4) == 0,"invalid game trace")
    local row = {n}
    for i=2,7 do row[#row+1] = traceRead(traceBase+i*4) end
    for i=8,12 do row[#row+1] = traceRead(traceRead(traceBase+i*4)) end
    row[#row+1] = traceRead(traceBase+52)
    row[#row+1] = assert(memory.checkedDigest(ring,49152))
    for i=0,43 do row[#row+1] = traceRead(traceBase+49208+4*i) end
    row[#row+1] = assert(memory.checkedDigest(traceBase+49384,1024))
    assert(row[33]==@JOIN@ and row[39]==0 and row[40]==0,"worker not parked")
    return row
end
local function engine(n)
    local row = engineFields(n)
    local count,pid = row[7],runtime.gamePid()
    if pid ~= lastProcess then lastPoll = 0
    elseif n <= lastFrame then lastPoll = count end
    assert(count >= lastPoll and count-lastPoll <= 1024,"poll ring overflow")
    for i=lastPoll+1,count do
        local at = ring+48*((i-1)%1024)
        local fields = {n,engineVisit}
        for j=0,11 do fields[#fields+1] = traceRead(at+4*j) end
        assert(fields[3] == i,"stale poll record")
        polls:write(table.concat(fields,"\t"),"\n")
    end
    assert(traceRead(traceBase+28) == count,"poll during sample")
    lastPoll,lastFrame,lastProcess = count,n,pid
    counters:write(table.concat(row,"\t"),"\n")
    return table.concat(row,",")
end
callback.onFrame(function()
    local n = movie.currentFrame()
    if n >= @END@ then return end
    engineVisit = engineVisit+1
    local ok,value = pcall(engine,n)
    if not ok then
        counters:write(n,"\t?\n")
        engineSample = "?"
        if runtime.stopPlayback then runtime.stopPlayback() end
    else engineSample = value end
end)
"""


def seal(work,info):
    frames = total = gates = devices = 0
    with (work/"engine.tsv").open() as trace:
        for line in trace:
            row = line.split()
            if len(row) != len(COLUMNS):
                raise TelosError("game telemetry incomplete or poll ring overflow")
            gates = max(gates,int(row[1]))
            devices |= int(row[12])
            frames += 1
    with (work/"polls.tsv").open() as polls:
        for line in polls:
            if len(line.split()) != len(POLL):
                raise TelosError("truncated poll record")
            total += 1
    if frames != info["observations"]["rows"]:
        raise TelosError("engine sample coverage differs from movie visits")
    info["engine"] = dict(frames=frames,polls=total,gates=gates,devices=devices,
                          counters=digest(work/"engine.tsv"),reads=digest(work/"polls.tsv"))
