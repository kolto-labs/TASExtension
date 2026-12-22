"""Two clean libTAS launches. A comparison never grants a game tier."""
import io
import json
import subprocess
from argparse import Namespace
from itertools import zip_longest

from .libtas import movie_data,read_frame
from .libtas_evidence import FIELDS
from .libtas_live import recover_branch
from .libtas_session import checked_capture, digest, read_manifest, selected_session, session_command, source_movie
from .supervisor import TelosError


def rows(path,stream=None):
    with path.open() as f:
        for line in f:
            if stream is None:
                yield line.split()
            elif line.lstrip().startswith(str(stream)+","):
                yield [x.strip() for x in line.split(",")]


def first_difference(left,right,columns=()):
    for row,(a,b) in enumerate(zip_longest(left,right),1):
        if a!=b:
            if a is None or b is None:
                return dict(row=row,reason="length")
            for i,(v,w) in enumerate(zip_longest(a,b)):
                if v!=w:
                    return dict(row=row,field=columns[i] if i<len(columns) else i,
                                left=v,right=w,coordinate=a[0] if a else None)
    return None


def emitted(root):
    """Compare semantically equivalent key sets, excluding process-local pid."""
    with (root/"frontend.tsv").open() as f:
        for line in f:
            visit,n,_,pid,focus,restart,wheel,note = line.rstrip("\n").split("\t")
            yield (int(n),int(focus),int(restart),wheel,sorted(note.split()))


def requested(root):
    files,base,count=movie_data(root/"movie.ltm")
    for n,raw in enumerate(io.BytesIO(files["inputs"])):
        if not n:
            continue
        text=raw.decode("ascii").strip()
        restart=text.startswith("|FR|")
        _,note=read_frame(text[3:] if restart else text,base)
        wheel=next((str(int(k[2:])) for k in note.split() if k.startswith("wh")), "0")
        keys = [s for s in note.split() if s!="!toggle"]
        yield (n,int("!toggle" in note),int(restart),wheel,sorted(keys or ["."]))


def check_input(root):
    actual=(row for row in emitted(root) if row[0])
    for expected,seen in zip_longest(requested(root),actual):
        if seen and seen[3]=="?":
            return dict(available=False,reason="stock libTAS has no wheel readback")
        if expected!=seen:
            return dict(available=True,equal=False,expected=expected,observed=seen)
    return dict(available=True,equal=True)


def lineage(root,source):
    if source.get("live"):
        path,head=recover_branch(root,"head")
        if digest(path)!=source["movie_sha256"] or source.get("selected_branch")!=head["branch"]:
            raise TelosError("selected branch differs from exported movie")
        history=json.loads((root/"branches/history.json").read_text())["history"]
        index=head["branch"]
        while index:
            entry=history[index]
            parent=entry["parent"]
            if type(parent)!=int or not 0<=parent<index:
                raise TelosError("invalid branch ancestry")
            child_path,_=recover_branch(root,index)
            parent_path,_=recover_branch(root,parent)
            child,rate,n=movie_data(child_path)
            original,hz,m=movie_data(parent_path)
            if rate!=hz or n!=m or not 1<=entry["fork"]<n:
                raise TelosError("branch length or rate changed")
            a,b=io.BytesIO(original["inputs"]),io.BytesIO(child["inputs"])
            for _ in range(entry["fork"]):
                if a.readline()!=b.readline():
                    raise TelosError("changed branch prefix")
            index=parent
        if digest(root/"branches/0.ltm")!=source.get("origin_movie_sha256",source["source_sha256"]):
            raise TelosError("branch origin changed")
        return head["history_sha256"]
    return None


def judge(ctx,args):
    root=selected_session(args.source.resolve(strict=True))
    out=args.out.resolve()
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    report=dict(format="stasis-comparison/1",tier="unverified",status="incomplete",
                full_root=None,masked_root=None,game_input_polls=None,independent_review=None)
    try:
        parent=read_manifest(root)
        movie=source_movie(root)
        report.update(origin=digest(root/"run.json"),movie=digest(movie),
                      history=lineage(root,parent))
        for key,name in (("host_sha256","host.json"),("initial_files_sha256","initial-files.json")):
            if parent.get(key)!=digest(root/name):
                raise TelosError(f"missing or changed source evidence {name}")
        if (parent["pin"].get("workers")=="join") != args.join_workers:
            raise TelosError("match the source worker mode with --join-workers for joined sessions")
        if bool(parent["pin"].get("media_trace")) != args.media_trace:
            raise TelosError("match the source media mode with --media-trace for traced sessions")
        if parent["pin"].get("game_trace") and not args.game_trace:
            raise TelosError("supply the same trusted --game-trace DLL used in this session")
        if parent["pin"].get("signals") and not args.signals:
            raise TelosError("supply the trusted --signals file used for this movie")
        left,right=out/"first.tas",out/"second.tas"
        runs=[]
        for path in (left,right):
            launch=Namespace(action="run",source=root,out=path,exe=args.exe,libtas=args.libtas,
                signals=args.signals,join_workers=args.join_workers,media_trace=args.media_trace,game_trace=args.game_trace,non_interactive=True,capture=True,live=False,start=None,
                pause_at=None,checkpoint_every=None,rewind=None,retime=None,recover=None)
            session_command(ctx,launch)
            run=checked_capture(path)
            for key in ("pin","host_sha256","initial_files_sha256","movie_sha256","initialized_prefix_sha256"):
                if run.get(key)!=parent.get(key):
                    raise TelosError(f"{path.name}: origin differs at {key}")
            runs.append(run)
            report[path.name]=digest(path/"run.json")
        a,b=runs
        report["inputs"]=[check_input(p) for p in (left,right)]
        report["differences"]=diff={}
        for key,name,columns in (
                ("timing","frames.tsv",("frame","seconds","nanoseconds","draw","status")),
                ("samples","observations.tsv",FIELDS),
                ("signals","signals.tsv",("visit","frame",*a.get("signal_columns",[])))):
            if key=="samples" and not a["pin"]["observer"]:
                continue
            if key=="signals" and not a["pin"].get("signals"):
                continue
            diff[key]=first_difference(rows(left/name),rows(right/name),columns)
        if parent["pin"].get("media_trace"):
            from . import movie_media
            diff["mixed"]=first_difference(movie_media.rows(left),movie_media.rows(right),
                                            ("frame",*movie_media.FIELDS))
        if parent["pin"].get("game_trace"):
            from .movie_engine import COLUMNS,POLL
            report["game_input_polls"]=[run["engine"] for run in runs]
            for key,columns in (("engine",COLUMNS),("polls",POLL)):
                diff[key]=first_difference(rows(left/(key+".tsv")),rows(right/(key+".tsv")),columns)
        diff["frontend"]=first_difference(emitted(left),emitted(right),
                                            ("frame","focus","restart","wheel","controls"))
        for stream,key in enumerate(("pixels","audio")):
            diff[key]=first_difference(rows(left/"media.framehash",stream),
                                       rows(right/"media.framehash",stream),
                                       ("stream","dts","pts","duration","size","sha256"))
        for key in ("events_sha256","modules_sha256","saves_sha256"):
            diff[key]=None if a[key]==b[key] else [a[key],b[key]]
        report["missing"]=missing=[]
        for path,run in zip((left,right),runs):
            if run.get("engine"):
                trace = run["engine"]
                if trace["devices"] != 3 or not trace["polls"] or not trace["gates"]:
                    missing.append(f"{path.name}: game loops or DirectInput")
            if run.get("observed_frames",0)!=run["observations"]["rows"]:
                missing.append(f"{path.name}: K1 coverage")
            if not run["observed_modules"] or run["module_gaps"]:
                missing.append(f"{path.name}: module samples")
            if (run.get("unconfirmed_children")!=0 or not run.get("epochs_sha256")
                    or not run.get("process_starts")):
                missing.append(f"{path.name}: process receipts")
            if run.get("process_problems") or run.get("unobserved_processes"):
                missing.append(f"{path.name}: incomplete process boundaries or abnormal exit")
            if not run["presentation"]["audio"]:
                missing.append(f"{path.name}: audio")
            if run.get("signals_sha256"):
                with (path/"signals.tsv").open() as f:
                    if any("?" in line for line in f):
                        missing.append(f"{path.name}: signal gaps")
        if parent.get("timeline_sha256"):
            if digest(root/"timeline.json")!=parent["timeline_sha256"]:
                raise TelosError("source timeline changed")
            expected=json.loads((root/"timeline.json").read_text())["spans"]
            for path in (left,right):
                observed=json.loads((path/"events.json").read_text())
                cursor=0
                for span in expected:
                    event=span.get("event")
                    if not event:
                        continue
                    name={"exit":"proc.down","alive":"exit.cancelled"}.get(event["name"],event["name"])
                    if name not in ("proc.up","proc.down") and not a["pin"].get("signals"):
                        missing.append(f"{path.name}: no predicate for {name}")
                        continue
                    while cursor<len(observed):
                        value=observed[cursor]
                        cursor+=1
                        if (value["name"]==name and value["epoch"]==event["epoch"]
                                and (name!="exit.cancelled" or value.get("after_altf4_visit"))
                                and (name!="proc.down" or value.get("exit")==0)
                                and value.get("arg")==event.get("arg")
                                and value["frame"]>=span["start"]):
                            break
                    else:
                        value=None
                    if not value or value["frame"]!=event["frame"]:
                        diff["milestone_"+path.name]=dict(item=span["item"],line=span["line"],
                            expected=event,observed=value)
                        break
        if any(not i["available"] for i in report["inputs"]):
            missing.append("wheel readback")
        mismatch=any(diff.values()) or any(i.get("equal") is False for i in report["inputs"])
        failure=diff.get("samples") or diff.get("timing")
        if failure and failure.get("coordinate") is not None:
            frame=int(failure["coordinate"])
            events=json.loads((left/"events.json").read_text())
            failure["nearby"]=[e for e in events if abs(e["frame"]-frame)<=30][:12]
            if parent.get("timeline_sha256") and digest(root/"timeline.json")==parent["timeline_sha256"]:
                for span in json.loads((root/"timeline.json").read_text())["spans"]:
                    if span["start"]<=frame<span["end"]:
                        failure.update(line=span["line"],item=span["item"],offset=frame-span["start"])
                        break
        report["status"]="different" if mismatch else "partial" if missing else "observations_match"
        print(f"{report['status']} · {out/'comparison.json'}")
        return int(mismatch or bool(missing))
    except Exception as exc:
        report["failure"]=str(exc)
        raise
    finally:
        (out/"comparison.json").write_text(json.dumps(report,indent=2))


def clip(ctx,args):
    checked_capture(args.source)
    if not 0<=args.begin<args.end or args.end-args.begin>3600:
        raise TelosError("choose a positive clip length up to one hour in seconds")
    if args.out.suffix.lower()!=".mp4" or args.out.exists():
        raise TelosError("choose a new MP4 file")
    argv=["ffmpeg","-nostdin","-n","-v","error","-xerror","-ss",str(args.begin),
          "-i",str(args.source/"capture.mkv"),"-t",str(args.end-args.begin),
          "-map","0:v:0","-map","0:a:0?","-map_metadata","-1","-map_chapters","-1",
          "-vf","pad=ceil(iw/2)*2:ceil(ih/2)*2","-c:v","libx264","-pix_fmt","yuv420p",
          "-c:a","aac","-movflags","+faststart",str(args.out)]
    if subprocess.run(argv).returncode:
        raise TelosError("clip encoding failed")
    return 0


FIXTURES = {
    "menu": "Identify the first accepted menu input and resulting selection.",
    "missed-enter": "Document both Enter frames and the corrected result.",
    "swoop": "Confirm start, steering, acceleration and finish state.",
    "fighter": "Confirm target selection, shots and end state.",
    "save-load": "Name the save, load boundary and expected trick outcome.",
    "transition": "Identify source and destination modules and first controllable frame.",
    "dlz": "Confirm position and facing at setup separately from the roll outcome.",
    "any-percent": "Confirm category, start, end and route deviations.",
}


def runner_review(ctx,args):
    """Bind a human's observations to an unchanged comparison and both captures."""
    folder=args.source
    comparison=folder/"comparison.json"
    report=json.loads(comparison.read_text())
    if report.get("format")!="stasis-comparison/1" or report.get("status") not in (
            "partial","different","observations_match"):
        raise TelosError("expected a completed observation comparison")
    for name in ("first.tas","second.tas"):
        if digest(folder/name/"run.json")!=report.get(name):
            raise TelosError("comparison run changed")
        session=checked_capture(folder/name)
        if session["movie_sha256"]!=report["movie"]:
            raise TelosError("comparison movie changed")
    if not args.observations:
        data=dict(comparison=digest(comparison),reviewer="",movie=report["movie"],
                  observations=[dict(route=k,prompt=v,begin=None,end=None,expected="",actual="",
                                     verdict="pending") for k,v in FIXTURES.items()])
    else:
        data=json.loads(args.observations.read_text())
        if (data.get("comparison")!=digest(comparison) or data.get("movie")!=report["movie"]
                or not isinstance(data.get("reviewer"),str) or not data["reviewer"].strip()
                or not data.get("observations")):
            raise TelosError("mismatched recording or missing reviewer")
        for item in data["observations"]:
            if (item.get("route") not in FIXTURES or type(item.get("begin"))!=int
                    or type(item.get("end"))!=int or not 0<=item["begin"]<=item["end"]<session["frames"]
                    or item.get("verdict") not in ("pass","fail","inconclusive")
                    or not all(isinstance(item.get(k),str) and item[k].strip() for k in ("expected","actual"))):
                raise TelosError("supply observed frame ranges, outcomes and verdicts for reviewed routes only")
        data={k:data[k] for k in ("comparison","movie","reviewer","observations")}
        data.update(format="stasis-runner-review/1",scope="human observation",comparison_status=report["status"],
                    verified_tier=False)
    with args.out.open("x") as out:
        json.dump(data,out,indent=2)
    return 0
