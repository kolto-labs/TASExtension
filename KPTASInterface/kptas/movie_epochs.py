"""Join libTAS launcher receipts to movie inputs without treating keys as exits."""
import json
import os

from .libtas_session import digest
from .supervisor import TelosError


def receipts(path):
    records = []
    stamp = -1
    with path.open() as stream:
        for line in stream:
            try:
                op, *values = line.split()
                pid, frame, value, now = map(int, values)
                if now < stamp or frame < 0 or pid <= 0:
                    raise ValueError
                stamp = now
                if op == "start":
                    if value <= 0 or (records and (records[-1]["exit"] is None or
                                                  records[-1]["reason"] is None)):
                        raise ValueError
                    records.append(dict(game=pid,child=value,start=frame,end=None,reason=None,
                                        exit=None,started_ns=now,exited_ns=None))
                    continue
                r = records[-1]
                if op in ("closing","restart"):
                    if (pid,value)!=(r["game"],r["child"]) or r["reason"] is not None:
                        raise ValueError
                    r["reason"] = op
                    r["end"] = frame
                elif op=="exit":
                    if pid!=r["child"] or r["exit"] is not None:
                        raise ValueError
                    r["exit"] = os.waitstatus_to_exitcode(value)
                    r["exited_ns"] = now
                    r["exit_frame"] = frame
                else:
                    raise ValueError
            except (ValueError,IndexError,OverflowError) as exc:
                raise TelosError(f"invalid launcher receipt at process {len(records)}") from exc
    return records


def seal(work, info, events):
    path = work/"epochs.tsv"
    if not path.exists():
        return
    records = receipts(path)
    for i,r in enumerate(records):
        events.append(dict(epoch=i,name="proc.up",frame=r["start"],source="libTAS PID"))
        if r["exit"] is not None:
            events.append(dict(epoch=i,name="proc.down",frame=r["exit_frame"],
                               exit=r["exit"],source="waitpid"))
        r["inputs"] = []
    # Frame numbers can repeat on rewind. Attribute each input by observed
    # process and visit order, and keep focus edges independent of Alt+F4.
    epoch = None
    pending = {}
    for event in events:
        if "visit" in event:
            pending.setdefault(event["visit"],[]).append(event)
    observations = work/"process-visits.tsv"
    info["process_visits_sha256"] = digest(observations)
    with observations.open() as visits, (work/"frontend.tsv").open() as stream:
        inputs = iter(stream)
        line = next(inputs,None)
        for index,record in enumerate(visits,1):
            number,n,current,pid = record.split()
            current = int(current)
            if (int(number)!=index or not 0<=current<len(records)
                    or int(pid)!=records[current]["game"]):
                raise TelosError(f"unmatched game process at visit {index}")
            if current!=epoch:
                if current!=(0 if epoch is None else epoch+1):
                    raise TelosError("nonconsecutive game processes")
                epoch = current
                held,focus = False,True
                records[epoch]["first_visit"] = index
            r = records[epoch]
            r["last_visit"] = index
            for e in pending.pop(index,[]):
                if e["frame"]!=int(n):
                    raise TelosError("event and process frame differ")
                e["epoch"] = epoch
            while line and int(line.partition("\t")[0])==index:
                visit,frame,branch,game,toggle,restart,wheel,note = line.rstrip("\n").split("\t")
                line = next(inputs,None)
                if game!=pid or frame!=n:
                    raise TelosError("input PID or frame differs from process observation")
                point = dict(frame=int(n),visit=int(visit),epoch=epoch,source="frontend")
                if int(toggle):
                    focus = not focus
                    r["inputs"].append(dict(point,name="focus" if focus else "blur"))
                buttons = set(note.split())
                chord = "f4" in buttons and bool({"lalt","ralt"} & buttons)
                if chord and not held:
                    r["inputs"].append(dict(point,name="altf4",focused=focus))
                held = chord
                if int(restart):
                    r["inputs"].append(dict(point,name="restart"))
        if pending or line:
            raise TelosError("unmatched event or frontend input")
    gaps = sum("first_visit" not in r for r in records)
    problems = []
    for i,r in enumerate(records):
        restart = [e["frame"] for e in r["inputs"] if e["name"]=="restart"]
        if r["exit"] is None or r["reason"] is None:
            problems.append([i,"unconfirmed exit"])
        elif r["exit"]!=0:
            problems.append([i,"abnormal exit"])
        if r["reason"]=="restart" or restart:
            if (restart!=[r["end"]] or i+1==len(records) or
                    records[i+1]["start"]!=r["end"]):
                problems.append([i,"restart cursor mismatch"])
        elif i+1<len(records):
            problems.append([i,"unscripted relaunch"])
        for e in r["inputs"]:
            if e["name"]=="altf4":
                # Subsequent input is evidence of continued callbacks only.
                e["continued"] = r["last_visit"]>e["visit"]
            events.append(e)
    report = work/"processes.json"
    report.write_text(json.dumps(dict(processes=records,problems=problems,unobserved_processes=gaps),indent=2))
    info.update(process_starts=len(records),unconfirmed_children=sum(r["exit"] is None for r in records),
                process_problems=problems,unobserved_processes=gaps,processes_sha256=digest(report))
