"""Infer a review draft from visible NohBoard keys in a user-supplied video."""
import json
import subprocess
from decimal import Decimal, InvalidOperation

from .libtas import KEYS, MAX_FRAMES
from .libtas_session import digest, tool
from .supervisor import TelosError


def layout(path):
    try:
        raw = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(raw, dict) or not 1 <= len(raw) <= 64:
            raise ValueError("expected 1..64 keys")
        for name, spec in raw.items():
            if name not in KEYS and name not in ("lmb","mmb","rmb"):
                raise ValueError(f"unknown key {name}")
            x,y,w,h,off,on = spec
            if any(type(v) is not int for v in spec) or min(x,y)<0 or not 1<=min(w,h)<=max(w,h)<=64:
                raise ValueError("expected integer rectangles up to 64 pixels per side")
            if not 0<=off<=255 or not 0<=on<=255 or abs(on-off)<16:
                raise ValueError("use distinct released and pressed grayscale levels")
        return raw
    except (ValueError, TypeError) as exc:
        raise TelosError(f"invalid overlay layout: {exc}") from exc


def transcribe(ctx, args):
    keys = layout(args.layout)
    video = str(args.source.resolve(strict=True))
    probe = [tool("ffprobe"),"-v","error","-protocol_whitelist","file","-select_streams","v:0"]
    dims = subprocess.run([*probe,"-show_entries","stream=width,height","-of","csv=p=0",video],
                          stdout=subprocess.PIPE, text=True)
    if dims.returncode or dims.stdout.strip() != "1920,1080":
        raise TelosError("use an unrotated 1920x1080 source at 60 fps")
    left = min(r[0] for r in keys.values())
    top = min(r[1] for r in keys.values())
    width = max(r[0]+r[2] for r in keys.values())-left
    height = max(r[1]+r[3] for r in keys.values())-top
    if left+width>1920 or top+height>1080:
        raise TelosError("overlay is outside the video")
    timestamps = [*probe,"-show_entries","frame=best_effort_timestamp_time","-of","csv=p=0",video]
    decode = [tool("ffmpeg"),"-nostdin","-v","error","-protocol_whitelist","file","-noautorotate",
              "-i",video,"-map","0:v:0","-vf",f"format=gray,crop={width}:{height}:{left}:{top}",
              "-fps_mode","passthrough","-f","rawvideo","-pix_fmt","gray","-"]
    target = args.out
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    provenance = {"video_sha256":digest(args.source),"layout":keys,"manual_review_required":True,
                  "mouse_motion":"unknown","timebase":"60 Hz","startup_frames":1}
    (target/"source.json").write_text(json.dumps(provenance,indent=2))
    previous, run, origin, frames = None, 0, None, 0
    with (target/"partial.score").open("x") as score, (target/"edges.jsonl").open("x") as edges, \
         subprocess.Popen(timestamps,stdout=subprocess.PIPE,text=True) as pts, \
         subprocess.Popen(decode,stdout=subprocess.PIPE) as pixels:
        score.write(f"#!score v1 game={args.game} hz=60 start=boot\n# Inferred overlay. Review before use.\n1 .\n")
        try:
            for line in pts.stdout:
                raw = line.partition(",")[0].strip()
                if not raw:
                    continue
                time = Decimal(raw)
                if origin is None:
                    origin = time
                if abs((time-origin)*60-frames)>Decimal("0.49") or frames>=MAX_FRAMES-1:
                    raise TelosError("time gap, unsupported rate or movie too long")
                buf = pixels.stdout.read(width*height)
                if len(buf)!=width*height:
                    raise TelosError("video ended before its timestamps")
                frames += 1
                held, uncertain, confidence = [], [], {}
                for name,(x,y,w,h,off,on) in keys.items():
                    start = (y-top)*width+x-left
                    mean = sum(sum(buf[i:i+w]) for i in range(start,start+h*width,width))/(w*h)
                    ratio = (mean-off)/(on-off)
                    confidence[name] = round(max(0,1-2*min(abs(ratio),abs(1-ratio))),3)
                    if confidence[name]<0.4:
                        uncertain.append(name)
                    if ratio>=0.5:
                        held.append(name)
                note = " ".join(held) or "."
                if previous!=note or uncertain:
                    edges.write(json.dumps(dict(frame=frames, pts=raw, note=note,
                        candidate_frames=[max(1,frames-1),frames+1], uncertain=uncertain,
                        contrast_confidence=confidence))+"\n")
                if note!=previous:
                    if run:
                        score.write(f"{run} {previous}\n")
                    run, previous = 0, note
                run += 1
            if not run or pixels.stdout.read(1) or pixels.wait() or pts.wait():
                raise TelosError("video decoding and presentation timestamps disagree")
            score.write(f"{run} {previous}\n")
        except InvalidOperation as exc:
            raise TelosError("missing presentation timestamp") from exc
        finally:
            for proc in (pixels,pts):
                if proc.poll() is None:
                    proc.terminate()
    provenance.update(game=args.game,frames=frames,edges_sha256=digest(target/"edges.jsonl"))
    (target/"source.json").write_text(json.dumps(provenance,indent=2))
    (target/"partial.score").rename(target/"draft.score")
    print(f"{frames} video frames. Review draft.score and edges.jsonl before editing the movie.")
    return 0


def approve_draft(ctx,args):
    """Rebuild the edited candidate stream only after explicit review of every row."""
    root=args.source
    source=json.loads((root/"source.json").read_text())
    if digest(root/"edges.jsonl")!=source.get("edges_sha256"):
        raise TelosError("inferred edges changed, edit decisions separately")
    if not args.reviewer.strip():
        raise TelosError("provide the human reviewer")
    output=args.out
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    from itertools import zip_longest
    with (root/"edges.jsonl").open() as original,args.decisions.open() as decisions, \
            (output/"partial.score").open("x") as f:
        f.write(f"#!score v1 game={source['game']} hz=60 start=boot\n# Human-reviewed overlay reconstruction\n1 .\n")
        previous,cursor=None,1
        for i,(a,b) in enumerate(zip_longest(original,decisions),1):
            if not a or not b:
                raise TelosError("one decision per inferred row is required")
            edge,decision=json.loads(a),json.loads(b)
            lo,hi=edge["candidate_frames"]
            at,note=decision.get("frame"),decision.get("note")
            if (decision.get("original")!=edge["frame"] or type(at)!=int
                    or not max(cursor+int(i>1),lo)<=at<=min(hi,source["frames"])
                    or (i==1 and at!=1) or not isinstance(note,str) or not note.strip()
                    or (note!="." and not set(note.split())<=source["layout"].keys())):
                raise TelosError(f"invalid overlay review decision {i}")
            if previous is not None:
                f.write(f"{at-cursor} {previous}\n")
            previous,cursor=" ".join(note.split()),at
        if previous is None:
            raise TelosError("no reviewed controls")
        f.write(f"{source['frames']+1-cursor} {previous}\n")
    compiled=ctx.compile(str(output/"partial.score"))
    (output/"partial.score").rename(output/"reviewed.score")
    record=dict(reviewer=args.reviewer,score=compiled.sha256,decisions=digest(args.decisions),
                source=source,provenance="human-reviewed video inference",original_movie=False)
    (output/"review.json").write_text(json.dumps(record,indent=2))
    return 0
