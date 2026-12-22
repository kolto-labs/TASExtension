"""Build-pinned, read-only event channels. No code or addresses from a movie."""
import json
import re

from .libtas_session import digest, lua_path
from .supervisor import TelosError

EVENTS = {"main_menu","area.ready","save.begin","save.done","load.done",
          "dialog.open","dialog.close","gui.open"}


def load_profile(exe,path):
    if not path:
        return None
    if path.stat().st_size>65536:
        raise TelosError("observer profile too large")
    try:
        profile=json.loads(path.read_text())
        if (profile["format"]!="stasis-signals/1" or profile["exe_sha256"]!=digest(exe)
                or profile["game"]!=exe.name.casefold()):
            raise ValueError("profile identity mismatch")
        sentinel,word = profile["sentinel"]
        if (type(sentinel)!=int or not 65536<=sentinel<=0x7ffffffc or sentinel%4
                or type(word)!=int or not 1<=word<=0xffffffff):
            raise ValueError("invalid mapping sentinel")
        if "image_range" in profile:
            address,size = profile["image_range"]
            if (type(address)!=int or type(size)!=int or not 1<=size<=1048576 or
                    not 65536<=address<=0x80000000-size):
                raise ValueError("invalid image observation range")
        fields = profile["fields"]
        # Expand only user-supplied layout facts. Each slot is a pointer
        # stored at table + index * stride. A null slot is distinct from
        # an unreadable field and from a live object containing zero.
        nullable = set(profile.get("nullable",[]))
        for table in profile.pop("object_tables",[]):
            name,chain,stride,count,members = (table[k] for k in
                ("name","base","stride","count","members"))
            if (not isinstance(chain,list) or not chain or type(count)!=int or not 1<=count<=128
                    or type(stride)!=int or not 4<=stride<=65536 or stride%4
                    or not isinstance(members,dict) or not members):
                raise ValueError("invalid object table")
            for i in range(count):
                for member,offsets in members.items():
                    key = f"{name}.{i}.{member}"
                    if key in fields or not isinstance(offsets,list) or not offsets:
                        raise ValueError("duplicate or empty table field")
                    fields[key] = [*chain,i*stride,*offsets]
                    nullable.add(key)
                    if len(fields)>128:
                        raise ValueError("observer exceeds 128 fields")
        regions = profile.get("digest_bytes",{})
        if (not isinstance(regions,dict) or not set(regions).issubset(fields)
                or len(regions)>32 or any(type(n)!=int or not 1<=n<=1048576 for n in regions.values())
                or sum(regions.values())>4194304):
            raise ValueError("invalid digest ranges")
        if nullable:
            if not nullable.issubset(fields):
                raise ValueError("unknown nullable field")
            profile["nullable"] = sorted(nullable)
        if not isinstance(fields,dict) or not 1<=len(fields)<=128:
            raise ValueError("expected 1..128 named fields")
        for name,chain in fields.items():
            if (not re.fullmatch("[a-z][a-z0-9_.]{0,47}",name) or not isinstance(chain,list)
                    or not 1<=len(chain)<=8 or not all(type(x)==int and 0<=x<=0x7ffffffc and x%4==0 for x in chain)
                    or chain[0]<65536):
                raise ValueError("invalid field or pointer chain")
        if not isinstance(profile["events"],list) or len(profile["events"])>64:
            raise ValueError("too many event rules")
        for rule in profile["events"]:
            if (rule["name"] not in EVENTS or rule["field"] not in fields or rule["field"] in regions
                    or type(rule["equals"])!=int or not 0<=rule["equals"]<=0xffffffff
                    or type(rule["stable"])!=int or not 1<=rule["stable"]<=600
                    or (rule.get("arg") is not None and not re.fullmatch("[A-Za-z0-9_.-]{1,64}",rule["arg"]))):
                raise ValueError("invalid event rule")
        return profile
    except (KeyError,ValueError,TypeError,AttributeError) as exc:
        raise TelosError(f"invalid build observer profile: {exc}") from exc


def script(work,profile,count):
    if not profile:
        return ""
    address,word = profile["sentinel"]
    chains = ",".join("{"+",".join(map(str,c))+"}" for c in profile["fields"].values())
    rules = ",".join("{%d,%d,%d}"%(list(profile["fields"]).index(r["field"])+1,
                      r["equals"],r["stable"]) for r in profile["events"])
    nullable = ",".join("true" if key in profile.get("nullable",[]) else "false"
                        for key in profile["fields"])
    sizes = ",".join(str(profile.get("digest_bytes",{}).get(key,0)) for key in profile["fields"])
    return (SCRIPT.replace("@BYTES@",sizes).replace("@NULLABLE@",nullable).replace("@DIR@",lua_path(work)).replace("@CHAINS@",chains)
            .replace("@RULES@",rules).replace("@WORD@",str(word))
            .replace("@ADDRESS@",str(address)).replace("@END@",str(count or 2**53)))


SCRIPT=r"""
local signalSample,signalEvents
local signalLog = assert(io.open("@DIR@/signals.tsv","w"))
local eventLog = assert(io.open("@DIR@/signals.events","w"))
signalLog:setvbuf("line")
eventLog:setvbuf("line")
local chains,rules = {@CHAINS@},{@RULES@}
local streak,prior,visitNumber = {},-1,0
local nullable = {@NULLABLE@}
local sizes = {@BYTES@}
local function sample(chain,optional,size)
    local p = chain[1]
    for j=2,#chain do
        local base = memory.checkedU32(p)
        if base == 0 and optional then return "-" end
        if not base or base < 65536 or base % 4 ~= 0 or base+chain[j] > 2147483644 then return "?" end
        p = base+chain[j]
    end
    if size > 0 then
        if p+size>2147483648 then return "?" end
        return memory.checkedDigest(p,size) or "?"
    end
    return memory.checkedU32(p) or "?"
end
local function readSignals()
    local mapped = memory.checkedU32 and memory.checkedU32(@ADDRESS@) == @WORD@
    local values = {}
    for i,chain in ipairs(chains) do
        values[i] = mapped and sample(chain,nullable[i],sizes[i]) or "?"
    end
    return values
end
callback.onFrame(function()
    local n = movie.currentFrame()
    if n >= @END@ then return end
    visitNumber = visitNumber+1
    if n ~= prior+1 then streak = {} end
    prior = n
    signalEvents = {}
    local values = readSignals()
    signalSample = table.concat(values,",")
    signalLog:write(visitNumber,"\t",n,"\t",table.concat(values,"\t"),"\n")
    for i,rule in ipairs(rules) do
        streak[i] = values[rule[1]] == rule[2] and (streak[i] or 0)+1 or 0
        if streak[i] == rule[3] then
            signalEvents[#signalEvents+1] = i
            eventLog:write(visitNumber,"\t",n,"\t",i,"\n") end
    end
end)
"""


def seal(work,info,profile):
    events=[]
    if profile:
        with (work/"signals.tsv").open() as f:
            rows=0
            for rows,line in enumerate(f,1):
                fields=line.split()
                if len(fields)!=2+len(profile["fields"]) or int(fields[0])!=rows:
                    raise TelosError("invalid signal observation")
            if rows!=info["observations"]["rows"]:
                raise TelosError("missing signal observations")
        with (work/"signals.events").open() as f:
            for line in f:
                visit,frame,index=map(int,line.split())
                rule=profile["events"][index-1]
                events.append(dict(visit=visit,frame=frame,name=rule["name"],arg=rule.get("arg"),
                                   source="sampled predicate",rule=index))
        info["signals_sha256"]=digest(work/"signals.tsv")
        info["signal_columns"]=list(profile["fields"])
    epoch=-1
    path=work/"epochs.tsv"
    if path.exists():
        import os
        pending={}
        with path.open() as f:
            for line in f:
                op,pid,n,status,stamp=line.split()
                if op=="start":
                    epoch+=1
                    pending[status]=epoch
                    events.append(dict(epoch=epoch,name="proc.up",frame=int(n),source="libTAS PID"))
                if op=="exit" and pid in pending:
                    events.append(dict(epoch=pending.pop(pid),name="proc.down",frame=int(n),
                                       exit=os.waitstatus_to_exitcode(int(status)),source="waitpid"))
        info["process_starts"]=epoch+1
        info["unconfirmed_children"]=len(pending)
    boundaries=sorted((e["frame"],e["epoch"]) for e in events if e["name"]=="proc.up")
    for e in events:
        if "epoch" not in e:
            e["epoch"]=max((i for n,i in boundaries if n<=e["frame"]),default=0)
    events.sort(key=lambda e:(e["epoch"],e["frame"],e.get("visit",0)))
    output=work/"events.json"
    output.write_text(json.dumps(events,indent=2))
    info["events_sha256"]=digest(output)
