"""Hash the pre-HUD game image and libTAS mix at the same input boundary."""
import re

from .libtas_session import digest,lua_path
from .supervisor import TelosError

FIELDS = ("draw","width","height","rgba","picture_bytes","rate","channels","bits",
          "samples","pcm","pcm_bytes")


def script(work,count,pcm=False):
    return SCRIPT.replace("@PCM@","true" if pcm else "false").replace("@PATH@",lua_path(work/"mixed.tsv")).replace("@END@",str(count))


SCRIPT = r"""
local mediaFile = assert(io.open("@PATH@","w"))
mediaFile:setvbuf("line")
local mediaSample,mediaPCM,mediaImageHash,mediaAudioHash
callback.onFrame(function()
    local n = movie.currentFrame()
    if n >= @END@ then return end
    mediaSample = "?"
    if gui.stasisMedia then
        local values = {gui.stasisMedia(@PCM@)}
        mediaPCM = nil
        if @PCM@ then
            if #values ~= 12 then return end
            mediaPCM = table.remove(values)
        end
        if #values == 11 then
            mediaImageHash,mediaAudioHash = values[4],values[10]
            mediaSample = table.concat(values,",")
        end
    end
    mediaFile:write(n,"\t",mediaSample,"\n")
    if mediaSample == "?" and runtime.stopPlayback then runtime.stopPlayback() end
end)
"""


def parse(raw):
    try:
        row = dict(zip(FIELDS,raw.split(","),strict=True))
        for field,value in row.items():
            if field in ("pcm","rgba"):
                if not re.fullmatch("[0-9a-f]{64}",value):
                    raise ValueError("digest")
            else:
                row[field] = int(value)
        if row["draw"] not in (0,1) or min(row["width"],row["height"]) < 0:
            raise ValueError("skipped or unreadable drawing")
        if (row["draw"] != int(row["picture_bytes"]>0) or
                row["width"]*row["height"]*4 != row["picture_bytes"]):
            raise ValueError("invalid image dimensions")
        if (not 1<=row["channels"]<=8 or row["bits"] not in (8,16) or
                not 1<=row["rate"]<=384000 or row["samples"]<0 or
                row["pcm_bytes"]*8 != row["bits"]*row["channels"]*row["samples"]):
            raise ValueError("invalid mixer format")
        return row
    except (TypeError,ValueError) as exc:
        raise TelosError(f"unavailable or inconsistent libTAS media: {exc}") from exc


def rows(work):
    with (work/"mixed.tsv").open() as f:
        for line in f:
            n,raw = line.rstrip().split("\t")
            yield (int(n),*parse(raw).values())


def seal(work,info):
    draws = samples = visits = 0
    for visits,row in enumerate(rows(work),1):
        draws += row[1]
        samples += row[9]
    if visits != info["observations"]["rows"] or not draws or not samples:
        raise TelosError("missing image or PCM observations")
    info["mixed"] = dict(draws=draws,samples=samples,visits=visits,sha256=digest(work/"mixed.tsv"))


class MonitorAudio:
    """Optional host output. Drop queued samples whenever the timeline changes."""
    def __init__(self):
        self.proc = None
        self.format = None

    def play(self,pcm,row):
        import subprocess
        fmt = (row["bits"],row["channels"],row["rate"])
        if self.format != fmt:
            self.close()
            bits,channels,rate = fmt
            self.proc = subprocess.Popen(["aplay","-q","-t","raw","-f","S16_LE" if bits==16 else "U8",
                                          "-c",str(channels),"-r",str(rate),"--buffer-time=80000"],
                                         stdin=subprocess.PIPE)
            self.format = fmt
        try:
            self.proc.stdin.write(pcm)
            self.proc.stdin.flush()
        except BrokenPipeError as exc:
            raise TelosError("host audio monitor stopped") from exc

    def close(self):
        import subprocess
        if self.proc is None:
            return
        proc,self.proc,self.format = self.proc,None,None
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
