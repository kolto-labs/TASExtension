"""Accumulate an overdub between acknowledged machine input boundaries."""
import hashlib

from .libtas import BUTTONS,KEYS,MAX_BYTES,read_frame,write_movie
from .libtas_session import digest
from .supervisor import TelosError


def overlay(row,states,rate):
    fields = row[1:-1].split("|") if row != "|" else []
    for key,pressed in states.items():
        if key == "motion":
            mode,x,y = pressed
            idx = next((i for i,v in enumerate(fields) if v.startswith("M")),len(fields))
            if idx == len(fields):
                fields.append("M0:0:R:.....:0")
            parts = fields[idx].split(":")
            parts[:3] = [f"M{x}",str(y),mode]
            fields[idx] = ":".join(parts)
        elif key in BUTTONS:
            idx = next((i for i,x in enumerate(fields) if x.startswith("M")),len(fields))
            if idx == len(fields):
                if not pressed:
                    continue
                fields.append("M0:0:R:.....:0")
            parts = fields[idx].split(":")
            pos = BUTTONS.index(key)
            bits = list(parts[3])
            bits[pos] = str(pos+1) if pressed else "."
            parts[3] = "".join(bits)
            fields[idx] = ":".join(parts)
        else:
            idx = next((i for i,x in enumerate(fields) if x.startswith("K")),0)
            keys = fields.pop(idx)[1:].split(":") if fields and fields[idx].startswith("K") else []
            if not pressed:
                keys = [k for k in keys if int(k,16) != KEYS[key]]
            elif not any(int(k,16)==KEYS[key] for k in keys):
                keys.append(f"{KEYS[key]:x}")
            if keys:
                fields.insert(idx,"K"+":".join(keys))
    result = "|" + "".join(x+"|" for x in fields)
    read_frame(result,rate)
    return result


class Take:
    def __init__(self,editor):
        self.parent = editor.head
        self.child = len(editor.history)
        self.start = self.end = editor.n
        self.left = self.right = editor.position()
        self.prefix = hashlib.sha256(memoryview(editor.inputs["inputs"])[:self.left])
        self.buffer = bytearray()
        self.states = {}

    def set_motion(self,mode,x,y):
        if mode not in ("A","R") or not all(-2**31<=v<2**31 for v in (x,y)):
            raise ValueError("invalid pointer motion")
        self.states["motion"] = (mode,x,y)

    def set_key(self,key,pressed):
        if key not in KEYS and key not in BUTTONS:
            raise ValueError("unknown key or button")
        self.states[key] = pressed

    def prepare(self,editor,row):
        line = overlay(row,self.states,editor.rate)
        data = editor.inputs["inputs"]
        end = data.find(b"\n",self.right)
        end = len(data) if end == -1 else end+1
        record = (line+"\n").encode()
        if self.left+len(self.buffer)+len(record)+len(data)-end > MAX_BYTES:
            raise ValueError("take exceeds the movie size limit")
        return line,record,end

    def acknowledge(self,record,end):
        self.prefix.update(record)
        self.buffer.extend(record)
        self.right = end
        self.end += 1

    def finish(self,editor):
        if not self.buffer:
            return
        if editor.head != self.parent or len(editor.history) != self.child:
            raise TelosError("branch changed during recording")
        data = editor.inputs["inputs"]
        changed = data[:self.left]+self.buffer+data[self.right:]
        dest = editor.branches/f"{self.child}.ltm"
        write_movie(dest,dict(editor.inputs,inputs=changed))
        editor.history.append(dict(parent=self.parent,fork=self.start,length=self.end-self.start,
                                   provenance="machine recording",movie=dest.name,sha256=digest(dest)))
        editor.head = self.child
        editor.commit()
        editor.log("take",first=self.start,end=self.end,branch=self.child)


def recover(ctx,args):
    """Export only the consecutive acknowledged rows of the latest take."""
    import io
    import json
    import sqlite3
    from contextlib import closing
    from .libtas import movie_data
    from .libtas_live import recover_branch
    from .libtas_session import read_manifest

    root = args.source.resolve(strict=True)
    info = read_manifest(root)
    db = root/"machine.sqlite"
    if info.get("mode")!="machine" or db.is_symlink():
        raise TelosError("expected a local machine journal")
    if info.get("evidence_sha256") and digest(db)!=info["evidence_sha256"]:
        raise TelosError("machine journal changed")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT frame,details,id FROM events WHERE kind='take-begin' ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            raise TelosError("no recorded take in this journal")
        first,meta = row[0],json.loads(row[1])
        parent,pin = recover_branch(root,meta["parent"])
        if pin["movie_sha256"]!=meta["movie"]:
            raise TelosError("recording parent changed")
        files,rate,count = movie_data(parent)
        if not 1<=first<count:
            raise TelosError("invalid recording start")
        frames = io.BytesIO(files["inputs"])
        for _ in range(first):
            frames.readline()
        changed = bytearray(files["inputs"][:frames.tell()])
        checksum = hashlib.sha256(changed)
        history = json.loads((root/"branches/history.json").read_bytes())["history"]
        end = count
        if meta["branch"] < len(history):
            child = history[meta["branch"]]
            if child.get("parent")!=meta["parent"] or child.get("fork")!=first:
                raise TelosError("take history changed")
            end = first + child["length"]
        n = first
        receipts = conn.execute("SELECT frame,details FROM events WHERE id>? AND kind='take-ack' ORDER BY id",(row[2],))
        for i,branch,prefix,text,ok,visit in conn.execute(
                "SELECT frame,branch,prefix,input,acknowledged,id FROM visits WHERE id>? ORDER BY id",
                (meta["after"],)):
            if n>=end or not ok or branch!=meta["branch"] or i!=n:
                break
            if n>=count or checksum.hexdigest()!=prefix:
                raise TelosError(f"discontinuous take at frame {n}")
            read_frame(text,rate)
            encoded = (text+"\n").encode("ascii")
            frames.readline()
            checksum.update(encoded)
            ack = next(receipts,None)
            if not ack or ack[0]!=n or json.loads(ack[1])!=dict(visit=visit,prefix=checksum.hexdigest()):
                raise TelosError(f"missing or changed recording receipt at frame {n}")
            changed.extend(encoded)
            n+=1
            if len(changed)>MAX_BYTES:
                raise TelosError("oversized recovered take")
        if n==first:
            raise TelosError("no acknowledged frames in the latest take")
        changed.extend(frames.read())
        if len(changed)>MAX_BYTES:
            raise TelosError("oversized recovered movie")
        write_movie(args.out,dict(files,inputs=bytes(changed)))
        print(f"Recovered frames {first} through {n-1} on branch {meta['parent']}")
    return 0
