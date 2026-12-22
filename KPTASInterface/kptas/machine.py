"""Whole-guest rewind. Movie lineage and replay evidence stay on the host."""
from bisect import bisect_left
import hashlib
import io
import json
import re
import secrets
import shutil
import sqlite3
import time

from .libtas import write_movie, MAX_BYTES, movie_data, movie_settings, read_frame
from .libtas_evidence import FIELDS, K1_TEXT
from .libtas_live import Editor, atomic, recover_branch
from .libtas_session import FORMAT, digest, read_manifest, save_manifest
from .machine_qmp import machine
from . import machine_state, movie_media
from .movie_take import Take
from .supervisor import TelosError


def snapshot_operation(operation):
    # Bad monitor replies must never fall through to the recoverable UI errors.
    def guarded(*args):
        try:
            return operation(*args)
        except (ValueError,KeyError,TypeError,OverflowError) as exc:
            raise TelosError(f"invalid {operation.__name__} response") from exc
    return guarded


class EarlyClose(TelosError):
    """The frontend reaped a cleanly exited child before the next input."""


def packet(reader):
    data = reader.readline(32768)
    if not data.endswith(b"\n"):
        raise TelosError("incomplete machine frame")
    return data[:-1].decode("ascii")


def admit(path,virtio):
    files, rate, count = movie_data(path)
    if count < 2 or movie_settings(files)["General"].getboolean("auto_restart",False):
        raise TelosError("machine playback requires explicit restart rows and no auto-restart")
    for n, raw in enumerate(io.BytesIO(files["inputs"])):
        line = raw.rstrip(b"\r\n").decode("ascii")
        if line.startswith("|FR|"):
            if not virtio or not 1<=n<count-1 or not re.fullmatch(r"\|FR\|(?:T[1-9]\d{0,3}:1\|)?",line):
                raise ValueError(f"restart {n} needs virtio, an isolated row and a following input")
            line = line[3:]
        hz,note = read_frame(line,rate)
        if not n and (hz != rate or note != "."):
            raise TelosError("reserve row zero for startup")
        for field in line[1:-1].split("|"):
            if field.startswith("M"):
                parts = field[1:].split(":")
                if not all(-2**31 <= int(v) < 2**31 for v in parts[:2]+parts[4:]):
                    raise TelosError(f"mouse overflow at frame {n}")
            if field.startswith("K"):
                keys = [int(k,16) for k in field[1:].split(":")]
                if len(set(keys)) != len(keys):
                    raise TelosError(f"duplicate keys at frame {n}")
    return count


class MachineEditor(Editor):
    def __init__(self,work,pin,link,args,db,parent):
        super().__init__(work,pin)
        self.monitor,self.uart,self.reader,_ = link
        self.wheel = True
        self.slots = {}
        self.serial = self.checked = 0
        self.audio = movie_media.MonitorAudio() if args.listen else None
        self.replay = args.replay
        self.audit = args.audit_state
        self.preview = args.preview
        self.preview_due = 0
        self.screen = None
        self.take = None
        self.alt_down = False
        self.guest_seal = None
        self.interval = args.every
        self.capacity = args.slots
        self.db = db
        self.waiting = None
        self.n = 1
        self.result = "ready"
        self.uart.settimeout(300)
        self.held = args.target == 1 and not self.replay
        self.target = None if args.target == 1 else args.target
        if parent:
            self.reopen(args.source,parent)
            return
        db.executescript("""
            CREATE TABLE visits(id INTEGER PRIMARY KEY, frame INTEGER, branch INTEGER,
                prefix TEXT, evidence TEXT, input TEXT, acknowledged INTEGER DEFAULT 0);
            CREATE INDEX lineage ON visits(frame,prefix);
            CREATE TABLE markers(frame INTEGER, prefix TEXT, label TEXT,
                PRIMARY KEY(frame,prefix,label));
            CREATE TABLE events(id INTEGER PRIMARY KEY, frame INTEGER, kind TEXT, details TEXT);
        """)
        self.uart.sendall(b"+")

    def reopen(self,source,parent):
        # QEMU was launched from the immutable first input boundary. The
        # current branch may have changed every input from there onwards.
        history = json.loads((source/"branches/history.json").read_text())
        self.slots = {int(k):v for k,v in parent["slots"].items()}
        self.serial = parent["serial"]
        self.capacity = max(self.capacity,len(self.slots))
        for i,item in enumerate(history["history"]):
            path = source/"branches"/f"{i}.ltm"
            dest = self.branches/path.name
            if i:
                shutil.copyfile(path,dest)
            if item["movie"] != dest.name or digest(dest) != item["sha256"]:
                raise TelosError("saved movie changed")
        self.history,self.head = history["history"],history["head"]
        self.commit()
        slot = self.slots[1]
        if slot["frame"] != 1 or slot["prefix"] != self.prefix_before(1):
            raise TelosError("incompatible machine startup state")
        nonce = secrets.token_hex(8)
        self.uart.sendall(f"?{nonce}\n".encode())
        self.compare(slot["evidence"],self.observe(nonce))
        self.monitor.pause()
        self.log("reopened",tag=slot["tag"])
        self.sample = slot["evidence"]
        if self.target and any(1 < s["frame"] <= self.target for s in self.available().values()):
            self.restore(self.target)
        self.result = "reopened"

    def log(self,kind,**details):
        self.db.execute("INSERT INTO events(frame,kind,details) VALUES(?,?,?)",
                        (self.n,kind,json.dumps(details)))
        self.db.commit()

    def observe(self,token="-"):
        try:
            return self.read_sample(token)
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            raise TelosError("malformed game observation") from exc

    def read_sample(self,token):
        line = packet(self.reader)
        if token=="-" and self.pin["guest"].get("epoch_protocol"):
            closed = re.fullmatch(r"CLOSED (\d+) (\d+)",line)
            if (closed and self.n>1 and int(closed[1])==bisect_left(self.restarts,self.n)
                    and int(closed[2])==self.n-1):
                raise EarlyClose(f"process {closed[1]} exited after frame {closed[2]}")
        parts = line.split()
        process = {}
        if self.pin["guest"].get("epoch_protocol")==1 and len(parts)==13:
            files = parts.pop()
            epoch = int(parts.pop())
            expected = bisect_left(self.restarts,self.n)
            valid_files = files=="-" if epoch==0 else re.fullmatch("[a-f0-9]{64}",files)
            if epoch!=expected or not valid_files:
                raise TelosError(f"unexpected process epoch at {self.n}")
            process = dict(epoch=epoch,restart_files=files)
        elif self.pin["guest"].get("epoch_protocol"):
            raise TelosError(f"missing process observation at {self.n}")
        if len(parts) != 11 or parts[:3] != ["F",token,str(self.n)]:
            raise TelosError(f"lost input boundary {self.n}: {line[:180]}")
        _,_,_,sec,ns,image,values,signals,engine,events,media = parts
        if self.pin["guest"]["pin"]["observer"]:
            sample = dict(zip(FIELDS,map(int,values.split(",")),strict=True))
            if sample["mapped"] != 1:
                raise TelosError("K1 mapping unavailable")
        elif values == "-" and signals != "-":
            sample = dict(frame=self.n,mapped=0)
        else:
            raise TelosError("missing game signals")
        if (sample["frame"] != self.n or
                not re.fullmatch("[a-f0-9]{64}",image) or "?" in signals or "?" in engine):
            raise TelosError(f"incomplete game observation at {self.n}")
        labels = self.pin["guest"]["events"]
        indexes = [] if events == "-" else list(map(int,events.split(",")))
        if any(i<1 or i>len(labels) for i in indexes):
            raise TelosError("unknown guest event")
        from .movie_engine import COLUMNS
        guest = self.pin["guest"]
        if guest["pin"].get("game_trace"):
            fields = engine.split(",")
            if len(fields)!=len(COLUMNS) or fields[0]!=str(self.n):
                raise TelosError("incomplete game engine trace")
            engine = dict(zip(COLUMNS,fields))
            if engine["join_mode"]!=str(int(guest["pin"]["workers"]=="join")):
                raise TelosError("worker model changed during playback")
        elif engine != "-":
            raise TelosError("unexpected game trace")
        if guest["fields"]:
            signals = dict(zip(guest["fields"],signals.split(","),strict=True))
        output = movie_media.parse(media)
        self.pcm = None
        if self.pin["guest"]["virtio"]:
            size = output["pcm_bytes"]
            if not 0<=size<=8<<20:
                raise TelosError("invalid PCM size")
            self.pcm = self.reader.read(size)
            if len(self.pcm)!=size or hashlib.sha256(self.pcm).hexdigest()!=output["pcm"]:
                raise TelosError("guest PCM transport diverged")
        events = [labels[i-1] for i in indexes]
        if process and (self.n==1 or (epoch and self.restarts[epoch-1]==self.n-1)):
            events.insert(0,"proc.up")
        return dict(sec=int(sec),ns=int(ns),image=image,signals=signals,engine=engine,
                    **process,**output,events=events,**sample)

    def compare(self,want,seen):
        diff = {}
        for k in sorted(want.keys() | seen.keys()):
            left,right = want.get(k),seen.get(k)
            if isinstance(left,dict) and isinstance(right,dict):
                for field in sorted(left.keys() | right.keys()):
                    if left.get(field)!=right.get(field):
                        diff[f"{k}.{field}"] = [left.get(field),right.get(field)]
            elif left!=right:
                diff[k] = [left,right]
        if diff:
            self.log("divergence",branch=self.head,changes=diff)
            raise TelosError(f"game diverged at {self.n}: {', '.join(diff)}")

    def prefix_before(self,n):
        if self.take and n == self.n:
            return self.take.prefix.hexdigest()
        return self.prefix_digest(n-1)

    def available(self):
        return {i:s for i,s in self.slots.items()
                if (not self.take or s["frame"] <= self.take.start) and s["prefix"] == self.prefix_before(s["frame"])}

    @snapshot_operation
    def checkpoint(self):
        if any(s["frame"] == self.n for s in self.available().values()):
            return
        if shutil.disk_usage(self.work).free < self.pin["ram"]*2**20 + 512*2**20:
            raise TelosError("insufficient space for another machine checkpoint")
        self.serial += 1
        entry = dict(frame=self.n,prefix=self.prefix_before(self.n),branch=self.head,
                     evidence=self.sample,tag=self.serial)
        entry["receipt"] = self.monitor.snapshot("savevm",self.serial)
        if self.audit:
            entry["state"] = machine_state.capture(self.monitor,self.work,self.pin["ram"])
        self.log("saved",**entry)
        if len(self.slots) == self.capacity:
            # Slot one is the permanent boot fallback.
            victim = min((i for i in self.slots if i != 1),key=lambda i:self.slots[i]["tag"])
            old = self.slots.pop(victim)
            self.monitor.snapshot("delvm",old["tag"])
            self.log("evicted",tag=old["tag"])
        else:
            victim = len(self.slots)+1
        self.slots[victim] = entry

    @snapshot_operation
    def restore(self,target):
        entry = max((s for s in self.available().values() if s["frame"] <= target),
                    key=lambda s:s["frame"])
        if self.audio:
            self.audio.close()
        self.log("restoring",target=target,tag=entry["tag"])
        receipt = self.monitor.snapshot("loadvm",entry["tag"])
        if receipt != entry["receipt"]:
            raise TelosError("machine checkpoint receipt changed")
        if self.audit:
            machine_state.verify(self.monitor,self.work,self.pin["ram"],entry)
        self.n = entry["frame"]
        self.checked = 0
        self.alt_down = False
        nonce = secrets.token_hex(8)
        self.monitor.resume()
        self.uart.sendall(f"?{nonce}\n".encode())
        observed = self.observe(nonce)
        self.monitor.pause()
        self.compare(entry["evidence"],observed)
        self.sample = observed
        self.log("restored",tag=entry["tag"])
        self.result = "restored"

    def rules(self):
        guest = self.pin["guest"]
        return (["proc.up"] if guest.get("epoch_protocol") else []) + guest["events"]

    def milestones(self):
        if not self.rules():
            return []
        results = []
        for n,prefix,label in self.db.execute(
                "SELECT frame,prefix,label FROM markers ORDER BY frame DESC LIMIT 256"):
            if self.take and n > self.take.start:
                continue
            if prefix == self.prefix_before(n):
                results.append([n,label])
                if len(results) == 24:
                    break
        return results

    def observe_events(self):
        labels = self.sample["events"]
        for label in labels:
            self.db.execute("INSERT OR IGNORE INTO markers VALUES(?,?,?)",
                            (self.n,self.prefix_before(self.n),label))
        if labels:
            self.db.commit()
        if self.waiting:
            label,start,deadline = self.waiting
            if label in labels or self.n >= deadline:
                self.result = "event" if label in labels else "timeout"
                self.log(self.result,label=label,start=start,elapsed=self.n-start)
                self.held,self.waiting = True,None

    def publish(self):
        if self.preview and (time.monotonic() >= self.preview_due or
                             self.held and (not self.screen or self.screen["frame"] != self.n)):
            path = self.work/"display.png"
            self.monitor.execute("screendump",filename=str(path),format="png")
            if path.stat().st_size > 16*1024*1024:
                raise TelosError("guest display exceeded preview budget")
            self.screen = dict(frame=self.n,sha256=digest(path))
            path.replace(self.control/"display.png")
            self.preview_due = time.monotonic()+.2
        status = dict(rules=self.rules(),waiting=self.waiting,
                      markers=self.milestones() if self.held else [],screen=self.screen,boot=0,frame=self.n,count=self.count,branch=self.head,
            can_restart=self.pin["guest"].get("epoch_protocol")==1 and self.pin["guest"]["virtio"],
            machine=True, recording=self.take.states if self.take else None, generation=self.serial,checked=self.checked,
            id=self.request,state="held" if self.held else "playing",
            result=self.result,stop=True,wheel=True,busy=False,error=self.error,
            sample=self.sample,rows=self.window(self.n),confirmations="acknowledged",
            slots={i:s["frame"] for i,s in self.available().items()},
            children=[i for i,e in enumerate(self.history) if e.get("parent")==self.head])
        tmp = self.control/"status.tmp"
        tmp.write_text(json.dumps(status))
        tmp.replace(self.control/"status.json")

    def edit(self,req):
        previous = self.head
        if req["op"] in ("undo","redo"):
            undo = req["op"] == "undo"
            index = self.head if undo else int(req["branch"])
            if not 0 < index < len(self.history):
                raise ValueError("invalid branch")
            entry = self.history[index]
            if self.n > entry["fork"] or (not undo and entry["parent"] != self.head):
                raise ValueError("seek before the selected edit first")
            self.pending = entry["parent"] if undo else index
        elif req["op"] in ("focus","restart"):
            start = self.position()
            data = self.inputs["inputs"]
            end = data.find(b"\n",start)
            if end==-1:
                end = len(data)
            line = data[start:end].rstrip(b"\r")
            if req["op"]=="restart":
                guest = self.pin["guest"]
                if not guest.get("epoch_protocol") or not guest["virtio"] or self.n>=self.count-1:
                    raise ValueError("restart needs a current virtio session and a following frame")
                if not re.fullmatch(rb"\|(?:FR\|)?(?:T[1-9]\d{0,3}:1\|)?",line):
                    raise ValueError("select a blank input row for restart")
                line = line[3:] if line.startswith(b"|FR|") else b"|FR"+line
            else:
                line = line.replace(b"|FF|",b"|") if b"|FF|" in line else b"|FF"+line
                read_frame(line.decode("ascii"),self.rate)
            changed = data[:start]+line+data[end:]
            if len(changed)>MAX_BYTES:
                raise ValueError("flag edit exceeds movie length limit")
            child = len(self.history)
            path = self.branches/f"{child}.ltm"
            write_movie(path,dict(self.inputs,inputs=changed))
            self.history.append(dict(parent=self.head,fork=self.n,length=1,provenance=req["op"]+" toggle",
                                     movie=path.name,sha256=digest(path)))
            self.pending = child
        elif req["op"] == "record":
            self.punch(dict(req,op="press",at=self.n,_recorded=True),self.n)
        else:
            try:
                self.issue(req,self.n,"held",{})
            except TelosError as exc:
                if self.pending is None:
                    raise ValueError(str(exc)) from exc
                raise
        self.head,self.pending = self.pending,None
        self.commit()
        self.log("branch",parent=previous,head=self.head,command=req)
        self.result = "edited"

    def finish_take(self):
        if self.take:
            self.take.finish(self)
            self.take = None

    def command(self):
        from .live_server import read_control
        try:
            req = read_control(self.control/"command.json",2048)
        except (FileNotFoundError,ValueError):
            return False
        if not isinstance(req,dict) or req.get("id") != self.request+1:
            return False
        self.request += 1
        self.error = ""
        op = req.get("op")
        self.log("command",request=req)
        if self.waiting and op not in ("pause","stop"):
            raise ValueError("pause to cancel the event wait")
        if op in ("pause","stop"):
            self.waiting = None
        if op in ("pause","stop","finish"):
            self.finish_take()
        if op == "finish":
            return False
        if op in ("hold","lift","motion"):
            take = self.take or Take(self)
            if op=="motion":
                take.set_motion(req["mode"],int(req["x"]),int(req["y"]))
            else:
                take.set_key(req["key"],op=="hold")
            if not self.take:
                self.log("take-begin",parent=take.parent,movie=self.history[take.parent]["sha256"],
                         branch=take.child,after=self.db.execute("SELECT COALESCE(MAX(id),0) FROM visits").fetchone()[0])
            self.take = take
            self.held,self.target = False,None
            return False
        if self.take:
            raise ValueError("finish recording first")
        if op == "stop":
            self.checkpoint()
            return True
        if op == "pause":
            if self.audio:
                self.audio.close()
            self.held,self.target = True,None
        elif op == "play":
            self.held,self.target = False,None
        elif op == "record" and not self.held:
            self.edit(req)
        elif not self.held:
            raise ValueError("pause before editing or seeking")
        elif op == "until":
            label,limit = req["event"],int(req["limit"])
            if label not in self.rules() or not 1 <= limit < self.count-self.n:
                raise ValueError("choose an event and a timeout within the remaining movie")
            self.waiting = label,self.n,self.n+limit
            self.held,self.target,self.result = False,None,"waiting"
        elif op == "step":
            self.held,self.target = False,self.n+1
        elif op == "seek":
            target = int(req["target"])
            if not 1 <= target < self.count:
                raise ValueError("choose a playable frame")
            if target < self.n:
                self.restore(target)
            self.held = self.n == target
            self.target = None if self.held else target
        elif op in ("press","release","wheel","pointer","move","undo","redo","focus","restart"):
            self.edit(req)
        elif op == "save":
            self.checkpoint()
        else:
            raise ValueError("unsupported machine command")
        return False

    def position(self):
        data = self.inputs["inputs"]
        pos = self.offsets[self.n//1024]
        for _ in range(self.n%1024):
            pos = data.index(b"\n",pos)+1
        return pos

    def advance(self):
        prefix = self.prefix_before(self.n)
        data = self.inputs["inputs"]
        pos = self.position()
        row = data[pos:pos+1026].split(b"\n",1)[0].rstrip(b"\r").decode("ascii")
        if row.startswith("|FR|"):
            self.finish_take()
            if not self.replay:
                self.checkpoint()
            if self.audio:
                self.audio.close()
        else:
            read_frame(row,self.rate)
        branch = self.head
        if self.take:
            try:
                row,encoded,end = self.take.prepare(self,row)
            except ValueError as exc:
                self.finish_take()
                self.held,self.error = True,str(exc)
                return False
            branch = self.take.child
        _,note = read_frame(row[3:] if row.startswith("|FR|") else row,self.rate)
        keys = set(note.split())
        if "f4" in keys and keys.intersection(("lalt","ralt")):
            if not self.replay and not self.take and not self.alt_down:
                self.checkpoint()
            self.log("altf4-input",branch=branch,epoch=self.sample.get("epoch"))
            self.alt_down = True
        else:
            self.alt_down = False
        visit = self.db.execute("""INSERT INTO visits(frame,branch,prefix,evidence,input)
            VALUES(?,?,?,?,?)""",(self.n,branch,prefix,json.dumps(self.sample),row)).lastrowid
        self.db.commit()
        record = f"{self.n} {branch} {row}"
        self.monitor.resume()
        self.uart.sendall(f"I {record}\n".encode())
        if packet(self.reader) != "A "+record:
            raise TelosError(f"missing frontend acknowledgement at {self.n}")
        if self.take:
            after = self.take.prefix.copy()
            after.update(encoded)
            self.db.execute("INSERT INTO events(frame,kind,details) VALUES(?,?,?)",
                            (self.n,"take-ack",json.dumps(dict(visit=visit,prefix=after.hexdigest()))))
        self.db.execute("UPDATE visits SET acknowledged=1 WHERE id=?",(visit,))
        self.db.commit()
        if self.take:
            self.take.acknowledge(encoded,end)
        if row.startswith("|FR|"):
            self.log("restart-request",branch=branch,next_frame=self.n+1)
        self.n += 1
        return True

    def run_machine(self):
        while self.n < self.count:
            if self.result == "reopened":
                self.result = "restored"
            else:
                try:
                    self.sample = self.observe()
                except EarlyClose as exc:
                    if self.replay:
                        raise
                    self.monitor.pause()
                    self.finish_take()
                    self.log("early-close",after=self.n-1,branch=self.head)
                    self.restore(self.n-1)
                    self.waiting,self.target,self.held = None,None,True
                    self.result = "early-close"
                    self.error = f"{exc}. Restored frame {self.n} for correction."
                else:
                    self.monitor.pause()
            old = self.db.execute("""SELECT evidence FROM visits WHERE frame=? AND prefix=?
                AND acknowledged=1 ORDER BY id LIMIT 1""",(self.n,self.prefix_before(self.n))).fetchone()
            if old:
                self.compare(json.loads(old[0]),self.sample)
                self.checked += 1
            self.observe_events()
            if self.audio:
                if self.held or self.target or self.waiting:
                    self.audio.close()
                elif self.pcm:
                    self.audio.play(self.pcm,self.sample)
            if self.n == self.target:
                self.target,self.held = None,True
            if self.replay:
                self.advance()
                continue
            if not self.take and (self.n == 1 or self.n % self.interval == 0):
                self.checkpoint()
            self.publish()
            last_health = time.monotonic()
            while True:
                previous = self.request
                try:
                    if self.command():
                        return "stopped"
                except (ValueError,KeyError,TypeError,OverflowError) as exc:
                    self.error = str(exc)
                if previous != self.request:
                    self.publish()
                if not self.held:
                    if self.advance():
                        break
                    self.publish()
                if time.monotonic()-last_health >= 2:
                    self.monitor.require_stopped()
                    last_health = time.monotonic()
                time.sleep(.025)
        self.finish_take()
        final = packet(self.reader)
        if self.pin["guest"].get("epoch_protocol"):
            match = re.fullmatch(r"EXIT 0 (\d+) ([a-f0-9]{64}) ([a-f0-9]{64})",final)
            if not match or int(match[1])!=len(self.restarts)+1:
                raise TelosError(f"missing guest completion receipt: {final[:128]}")
            self.guest_seal = dict(processes=int(match[1]),files=match[2],manifest=match[3])
            self.log("guest-sealed",**self.guest_seal)
        elif final != "EXIT 0":
            raise TelosError(f"guest did not finish playback: {final[:128]}")
        return "frontend_exited"


def command(ctx,args):
    work = args.out.expanduser().resolve()
    args.source = args.source.expanduser().resolve(strict=True)
    parent = None
    if args.source.is_dir():
        parent = read_manifest(args.source)
        if (args.image or parent.get("mode") != "machine" or
                parent["status"] not in ("stopped","frontend_exited") or not parent.get("disk_sha256")):
            raise TelosError("reopen a sealed machine session without --image")
        if parent.get("protocol") != 2:
            raise TelosError("older checkpoints lack the media protocol. Start a new session from the branch movie")
        if args.audit_state and not parent["audit_state"]:
            raise TelosError("parent lacks physical checkpoint digests")
        args.audit_state = parent["audit_state"]
        args.virtio = parent["pin"]["guest"]["virtio"]
        recover_branch(args.source,"head")
        image = args.source/"machine.qcow2"
    elif args.image:
        image = args.image.expanduser().resolve(strict=True)
    else:
        raise TelosError("supply --image for a new machine")
    if args.listen and (not args.virtio or not shutil.which("aplay")):
        raise TelosError("--listen needs a virtio session and host aplay")
    if args.replay and (not parent or args.target != 1 or args.preview):
        raise TelosError("--replay requires a sealed session starting at frame 1 without previews")
    if args.headless and not args.preview and not args.replay:
        raise TelosError("enable --preview for headless machine editing")
    if not 2 <= args.slots <= 64 or args.every < 1 or not 1024 <= args.ram <= 32768:
        raise TelosError("choose 2..64 slots, a positive interval and 1024..32768 MiB")
    work.mkdir(mode=0o700,parents=True,exist_ok=False)
    (work/".gitignore").write_text("*\n")
    shutil.copyfile(args.source/"movie.ltm" if parent else args.source,work/"movie.ltm")
    if parent:
        shutil.copyfile(args.source/"machine.sqlite",work/"machine.sqlite")
        if (digest(work/"machine.sqlite") != parent["evidence_sha256"] or
                digest(work/"movie.ltm") != parent["origin_movie_sha256"]):
            raise TelosError("parent movie or evidence changed")
    try:
        count = admit(work/"movie.ltm",args.virtio)
    except ValueError as exc:
        raise TelosError(f"unsupported machine input: {exc}") from exc
    if not 1 <= args.target < count:
        raise TelosError("initial target outside the movie")
    info = dict(format=FORMAT,status="booting",mode="machine",live=True,protocol=2,audit_state=args.audit_state,replay=args.replay,tier="unverified",
                frames=count,origin_movie_sha256=digest(work/"movie.ltm"))
    save_manifest(work,info)
    editor = None
    try:
        with machine(work,image,args.ram,args.headless,parent,args.virtio) as link:
            _,_,reader,identity = link
            if parent:
                hello = parent["pin"]["guest"]
                info["parent"] = digest(args.source/"run.json")
            else:
                line = packet(reader)
                if not line.startswith("KPTAS2 "):
                    raise TelosError("expected dedicated guest UART without a login console")
                hello = json.loads(line[7:])
                if hello.get("epoch_protocol")!=1:
                    raise TelosError("update the guest for process receipts")
            profile = hello["pin"].get("observer") or {}
            required = args.profile_sha256 or (parent and parent["pin"]["guest"]["pin"]["signals"])
            if (hello["virtio"] != args.virtio or hello["movie"] != info["origin_movie_sha256"] or
                    (required and required != hello["pin"]["signals"]) or
                    (not required and profile.get("text") != K1_TEXT)):
                raise TelosError("guest image or movie differs from the requested session")
            info["pin"] = dict(machine=identity,ram=args.ram,guest=hello)
            db = sqlite3.connect(work/"machine.sqlite")
            try:
                editor = MachineEditor(work,info["pin"],link,args,db,parent)
                info["status"] = "running"
                save_manifest(work,info)
                if not args.replay:
                    print(f"Connect Stasis to {editor.control}",flush=True)
                info["status"] = editor.run_machine()
            finally:
                try:
                    if editor:
                        if editor.audio:
                            editor.audio.close()
                        editor.finish_take()
                finally:
                    db.close()
        shutil.copyfile(editor.current,work/"selected.ltm")
        if digest(work/"selected.ltm") != editor.history[editor.head]["sha256"]:
            raise TelosError("selected branch changed while exporting")
        info.update(disk_sha256=digest(work/"machine.qcow2"),slots=editor.slots,serial=editor.serial,
                    movie_sha256=digest(work/"selected.ltm"))
        if editor.guest_seal:
            info["guest_completion"] = editor.guest_seal
            if (args.replay and parent.get("guest_completion") and
                    editor.guest_seal["files"] != parent["guest_completion"]["files"]):
                raise TelosError("final guest file tree changed during continuation")
        if args.replay:
            info["continuation"] = dict(boundaries=count-1,matched=editor.checked,
                                        unseen=count-1-editor.checked,independent_boot=False)
    except BaseException as exc:
        info.update(status="failed",failure=str(exc))
        raise
    finally:
        if editor:
            atomic(editor.control/"status.json",json.dumps(dict(state="closed",error=info.get("failure"))))
            info.update(history_sha256=digest(editor.branches/"history.json"),selected_branch=editor.head,
                        evidence_sha256=digest(work/"machine.sqlite"))
        save_manifest(work,info)
    return 0
