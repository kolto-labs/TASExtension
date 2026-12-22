"""Join immutable movie coordinates to visits without inventing game ticks."""
import json
from bisect import bisect_right
from fractions import Fraction

from .libtas_session import digest
from .score.ast import Note, Relaunch, Segment
from .supervisor import TelosError

SCHEMA = "stasis-timeline/2"


def write_map(out, score, spans, authority):
    movie = out/"movie.ltm"
    record = dict(format=SCHEMA,source=score.sha256,movie=digest(movie),
                  frames=spans[-1]["end"],spans=spans,authority=authority,verified=False)
    (out/"timeline.json").write_text(json.dumps(record, separators=(",",":")))


def score_map(out, score, base):
    spans = []
    hz, epoch, frame = base, 0, 0
    for i,item in enumerate(score.items):
        begin = frame
        if isinstance(item,Note):
            frame += item.count
        elif isinstance(item,Segment):
            hz = item.hz or base
        elif isinstance(item,Relaunch):
            frame += 1
            epoch += 1
        spans.append(dict(item=i,kind=type(item).__name__,source=item.source,line=item.line,
                          name=getattr(item,"name",None),start=begin,end=frame,hz=hz,next_epoch=epoch))
    write_map(out,score,spans,"score")


def load_map(folder, movie_hash):
    path = folder/"timeline.json"
    record = json.loads(path.read_text())
    if record.get("format")!=SCHEMA or record.get("movie")!=movie_hash:
        raise TelosError("timeline and movie do not match")
    cursor = 0
    for row in record["spans"]:
        if row["start"]!=cursor or row["end"]<cursor:
            raise TelosError("non-contiguous source map")
        cursor = row["end"]
    if cursor != record["frames"] or digest(folder/"input.score") != record["source"]:
        raise TelosError("score provenance changed")
    return record


def seal_trace(work, info):
    timeline = work/"timeline.json"
    spans = []
    if timeline.exists():
        record = load_map(work,info["source_sha256"])
        if record["frames"] != info["frames"]:
            raise TelosError("edited movie length no longer matches source")
        spans = [s for s in record["spans"] if s["end"]>s["start"]]
        info["timeline_sha256"] = digest(timeline)
    starts = [s["start"] for s in spans]
    inputs = work/"frontend.tsv"
    info["frontend_sha256"] = digest(inputs)
    # Preserve multiple input callbacks per visit and allow missing ones.
    visits = work/"visits.tsv"
    with (work/"frames.tsv").open() as frames, visits.open("x") as out, (work/"process-visits.tsv").open() as processes:
        out.write("visit\tframe\titem\toffset\tprojected_epoch\treturn_count\tdraw\tsec\tnsec\tobserved_epoch\n")
        last, returns = -1, 0
        for i,line in enumerate(frames,1):
            frame,sec,ns,draw,status = map(int,line.split())
            returns += frame < last
            last = frame
            j = bisect_right(starts,frame)-1
            span = spans[j] if j>=0 and frame<spans[j]["end"] else None
            slot = (span["item"],frame-span["start"],span["next_epoch"]-int(span["kind"]=="Relaunch")) if span else ("-","-","-")
            process = next(processes,"").split()
            if len(process)!=4 or process[:2]!=[str(i),str(frame)]:
                raise TelosError("process and frame visit journals differ")
            observed = process[2] if info.get("processes_sha256") else "-"
            if observed!="-" and span and int(observed)!=slot[2]:
                raise TelosError(f"unexpected process for score item {slot[0]} at visit {i}")
            print(i,frame,*slot,returns,draw,sec,ns,observed,sep="\t",file=out)
        if next(processes,None):
            raise TelosError("extra process visit")
    info.update(visits_sha256=digest(visits),trace_schema=SCHEMA,
                unavailable=["engine_gate","subtick","game_input_poll","exact_video_join"])
    if info.get("engine"):
        from itertools import zip_longest
        joined = work/"engine-visits.tsv"
        with visits.open() as source, (work/"engine.tsv").open() as trace, joined.open("x") as out:
            from .movie_engine import COLUMNS
            out.write(source.readline().rstrip()+"\t"+"\t".join(COLUMNS[1:])+"\n")
            for visit,row in zip_longest(source,trace):
                if not visit or not row or visit.split()[1] != row.split()[0]:
                    raise TelosError("game and frontend boundaries differ")
                out.write(visit.rstrip()+"\t"+row.partition("\t")[2])
        info["engine_visits_sha256"] = digest(joined)
        info["unavailable"] = ["poll_to_specific_input","exact_video_join"]
    with inputs.open() as f:
        last = 0
        covered = 0
        for line in f:
            visit,frame,branch,pid,focus,restart,wheel,note = line.rstrip("\n").split("\t")
            if not last<=int(visit)<=info["observations"]["rows"] or int(frame)<0:
                raise TelosError("invalid input visit sequence")
            if int(visit)!=last:
                covered+=1
            last = int(visit)
    info["visits_with_input"]=covered


def media_index(work):
    """Use decoded presentation timestamps, retaining gaps and repeated images."""
    clocks,prev = {},{}
    counts = {"video":0,"audio":0,"equal_images":0,"pts_discontinuities":0}
    path = work/"presentation.tsv"
    with (work/"media.framehash").open() as src, path.open("x") as out:
        print("stream\tindex\tpts\tduration\ttime_base\tequal_previous\tdelta_from_expected",file=out)
        for line in src:
            if line.startswith("#tb "):
                key,base = line[4:].split(":",1)
                clocks[int(key)] = Fraction(base.strip())
            if line.startswith("#") or not line.strip():
                continue
            stream,_,pts,duration,_,stamp,*_ = [s.strip() for s in line.split(",")]
            stream,pts,duration = int(stream),int(pts),int(duration)
            name = "video" if stream==0 else "audio"
            equal = stream in prev and prev[stream][0]==stamp
            delta = pts-prev[stream][1] if stream in prev else 0
            print(name,counts[name],pts,duration,clocks[stream],int(equal),delta,sep="\t",file=out)
            counts[name]+=1
            counts["equal_images"]+=int(equal and not stream)
            counts["pts_discontinuities"]+=int(delta!=0)
            prev[stream]=(stamp,pts+duration)
    return dict(counts,sha256=digest(path))


def route_index(work,info,file):
    """Stream only the input member. The index contains one entry per 256 frames."""
    import tarfile
    from .libtas import read_frame
    count,rate=info["frames"],info["pin"]["fps"]
    blocks=[]
    with tarfile.open(work/"movie.ltm","r|gz") as movie, (work/"frames.tsv").open() as frames:
        for member in movie:
            if member.name!="inputs":
                continue
            rows=movie.extractfile(member)
            current=next(frames).split()
            origin=int(current[1])*10**9+int(current[2])
            last=0
            for n in range(count):
                if n%256==0:
                    chunk=[]
                if current and int(current[0])==n:
                    now=(int(current[1])*10**9+int(current[2])-origin)//1000
                    current=next(frames,"").split()
                elif n==0:
                    now=0
                else:
                    raise TelosError(f"missing frame {n} in review journal")
                if now<last:
                    raise TelosError("non-monotonic route clock")
                last=now
                row=rows.readline(1026)
                if not row or len(row)>1026:
                    raise TelosError("oversized or missing movie row")
                try:
                    text = row.decode("ascii").strip()
                    if text.startswith("|FR|"):
                        hz,_ = read_frame(text[3:],rate)
                        note = "Restart game"
                    else:
                        hz,note=read_frame(text,rate)
                except ValueError:
                    hz,note=None,"opaque input · "+row.hex()
                chunk.append([now,hz,note])
                if len(chunk)==256 or n==count-1:
                    blocks.append([file.tell(),chunk[0][0]])
                    file.write(json.dumps(chunk,separators=(",",":")).encode())
            if current or rows.read(1):
                raise TelosError("movie and route lengths differ")
            return json.dumps(dict(count=count,blocks=blocks,video=file.tell(),
                                   movie=info["movie_sha256"]),separators=(",",":")).encode()
    raise TelosError("movie has no inputs")
