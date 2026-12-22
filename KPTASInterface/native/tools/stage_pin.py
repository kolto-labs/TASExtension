"""Admission shared by both native drivers before releasing the game gate."""
import hashlib
import json

WRITABLE = ("Saves","Temp","currentgame","gameinprogress","logs","Tempclient",
            "LocalVault","DMVault","ServerVault")
REGISTRY = ("system.reg","user.reg","userdef.reg")


def fingerprint(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"expected a regular staged file at {path}")
    with path.open("rb") as src:
        return hashlib.file_digest(src,"sha256").hexdigest()


def tree(root):
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError(f"missing save directory {root}")
    files = {}
    for p in root.rglob("*"):
        if p.is_symlink():
            raise RuntimeError("linked game saves are unsupported")
        name = p.relative_to(root).as_posix().casefold()
        if name in files:
            raise RuntimeError(f"ambiguous Windows path {name}")
        files[name] = None if p.is_dir() else fingerprint(p)
    return files


def prepare(a):
    roots = [a.stage,a.pin,a.prefix,a.session]
    if hasattr(a,"prefix_pin"):
        roots.append(a.prefix_pin)
    for path in roots:
        if path.is_symlink() or not path.is_dir():
            raise RuntimeError(f"expected a private directory at {path}")
        if any(path.resolve().is_relative_to(other.resolve()) for other in roots if other is not path):
            raise RuntimeError("keep live, template and output trees separate")
    reserved = {d.casefold():d for d in (*WRITABLE,"swkotor.ini","dinput8.dll")}
    for path in a.stage.iterdir():
        if path.name.casefold() in reserved and (
                path.name != reserved[path.name.casefold()] or path.is_symlink() or
                (path.is_file() and path.stat().st_nlink > 1)):
            raise RuntimeError(f"ambiguous or shared stage path {path}")
    pin = dict(exe_sha256=fingerprint(a.stage/"swkotor.exe"),shim_sha256=fingerprint(a.dll),
               ini=fingerprint(a.pin/"swkotor.ini"),saves=tree(a.pin/"saves"))
    if hasattr(a,"prefix_pin"):
        for name in REGISTRY:
            path = a.prefix/name
            if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
                raise RuntimeError(f"shared registry destination {path}")
        pin["registry"] = {name:fingerprint(a.prefix_pin/name) for name in REGISTRY}
    return pin


def check_copy(a,pin):
    seen = dict(exe_sha256=fingerprint(a.stage/"swkotor.exe"),
                shim_sha256=fingerprint(a.stage/"dinput8.dll"),
                ini=fingerprint(a.stage/"swkotor.ini"),saves=tree(a.stage/"Saves"))
    if "registry" in pin:
        seen["registry"] = {name:fingerprint(a.prefix/name) for name in REGISTRY}
    if seen != pin or any((a.stage/name).exists() for name in WRITABLE if name not in ("Saves","logs")):
        raise RuntimeError("staged files differ from initial pin")
    (a.session/"initial-files.json").write_text(json.dumps(pin,sort_keys=True))


def admit(hello,pin):
    for field in ("exe_sha256","shim_sha256"):
        if hello.get(field) != pin[field]:
            raise RuntimeError(f"loaded {field} differs from staged runtime")
    if (hello.get("proto") != "kptas-wire/1" or hello.get("build") != "k1_gog_103"
            or not hello["caps"].get("tick_verbclass") or not hello.get("seed_hooked") or not hello["caps"].get("ring")):
        raise RuntimeError("incompatible native build, seed clock or ring")
