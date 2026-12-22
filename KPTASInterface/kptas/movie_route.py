"""Freeze reviewed event timings into one movie with a source-to-frame map."""
import json
from dataclasses import replace

from .libtas import export_movie
from .libtas_session import digest, read_manifest
from .score.ast import Note, Mark, Segment, Sync, Expect, Relaunch
from .score.compile import CompiledScore
from .supervisor import TelosError


def freeze(ctx, args):
    score = ctx.compile(str(args.source))
    cfg = ctx.cfg(score.header, run__backend="libtas")
    automatic=args.events.is_dir()
    trace=args.events
    if automatic:
        previous=read_manifest(trace)
        if not previous.get("complete_linear_playback") or previous.get("status")!="finished":
            raise TelosError("event resolution needs a complete linear source")
        if previous.get("process_problems") or previous.get("unobserved_processes"):
            raise TelosError("process evidence is incomplete or abnormal")
        trace=trace/"events.json"
        if digest(trace)!=previous.get("events_sha256"):
            raise TelosError("event history changed")
    try:
        evidence = json.loads(trace.read_text(encoding="utf8"))
    except ValueError as exc:
        raise TelosError("invalid event trace") from exc
    if not isinstance(evidence,list) or not all(isinstance(e,dict) for e in evidence):
        raise TelosError("expected ordered event objects")
    cursor = epoch = index = 0
    items, spans = [], []
    base = score.header["hz"] or cfg["clock"]["hz"]
    hz = base
    for ordinal,item in enumerate(score.items):
        begin = cursor
        kind = type(item).__name__
        event = None
        if isinstance(item, (Sync,Expect)):
            if automatic:
                while index<len(evidence):
                    candidate=evidence[index]
                    if candidate["epoch"]==epoch and candidate["frame"]>=cursor:
                        if isinstance(item,Sync):
                            if candidate["name"]==item.event and candidate.get("arg")==item.arg:
                                break
                        elif candidate["name"]=="proc.down" and candidate.get("exit")==0:
                            if "exit" not in item.outcome.split("|"):
                                raise TelosError(f"process exited at line {item.line}")
                            evidence[index]=dict(candidate,name="exit")
                            break
                        elif candidate["name"]=="exit.cancelled" and candidate.get("after_altf4_visit"):
                            if "alive" not in item.outcome.split("|"):
                                raise TelosError(f"exit was cancelled at line {item.line}")
                            evidence[index]=dict(candidate,name="alive")
                            break
                    index+=1
            if index >= len(evidence):
                raise TelosError(f"missing resolution at line {item.line}")
            event = evidence[index]
            index += 1
            target = event.get("frame")
            if type(target) is not int or event.get("epoch") != epoch or not event.get("source"):
                raise TelosError(f"missing frame, epoch or provenance for event {index}")
            if isinstance(item, Sync):
                if event.get("name") != item.event or (item.arg and event.get("arg") != item.arg):
                    raise TelosError(f"wrong event for line {item.line}")
            elif event.get("name") not in item.outcome.split("|"):
                raise TelosError(f"wrong process outcome for line {item.line}")
            if not cursor <= target <= cursor+(item.timeout or cfg["score"]["default_timeout_ticks"]):
                raise TelosError(f"resolution outside wait at line {item.line}")
            if target > cursor:
                items.append(Note(target-cursor))
            cursor = target
            items.append(Mark(f"resolved_{index}"))
        elif isinstance(item,Relaunch):
            if item.cond == "exit":
                if not spans or spans[-1]["kind"] != "Expect":
                    raise TelosError("conditional restart requires a preceding resolved expectation")
                launch = spans[-1]["event"]["name"] == "exit"
            else:
                launch = True
            if launch:
                if not cfg["game"]["relaunch"]:
                    raise TelosError("relaunch is disabled")
                items.append(replace(item,cond="always"))
                cursor += 1
                epoch += 1
        else:
            if isinstance(item,Note):
                cursor += item.count
            if isinstance(item,Segment):
                hz = item.hz or base
            items.append(item)
        spans.append(dict(item=ordinal,line=item.line,kind=kind,source=item.source,name=getattr(item,'name',None),start=begin,end=cursor,
                          next_epoch=epoch,hz=hz,event=event))
    if not automatic and index != len(evidence):
        raise TelosError("unused events in trace")
    out = args.out
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    resolved = CompiledScore(score.header,items,score.aliases,score.files)
    movie = out/"movie.ltm"
    frames = export_movie(resolved,movie,base,clock=cfg["clock"])
    (out/"input.score").write_text(score.text(),encoding="utf8")
    (out/"resolved.score").write_text(resolved.text(),encoding="utf8")
    from .movie_trace import write_map
    write_map(out,score,spans,"session:"+digest(trace) if automatic else "user-supplied timings")
    print(f"Frozen {index} reviewed events into {frames} movie frames")
    return 0
