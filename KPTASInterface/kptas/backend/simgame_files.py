"""Adapter for the bundled KST simulator's file ABI. No KotOR wire or score."""
import json
import subprocess
from itertools import zip_longest
from pathlib import Path

from ..libtas_session import digest, tool
from ..supervisor import TelosError


def simulate(ctx, args):
    cfg = ctx.cfg()
    configured = cfg["sim"]["simgame_exe"]
    default = Path(__file__).resolve().parents[2]/"native/simgame/build/SimGame.exe"
    exe = (args.exe or (default if configured == "auto" else ctx.base/configured)).resolve(strict=True)
    wine = tool(cfg["game"]["wine"])
    if not 1 <= args.ticks <= 1000000 or not 0 <= args.seed < 2**32 or args.audit_every < 0:
        raise TelosError("invalid simulator tick count, seed or sweep interval")
    if args.timeout<=0:
        raise TelosError("positive simulation timeout required")
    if len(args.restore)>16:
        raise TelosError("SimGame accepts at most 16 planned restores")
    cursor = -1
    for at, target in args.restore:
        if not (cursor < at < args.ticks and 0 <= target < at):
            raise TelosError("restore must be reachable and target an earlier gate")
        cursor = target
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    argv = [str(wine),str(exe),"--dir",".","--ticks",str(args.ticks),"--seed",str(args.seed),
            "--audit-every",str(args.audit_every)]
    if args.restore:
        argv += ["--plan", ",".join(f"{a}:{b}" for a,b in args.restore)]
    receipt = dict(format="kst-simgame/1",simulation=True,game_eligible=False,
                   executable=digest(exe), wine=digest(wine), settings=argv[2:],
                   capabilities=["roots","gate_stats","planned_restore","page_audit"],
                   status="incomplete")
    try:
        with (out/"process.log").open("xb") as log:
            proc = subprocess.run(argv,cwd=out,stdout=log,stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, timeout=args.timeout)
        receipt["exit"] = proc.returncode
        roots,stats = out/"roots-run.txt",out/"stats-run.txt"
        receipt.update(roots=digest(roots),stats=digest(stats))
        seen = {}
        with roots.open() as r, stats.open() as s:
            for a,b in zip_longest(r,s):
                if not a or not b:
                    raise TelosError("unpaired simulator reports")
                tick, root = a.split()
                fields = b.split()
                if fields[0]!=tick or len(fields)!=18 or len(bytes.fromhex(root))!=32:
                    raise TelosError("malformed simulator gate")
                if seen.setdefault(int(tick),root)!=root:
                    raise TelosError(f"simulator continuation diverged at gate {tick}")
        if proc.returncode or set(seen)!=set(range(args.ticks)):
            raise TelosError("incomplete simulator run or failed restore/audit")
        receipt["status"]="finished"
    except subprocess.TimeoutExpired as exc:
        raise TelosError("simulator timeout") from exc
    finally:
        (out/"simulation.json").write_text(json.dumps(receipt,indent=2))
    return 0
