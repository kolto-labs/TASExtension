"""Whole-guest rewind. Movie lineage and replay evidence stay on the host."""
import io
import json
import re
import secrets
import shutil
import sqlite3
import time

from .libtas import movie_data, movie_settings, read_frame
from .libtas_evidence import FIELDS, K1_TEXT
from .libtas_live import Editor, atomic, recover_branch
from .libtas_session import FORMAT, digest, read_manifest, save_manifest
from .machine_qmp import machine
from .movie_take import Take
from .supervisor import TelosError


def packet(reader):
    data = reader.readline(8192)
    if not data.endswith(b"\n"):
        raise TelosError("incomplete machine frame")
    return data[:-1].decode("ascii")


def admit(path):
    files, rate, count = movie_data(path)
    if count < 2 or movie_settings(files)["General"].getboolean("auto_restart",False):
        raise TelosError("machine playback needs one uninterrupted movie")
    for n, raw in enumerate(io.BytesIO(files["inputs"])):
        line = raw.rstrip(b"\r\n").decode("ascii")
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
        self.replay = args.replay
        self.preview = args.preview
        self.preview_due = 0
        self.screen = None
        self.take = None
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
        parts = line.split()
        if len(parts) != 10 or parts[:3] != ["F",token,str(self.n)]:
            raise TelosError(f"lost input boundary {self.n}: {line[:180]}")
        _,_,_,sec,ns,image,values,signals,engine,events = parts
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
        return dict(sec=int(sec),ns=int(ns),image=image,signals=signals,engine=engine,
                    events=[labels[i-1] for i in indexes],**sample)

    def compare(self,want,seen):
        diff = {k:[v,seen.get(k)] for k,v in want.items() if v != seen.get(k)}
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

    def checkpoint(self):
        if any(s["frame"] == self.n for s in self.available().values()):
            return
        if shutil.disk_usage(self.work).free < self.pin["ram"]*2**20 + 512*2**20:
            raise TelosError("insufficient space for another machine checkpoint")
        self.serial += 1
        entry = dict(frame=self.n,prefix=self.prefix_before(self.n),branch=self.head,
                     evidence=self.sample,tag=self.serial)
        entry["receipt"] = self.monitor.snapshot("savevm",self.serial)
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

    def restore(self,target):
        entry = max((s for s in self.available().values() if s["frame"] <= target),
                    key=lambda s:s["frame"])
        self.log("restoring",target=target,tag=entry["tag"])
        self.monitor.snapshot("loadvm",entry["tag"])
        self.n = entry["frame"]
        self.checked = 0
        nonce = secrets.token_hex(8)
        self.monitor.resume()
        self.uart.sendall(f"?{nonce}\n".encode())
        observed = self.observe(nonce)
        self.monitor.pause()
        self.compare(entry["evidence"],observed)
        self.sample = observed
        self.log("restored",tag=entry["tag"])
        self.result = "restored"

    def milestones(self):
        if not self.pin["guest"]["events"]:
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
        status = dict(rules=self.pin["guest"]["events"],waiting=self.waiting,
                      markers=self.milestones() if self.held else [],screen=self.screen,boot=0,frame=self.n,count=self.count,branch=self.head,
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
        if op in ("hold","lift"):
            take = self.take or Take(self)
            take.set_key(req["key"],op=="hold")
            self.take = take
            self.held,self.target = False,None
            return False
        if self.take:
            raise ValueError("finish recording first")
        if op == "stop":
            self.checkpoint()
            return True
        if op == "pause":
            self.held,self.target = True,None
        elif op == "play":
            self.held,self.target = False,None
        elif op == "record" and not self.held:
            self.edit(req)
        elif not self.held:
            raise ValueError("pause before editing or seeking")
        elif op == "until":
            label,limit = req["event"],int(req["limit"])
            if label not in self.pin["guest"]["events"] or not 1 <= limit < self.count-self.n:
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
        elif op in ("press","release","wheel","pointer","move","undo","redo"):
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
        visit = self.db.execute("""INSERT INTO visits(frame,branch,prefix,evidence,input)
            VALUES(?,?,?,?,?)""",(self.n,branch,prefix,json.dumps(self.sample),row)).lastrowid
        self.db.commit()
        record = f"{self.n} {branch} {row}"
        self.monitor.resume()
        self.uart.sendall(f"I {record}\n".encode())
        if packet(self.reader) != "A "+record:
            raise TelosError(f"missing frontend acknowledgement at {self.n}")
        self.db.execute("UPDATE visits SET acknowledged=1 WHERE id=?",(visit,))
        self.db.commit()
        if self.take:
            self.take.acknowledge(encoded,end)
        self.n += 1
        return True

    def run_machine(self):
        while self.n < self.count:
            if self.result == "reopened":
                self.result = "restored"
            else:
                self.sample = self.observe()
                self.monitor.pause()
            old = self.db.execute("""SELECT evidence FROM visits WHERE frame=? AND prefix=?
                AND acknowledged=1 ORDER BY id LIMIT 1""",(self.n,self.prefix_before(self.n))).fetchone()
            if old:
                self.compare(json.loads(old[0]),self.sample)
                self.checked += 1
            self.observe_events()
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
        if final != "EXIT 0":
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
        recover_branch(args.source,"head")
        image = args.source/"machine.qcow2"
    elif args.image:
        image = args.image.expanduser().resolve(strict=True)
    else:
        raise TelosError("supply --image for a new machine")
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
        count = admit(work/"movie.ltm")
    except ValueError as exc:
        raise TelosError(f"unsupported machine input: {exc}") from exc
    if not 1 <= args.target < count:
        raise TelosError("initial target outside the movie")
    info = dict(format=FORMAT,status="booting",mode="machine",live=True,replay=args.replay,tier="unverified",
                frames=count,origin_movie_sha256=digest(work/"movie.ltm"))
    save_manifest(work,info)
    editor = None
    try:
        with machine(work,image,args.ram,args.headless,parent) as link:
            _,_,reader,identity = link
            if parent:
                hello = parent["pin"]["guest"]
                info["parent"] = digest(args.source/"run.json")
            else:
                line = packet(reader)
                if not line.startswith("KPTAS1 "):
                    raise TelosError("expected dedicated guest UART without a login console")
                hello = json.loads(line[7:])
            profile = hello["pin"].get("observer") or {}
            required = args.profile_sha256 or (parent and parent["pin"]["guest"]["pin"]["signals"])
            if (hello["movie"] != info["origin_movie_sha256"] or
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
                        editor.finish_take()
                finally:
                    db.close()
        shutil.copyfile(editor.current,work/"selected.ltm")
        if digest(work/"selected.ltm") != editor.history[editor.head]["sha256"]:
            raise TelosError("selected branch changed while exporting")
        info.update(disk_sha256=digest(work/"machine.qcow2"),slots=editor.slots,serial=editor.serial,
                    movie_sha256=digest(work/"selected.ltm"))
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
