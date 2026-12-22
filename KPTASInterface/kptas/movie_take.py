"""Accumulate an overdub between acknowledged machine input boundaries."""
import hashlib

from .libtas import BUTTONS,KEYS,MAX_BYTES,read_frame,write_movie
from .libtas_session import digest
from .supervisor import TelosError


def overlay(row,states,rate):
    fields = row[1:-1].split("|") if row != "|" else []
    for key,pressed in states.items():
        if key in BUTTONS:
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
