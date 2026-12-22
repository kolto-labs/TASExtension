"""Single-writer live movie editor. Only control/ is shared with the browser."""
import io
import hashlib
import json
import os
import shutil
import subprocess
import time

from .libtas import BUTTONS, KEYS, movie_data, move_key, read_frame
from .supervisor import TelosError


def atomic(path, data):
    tmp = path.with_suffix(".pending")
    with tmp.open("w", encoding="ascii") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def recover_branch(folder, selector):
    """Resolve only committed history. Never follow a path supplied by a manifest."""
    from .libtas_session import digest, read_manifest
    if folder is None or not folder.is_dir():
        raise TelosError("--recover needs a session directory as source")
    manifest = read_manifest(folder)
    branches = folder / "branches"
    index = branches / "history.json"
    if not manifest.get("live") or branches.is_symlink() or index.is_symlink():
        raise TelosError("expected a live session with local history")
    try:
        raw = index.read_bytes()
        if manifest.get("history_sha256") and hashlib.sha256(raw).hexdigest() != manifest["history_sha256"]:
            raise TelosError("committed branch history changed")
        history = json.loads(raw)
        if not history.get("pin") or history["pin"] != manifest["pin"]:
            raise TelosError("branch environment differs from the session")
        number = history["head"] if selector == "head" else int(selector)
        entries = history["history"]
        if type(number) is not int or not 0 <= number < len(entries):
            raise ValueError("unknown branch")
        entry = entries[number]
        path = branches / f"{number}.ltm"
        if path.is_symlink() or entry["movie"] != path.name or digest(path) != entry["sha256"]:
            raise TelosError("committed branch movie changed")
        return path, dict(branch=number, history_sha256=hashlib.sha256(raw).hexdigest(),
                          movie_sha256=entry["sha256"], pin=history["pin"])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise TelosError("invalid committed branch or history") from exc


def controller_script(work, interval, count, target=None):
    from .libtas_session import lua_path
    return (LIVE.replace("@DIR@", lua_path(work)).replace("@EVERY@", str(interval))
            .replace("@END@", str(count)).replace("@TARGET@", str(target or 0)))


# libTAS 1.4.8 calls onFrame before reading hotkeys and before onInput.
# A hold here is independent of the frontend's play/pause toggle.
LIVE = r"""
local root = "@DIR@/"
local seq, held, stopAt, pending = 0, @TARGET@ == 0, @TARGET@, nil
local slots, edits, generation = {}, {}, 0
local receipt = runtime.stateReceipt
local saving, versions, loadSlot, loadCount = nil, {}, nil, nil
local log = assert(io.open(root.."actions.tsv","w"))
log:setvbuf("line")
local result, previous = "ready", -1
local function fail(n, reason)
    local f = assert(io.open(root.."live-failed","a"))
    f:write(n,"\t",reason,"\n")
    f:close()
end
local function publish(n)
    local out = assert(io.open(root.."position.tmp","w"))
    out:write(seq," ",n," ",held and "held" or "playing"," ",result)
    out:write(receipt and " acknowledged" or " provisional")
    for i=1,10 do
        if slots[i] then out:write(" ",i,":",slots[i]) end
    end
    out:close()
    assert(os.rename(root.."position.tmp",root.."position"))
end
callback.onFrame(function()
    local n = movie.currentFrame()
    if saving then
        local version,at = receipt(saving.slot)
        if version > saving.old and at == saving.frame then
            slots[saving.slot], versions[saving.slot] = at, version
            log:write("saved\t",version,"\t",saving.slot,"\t",at,"\n")
        else
            log:write("save_failed\t",saving.slot,"\t",saving.frame,"\n")
            result = "save_failed"
        end
        saving = nil
    end
    if pending then
        local matched = true
        if receipt then
            local version,at,loads = receipt(loadSlot)
            matched = version == versions[loadSlot] and at == pending and loads == loadCount+1
            log:write("load_receipt\t",version,"\t",loadSlot,"\t",at,"\t",loads,"\n")
        end
        if matched and (n == pending or n == pending+1) then
            result = "returned"
            log:write("return\t",n,"\n")
        else
            slots[loadSlot] = nil
            fail(n,"load_failed")
            result, held, stopAt = "load_failed", true, nil
        end
        pending = nil
    elseif n < previous then
        held, slots, result = true, {}, "external_rewind"
    end
    previous = n
    if stopAt and n >= stopAt then
        if stopAt > 0 and n ~= stopAt then
            fail(n,"target_missed")
            result = "target_missed"
        end
        held, stopAt = true, nil
    end
    if n >= @END@ then return end
    publish(n)
    local idle = 0
    repeat
        local f = io.open(root.."operation","r")
        if f then
            local id,op,a,b,c,len = f:read("*n","*n","*n","*n","*n","*n")
            f:close()
            if id == seq+1 then
                seq, result = id, "accepted"
                log:write(id,"\t",n,"\t",op,"\t",a,"\t",b,"\t",c,"\n")
                if op == 1 then held,stopAt = true,nil
                elseif op == 2 then held,stopAt = false,nil
                elseif op == 3 then held,stopAt = false,n+1
                elseif op == 4 and b > n then
                    held,stopAt,result = false,b,"advancing"
                elseif op == 4 then
                    if receipt then
                        local version,at,loads = receipt(a)
                        if version ~= versions[a] or at ~= slots[a] then slots[a] = nil end
                        loadCount = loads
                    end
                    if slots[a] and slots[a]+1 <= b and b < n then
                        loadSlot = a
                        pending,stopAt,held,result = slots[a],b,false,"loading"
                        runtime.loadState(a)
                    else result = "invalid_slot" end
                elseif op == 5 then
                    if held and n <= math.min(b,c) then
                        for i=b,b+len-1 do
                            edits[i] = edits[i] or {}
                            edits[i][a] = 0
                        end
                        for i=c,c+len-1 do
                            edits[i] = edits[i] or {}
                            edits[i][a] = 1
                        end
                        for slot,at in pairs(slots) do
                            if at >= math.min(b,c)-1 then slots[slot] = nil end
                        end
                    else result = "too_late" end
                end
                idle = 0
                publish(n)
            end
        end
        if held then
            runtime.sleepMS(20)
            idle = idle+1
            if idle >= 15000 then
                fail(n,"controller_timeout")
                result,held = "controller_timeout",false
                publish(n)
            end
        end
    until not held
    if not pending and (n == 1 or (n > 1 and n % @EVERY@ == 0)) then
        generation = generation+1
        local slot = (generation-1)%10+1
        if receipt then
            slots[slot], versions[slot] = nil, nil
            saving = {slot=slot,frame=n,old=receipt(slot)}
        else
            slots[slot] = n
        end
        runtime.saveState(slot)
        log:write("request\t",generation,"\t",slot,"\t",n,"\n")
    end
end)
callback.onInput(function()
    local n = movie.currentFrame()
    local patch = edits[n]
    if patch then
        for value=0,1 do
            for key,want in pairs(patch) do
                if want == value then
                    local seen
                    if key < 0 then
                        input.setMouseButtons(-key-1,want)
                        seen = input.getMouseButtons(-key-1)
                    else
                        input.setKey(key,want)
                        seen = input.getKey(key)
                    end
                    log:write("input\t",n,"\t",key,"\t",seen,"\n")
                    if seen ~= want then
                        fail(n,"input_failed")
                        held, result = true,"input_failed"
                    end
                end
            end
        end
    end
end)
"""


class Editor:
    def __init__(self, work, pin):
        from .libtas_session import digest
        self.work = work
        self.control = work / "control"
        self.control.mkdir(mode=0o700)
        self.branches = work / "branches"
        self.branches.mkdir()
        self.current = self.branches / "0.ltm"
        shutil.copyfile(work / "movie.ltm", self.current)
        self.history = [{"movie": self.current.name, "sha256": digest(self.current)}]
        self.head = self.seq = self.request = 0
        self.pending = None
        self.error = ""
        self.last_view = None
        self.pin = pin
        self.commit()

    def commit(self):
        from .libtas_session import digest
        self.current = self.branches / self.history[self.head]["movie"]
        if digest(self.current) != self.history[self.head]["sha256"]:
            raise TelosError("branch movie changed outside the controller")
        data = dict(head=self.head, history=self.history, pin=self.pin, verified=False)
        atomic(self.branches / "history.json", json.dumps(data))
        self.inputs, self.rate, self.count = movie_data(self.current)
        self.offsets = []
        rows = io.BytesIO(self.inputs["inputs"])
        for i, row in enumerate(rows):
            if i % 1024 == 0:
                self.offsets.append(rows.tell() - len(row))

    def window(self, n):
        start = max(n-5, 0)
        rows = io.BytesIO(self.inputs["inputs"])
        rows.seek(self.offsets[start//1024])
        for _ in range(start%1024):
            rows.readline()
        result = []
        for frame in range(start, min(start+12, self.count)):
            try:
                rate, note = read_frame(rows.readline().decode("ascii").strip(), self.rate)
            except ValueError:
                rate, note = None, "opaque movie frame"
            result.append([frame, rate, note])
        return result

    def issue(self, req, n, state, slots):
        from .libtas_session import digest
        op = req["op"]
        args = [0, 0, 0]
        length = 1
        code = {"pause":1, "play":2, "step":3, "seek":4, "move":5, "undo":5, "redo":5}[op]
        if code >= 3 and state != "held":
            raise ValueError("pause first")
        if code == 4:
            target = int(req["target"])
            if target == n or not 1 <= target < self.count:
                raise ValueError("choose a different playable frame")
            eligible = [(at, slot) for slot, at in slots.items() if at+1 <= target < n]
            if target > n:
                eligible = [(0,0)]
            if not eligible:
                raise ValueError("no earlier slot, use --recover head --live --pause-at with this session")
            args = [max(eligible)[1], target, 0]
        if code == 5:
            if op == "move":
                key, old, new = req["key"], int(req["old"]), int(req["new"])
                if min(old, new) < n:
                    raise ValueError("rewind to before both inputs first")
                child = len(self.history)
                path = self.branches / f"{child}.ltm"
                length = int(req.get("length",1))
                if not 1 <= length <= 36000:
                    raise ValueError("live ranges must span 1..36000 frames")
                move_key(self.current, path, key, old, new, length)
                entry = dict(parent=self.head, length=length, key=key, old=old, new=new,
                             movie=path.name, sha256=digest(path), fork=min(old,new))
                self.history.append(entry)
            else:
                undo = op == "undo"
                index = self.head if undo else int(req["branch"])
                if not 0 < index < len(self.history):
                    raise ValueError("choose a valid branch")
                item = self.history[index]
                if not undo and item["parent"] != self.head:
                    raise ValueError("select a direct child for redo")
                child = item["parent"] if undo else index
                key, old, new = item["key"], item["old"], item["new"]
                length = item["length"]
                if undo:
                    old, new = new, old
                if min(old,new) < n:
                    raise ValueError("rewind before the edit first")
            args = [-1-BUTTONS.index(key) if key in BUTTONS else KEYS[key], old, new]
            self.pending = child
        if code == 5:
            # Persist the proposed edit before dispatch. On a crash the
            # committed head remains authoritative until the acknowledgement.
            atomic(self.branches/"proposed.json", json.dumps(dict(
                head=self.head, pending=self.pending, history=self.history)))
        self.seq += 1
        atomic(self.work / "operation", " ".join(map(str, [self.seq, code, *args, length]))+"\n")

    def poll(self):
        pos = self.work / "position"
        if not pos.exists():
            return
        ack, frame, state, result, confirmations, *marks = pos.read_text().split()
        n = int(frame)
        slots = {int(s):int(t) for s,t in (m.split(":") for m in marks)}
        if int(ack) == self.seq:
            if self.pending is not None:
                if result == "accepted":
                    self.head = self.pending
                self.pending = None
                self.commit()
            cmd = self.control / "command.json"
            if cmd.exists() and cmd.stat().st_size <= 2048:
                try:
                    req = json.loads(cmd.read_text())
                    if req["id"] == self.request + 1:
                        self.request += 1
                        self.error = ""
                        self.issue(req, n, state, slots)
                except (TypeError, KeyError, ValueError, TelosError) as exc:
                    self.error = str(exc)
        view = dict(frame=n, count=self.count, state=state, result=result, slots=slots,
                    confirmations=confirmations,
                    id=self.request, busy=int(ack)!=self.seq, error=self.error,
                    branch=self.head, rows=self.window(min(n,self.count-1)),
                    children=[i for i,item in enumerate(self.history) if item.get("parent")==self.head])
        if self.pin.get("observer"):
            path = self.work / "observations.tsv"
            if path.is_file():
                with path.open("rb") as trace:
                    trace.seek(max(0, os.fstat(trace.fileno()).st_size-512))
                    lines = trace.read().splitlines()
                if lines and len(lines[-1].split()) == 9:
                    from .libtas_evidence import FIELDS
                    view["sample"] = dict(zip(FIELDS, map(int,lines[-1].split())))
        if view == self.last_view:
            return
        self.last_view = view
        # Status is disposable. Avoid an fsync on every browser update.
        status = self.control / "status.json"
        tmp = self.control / "view.tmp"
        tmp.write_text(json.dumps(view),encoding="ascii")
        tmp.replace(status)

    def run(self, argv, env, cwd):
        with subprocess.Popen(argv, env=env, cwd=cwd) as proc:
            try:
                while proc.poll() is None:
                    self.poll()
                    time.sleep(.05)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                atomic(self.control / "status.json", json.dumps({"state":"closed"}))
        if self.pending is not None:
            raise TelosError("edit not acknowledged, recover from branches/")
        tmp = self.work / "selected.ltm"
        shutil.copyfile(self.current, tmp)
        tmp.replace(self.work / "movie.ltm")
        return proc
