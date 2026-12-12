"""Build a closed source allowlist and Docker recipe; never starts or deploys."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
MODULE = __package__
ROOT = next(p for p in HERE.parents if (p/".git").exists())
FORBIDDEN = ("guardian","live_auto","v8_executor","bitunix","ccxt","trade_guardian","dotenv","telegram")
RUNTIME = ("__init__","public","broker","pivots","store","reports","service","safety","launch","archive","storage")


def module_file(name):
    stem = ROOT.joinpath(*name.split("."))
    for path in (stem.with_suffix(".py"),stem/"__init__.py"):
        if path.is_file():
            return path
    return None


def closure():
    todo = [MODULE+"."+name for name in RUNTIME if name != "__init__"]+[MODULE]
    # Source-audited audit.py loads these two known pure modules dynamically.
    tv2 = MODULE.rsplit(".seq.",1)[0]
    todo += [tv2+".backquant",tv2+".profile"]
    found = {}
    while todo:
        name = todo.pop()
        if name in found:
            continue
        path = module_file(name)
        if path is None:
            continue
        relative = path.relative_to(ROOT).as_posix()
        if any(part in path.stem.lower() for part in FORBIDDEN):
            raise ValueError("EXECUTION_MODULE_IN_BUILD: "+relative)
        found[name] = path
        package = name if path.name == "__init__.py" else name.rsplit(".",1)[0]
        for n in ast.walk(ast.parse(path.read_text("utf-8-sig"))):
            if isinstance(n,ast.Import):
                for a in n.names:
                    if module_file(a.name):
                        todo.append(a.name)
            elif isinstance(n,ast.ImportFrom):
                target = importlib.util.resolve_name("."*n.level+(n.module or ""),package) if n.level else n.module or ""
                if module_file(target):
                    todo.append(target)
                for a in n.names:
                    if module_file(target+"."+a.name):
                        todo.append(target+"."+a.name)
        parts = name.split(".")
        for i in range(1,len(parts)):
            parent = ".".join(parts[:i])
            if module_file(parent):
                todo.append(parent)
    paths = set(found.values())
    tv2_root = ROOT.joinpath(*tv2.split("."))
    paths.update((tv2_root/"profile.json",tv2_root/"source_manifest.json"))
    declared = json.loads((tv2_root/"source_manifest.json").read_text("utf-8"))
    paths.update(tv2_root/"sources"/(name+".pine") for name in declared)
    paths.add(HERE/"NOTICE.txt")
    return sorted(paths,key=lambda p:p.relative_to(ROOT).as_posix())


def prepare(out):
    out.mkdir(parents=True,exist_ok=False)
    files = closure()
    sources = {p.relative_to(ROOT).as_posix():p.read_bytes().replace(b"\r\n",b"\n") for p in files}
    checks = {p.relative_to(ROOT).as_posix():p.read_bytes()
              for p in (HERE/"test_pilot.py",HERE/"test_isolation.py",HERE/"test_storage.py")}
    manifest = dict(schema=1,trade_authority="NONE",real_execution=False,
                    files={n:hashlib.sha256(v).hexdigest() for n,v in sources.items()},
                    verification_files={n:hashlib.sha256(v).hexdigest() for n,v in checks.items()})
    target = HERE/"source_manifest.json"
    target.write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8",newline="\n")
    for name,data in sources.items():
        dest = out/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
    (out/"source_manifest.json").write_bytes(target.read_bytes())
    for name,data in checks.items():
        (out/name).write_bytes(data)
    # No COPY ., .env, .git, credentials, production modules, or whole research folders.
    docker = ["FROM python:3.12-slim-bookworm AS base",
              "WORKDIR /app",
              "RUN pip install --no-cache-dir numpy==2.3.5",
              "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1",
              "ENV PAPER_ONLY=1 TRADE_AUTHORITY=NONE REAL_EXECUTION_DISABLED=1"]
    for name in sources:
        docker.append("COPY "+json.dumps([name,"/app/"+name]))
    rel = HERE.relative_to(ROOT).as_posix()
    docker.append("COPY "+json.dumps([rel+"/source_manifest.json","/app/source_manifest.json"]))
    docker.append("RUN python -B -I /app/"+rel+"/launch.py --isolation-check > /tmp/igod-isolation.json")
    docker.append("FROM base AS verification")
    for name in checks:
        docker.append("COPY "+json.dumps([name,"/app/"+name]))
    verify = ("import hashlib,json,pathlib,sys,unittest; root=pathlib.Path('/app'); "
        "m=json.loads((root/'source_manifest.json').read_text()); "
        "assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==h for n,h in m['verification_files'].items()); "
        "(root/'.git').touch(); "
        "s=unittest.defaultTestLoader.loadTestsFromNames("+repr([MODULE+".test_pilot",MODULE+".test_isolation",MODULE+".test_storage"])+"); "
        "r=unittest.TextTestRunner(verbosity=2).run(s); "
        "sys.exit(1) if not r.wasSuccessful() else None; "
        "pathlib.Path('/tmp/igod-unit-tests.json').write_text(json.dumps(dict(tests=r.testsRun,success=True,python=sys.version,market_results=False)))")
    docker.append("RUN "+json.dumps(["python","-c",verify]))
    docker.append("FROM base AS runtime")
    # This dependency forces BuildKit to execute verification; tests and its
    # empty .git locator exist only in the discarded verification stage.
    docker.append("COPY --from=verification /tmp/igod-unit-tests.json /tmp/igod-unit-tests.json")
    docker += ["ENTRYPOINT "+json.dumps(["python","-B","-I","/app/"+rel+"/launch.py"])]
    (HERE/"Dockerfile").write_text("\n".join(docker)+"\n",encoding="utf-8",newline="\n")
    (out/"Dockerfile").write_bytes((HERE/"Dockerfile").read_bytes())
    (out/rel/"source_manifest.json").write_bytes(target.read_bytes())
    directories = sorted({str(Path(n).parent).replace("\\","/") for n in sources for _ in [0]},key=lambda n:(n.count("/"),n))
    parents = set()
    for name in sources:
        for parent in Path(name).parents:
            if str(parent) != ".":
                parents.add(parent.as_posix())
    ignore = ["**"]
    for parent in sorted(parents,key=lambda n:(n.count("/"),n)):
        ignore += ["!"+parent,parent+"/**"]
    ignore += ["!"+name for name in list(sources)+list(checks)]+["!"+rel+"/source_manifest.json"]
    (HERE/"Dockerfile.dockerignore").write_text("\n".join(ignore)+"\n",encoding="utf-8",newline="\n")
    (out/".dockerignore").write_bytes((HERE/"Dockerfile.dockerignore").read_bytes())
    with zipfile.ZipFile(out/"allowlisted-source.zip","x",compression=zipfile.ZIP_DEFLATED) as z:
        bundle = dict(sources,**checks)
        bundle.update({"source_manifest.json":target.read_bytes(),
                       rel+"/source_manifest.json":target.read_bytes(),
                       "Dockerfile":(out/"Dockerfile").read_bytes(),
                       ".dockerignore":(out/".dockerignore").read_bytes()})
        for name,data in sorted(bundle.items()):
            info = zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            z.writestr(info,data)
    return dict(files=len(sources),verification_files=len(checks),forbidden_execution_modules=0,
                credentials_in_image=0,manifest_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                docker_daemon_test="PENDING_NO_LOCAL_DOCKER",source_directory=str(out))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.out),indent=2))
