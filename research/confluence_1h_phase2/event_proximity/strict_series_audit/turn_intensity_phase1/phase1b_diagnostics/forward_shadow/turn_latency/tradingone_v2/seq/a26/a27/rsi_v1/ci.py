"""Authorized CI checks/builds only. No Railway token, deployment or trading."""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p/".git").exists())


def command(args, folder, name, cwd=ROOT, input=None):
    dest = folder/(name+".log")
    with dest.open("w",encoding="utf-8") as log:
        p = subprocess.run(args,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,input=input,text=True)
    if p.returncode:
        print(dest.read_text("utf-8")[-10000:],flush=True)
        raise RuntimeError("CI_COMMAND_FAILED_"+name)
    return dest


def check(folder):
    if sys.version_info[:2] != (3,12):
        raise RuntimeError("LINUX_PYTHON_312_REQUIRED")
    command([sys.executable,"-m","unittest",__package__+".test_pilot",__package__+".test_isolation",__package__+".test_storage","-v"],folder,"specific")
    command([sys.executable,"-m","unittest","discover","-v"],folder,"regression")
    for label in ("specific","regression"):
        lines=(folder/(label+".log")).read_text("utf-8").splitlines()
        print("IGOD_TEST_SUMMARY "+label+" "+" | ".join(x for x in lines if x.startswith("Ran ") or x.startswith("OK")),flush=True)
    print("IGOD_LINUX_REGRESSION_OK",flush=True)


def package_visibility(image_owner, name, token):
    url = f"https://api.github.com/users/{image_owner}/packages/container/{name}"
    request = urllib.request.Request(url,headers={"Authorization":"Bearer "+token,
        "Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"})
    try:
        with urllib.request.urlopen(request,timeout=30) as f:
            return json.load(f)["visibility"]
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise RuntimeError("PACKAGE_VISIBILITY_CHECK_FAILED_"+str(error.code)) from None




def anonymous_docker_pull_denied(reference, folder):
    import re
    config = Path(os.environ["RUNNER_TEMP"])/"igod-empty-docker-auth"
    config.mkdir(exist_ok=True)
    (config/"config.json").write_text('{"auths":{}}\n',encoding="utf-8")
    result = subprocess.run(["docker","--config",str(config),"pull",reference],
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    (folder/"anonymous-digest-pull.log").write_text(result.stdout,encoding="utf-8")
    if result.returncode == 0 or not re.search(r"denied|unauthorized|authentication required",result.stdout,re.I):
        raise RuntimeError("ANONYMOUS_DOCKER_ACCESS_NOT_DENIED")
    return dict(anonymous_pull="DENIED",empty_auth_config=True)


def image(folder, publish=True):
    builder = importlib.import_module(__package__+".build")
    context = Path(os.environ["RUNNER_TEMP"])/"igod-closed-context"
    closure = builder.prepare(context)
    command(["git","diff","--exit-code","--",str(HERE/"source_manifest.json"),str(HERE/"Dockerfile"),str(HERE/"Dockerfile.dockerignore")],folder,"reproducible-build")
    command(["docker","pull","python:3.12-slim-bookworm"],folder,"base-pull")
    raw = subprocess.check_output(["docker","image","inspect","python:3.12-slim-bookworm"],text=True)
    base = json.loads(raw)[0]["RepoDigests"][0]
    recipe = (context/"Dockerfile").read_text("utf-8").replace(
        "FROM python:3.12-slim-bookworm AS base","FROM "+base+" AS base")
    (context/"Dockerfile").write_text(recipe,encoding="utf-8",newline="\n")
    (folder/"Dockerfile.pinned").write_text(recipe,encoding="utf-8",newline="\n")
    target = os.environ["TARGET_SHA"]
    local = "igod-paper-checked:"+target[:12]
    command(["docker","build","--progress=plain","--iidfile",str(folder/"image-id.txt"),
        "--label","org.opencontainers.image.revision="+target,
        "-t",local,str(context)],folder,"docker-build")
    iso = command(["docker","run","--rm","--network","none","--read-only",
        "--tmpfs","/tmp:rw,noexec,nosuid,size=32m","--tmpfs","/data:rw,noexec,nosuid,size=16m",
        local,"--isolation-check"],folder,"docker-isolation")
    isolation = json.loads(iso.read_text().splitlines()[-1])
    assert set(isolation["checks"].values()) == {"DENIED_BEFORE_IO"}
    fs_code = (
        "import pathlib,json,hashlib,sys; p=pathlib.Path('/app'); "
        "m=json.loads((p/'source_manifest.json').read_text()); "
        "actual={str(x.relative_to(p)) for x in p.rglob('*') if x.is_file()}; "
        "expected=set(m['files'])|{'source_manifest.json'}; "
        "assert actual==expected,dict(unexpected=sorted(actual-expected),missing=sorted(expected-actual)); "
        "assert all(hashlib.sha256((p/n).read_bytes()).hexdigest()==v for n,v in m['files'].items()); "
        "print(json.dumps(dict(python=sys.version,files=len(actual),tests=json.loads(pathlib.Path('/tmp/igod-unit-tests.json').read_text()))))")
    inventory = command(["docker","run","--rm","--network","none","--read-only",
        "--entrypoint","python",local,"-B","-I","-c",fs_code],folder,"docker-inventory")
    filesystem = json.loads(inventory.read_text().splitlines()[-1])
    assert filesystem["python"].startswith("3.12.") and filesystem["tests"]["success"]
    command(["docker","run","--rm","--read-only",
        "--tmpfs","/tmp:rw,noexec,nosuid,size=32m","--tmpfs","/data:rw,noexec,nosuid,size=16m",
        local,"--public-data-check"],folder,"docker-public-data")
    info = json.loads(subprocess.check_output(["docker","image","inspect",local],text=True))[0]
    forbidden = ("BITUNIX","API_KEY","TOKEN","SECRET","PASSWORD","CREDENTIAL")
    assert not any(any(s in value.split("=",1)[0].upper() for s in forbidden) for value in info["Config"]["Env"])
    validation = dict(source_commit=target,image_config_digest=info["Id"],registry_manifest_digest=None,
        base_image=base,dockerfile_sha256=hashlib.sha256(recipe.encode()).hexdigest(),
        isolation=isolation,filesystem=filesystem,closure=closure,
        public_data_probe="PASS_NO_ACCOUNTS_ARMED",real_execution=False,trade_authority="NONE",
        railway_activated=False,deployable_registry_image=False)
    (folder/"image-validation.json").write_text(json.dumps(validation,indent=2)+"\n",encoding="utf-8")
    print("IGOD_IMAGE_VALIDATION "+json.dumps(validation),flush=True)
    if not publish:
        return validation
    owner = os.environ["GITHUB_REPOSITORY"].split("/")[0].lower()
    name = "igod-paper-trader-r3-private"
    token = os.environ.get("GH_TOKEN","")
    if not token:
        raise RuntimeError("PRIVATE_REGISTRY_PUBLISH_SECRET_REQUIRED_NO_UPLOAD")
    before = package_visibility(owner,name,token)
    if before not in (None,"private"):
        raise RuntimeError("REFUSE_NONPRIVATE_PACKAGE")
    remote = "ghcr.io/"+owner+"/"+name+":"+target
    command(["docker","tag",local,remote],folder,"image-tag")
    try:
        command(["docker","login","ghcr.io","--username",owner,"--password-stdin"],folder,"registry-login",input=token)
        if before is None:
            # Never upload application content into a namespace of unverified
            # visibility. A scratch seed contains labels only, no source/data.
            seed_context = Path(os.environ["RUNNER_TEMP"])/"igod-empty-privacy-seed"
            seed_context.mkdir(exist_ok=True)
            seed = "ghcr.io/"+owner+"/"+name+":privacy-preflight"
            recipe_seed = "FROM scratch\nLABEL org.opencontainers.image.description=Empty-privacy-preflight-no-application-content\n"
            command(["docker","build","-t",seed,"-f","-",str(seed_context)],folder,"privacy-seed-build",input=recipe_seed)
            command(["docker","push",seed],folder,"privacy-seed-push")
        visibility = None
        for attempt in range(10):
            visibility = package_visibility(owner,name,token)
            if visibility is not None:
                break
            time.sleep(3)
        if visibility != "private":
            raise RuntimeError("EMPTY_SEED_NOT_PRIVATE_NO_APPLICATION_UPLOADED")
        anonymous_docker_pull_denied("ghcr.io/"+owner+"/"+name+":privacy-preflight",folder)
        command(["docker","push",remote],folder,"registry-push")
        published = json.loads(subprocess.check_output(["docker","image","inspect",remote],text=True))[0]["RepoDigests"]
        digest = next(d for d in published if d.startswith("ghcr.io/"+owner+"/"+name+"@sha256:"))
        visibility = None
        for attempt in range(6):
            visibility = package_visibility(owner,name,token)
            if visibility is not None:
                break
            time.sleep(2)
        if visibility != "private":
            raise RuntimeError("REFUSE_NONPRIVATE_PACKAGE")
        command(["docker","pull",digest],folder,"authenticated-digest-pull")
        access = anonymous_docker_pull_denied(digest,folder)
        visibility_evidence = dict(metadata_visibility=visibility,authenticated_digest_pull="PASS",**access)
    finally:
        subprocess.run(["docker","logout","ghcr.io"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    result = dict(source_commit=target,image=digest,visibility="private",visibility_evidence=visibility_evidence,base_image=base,
        dockerfile_sha256=hashlib.sha256(recipe.encode()).hexdigest(),isolation=isolation,
        filesystem=filesystem,closure=closure,railway_activated=False,real_execution=False,
        trade_authority="NONE",private_registry_pull_setup_required=True)
    (folder/"image.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("IGOD_IMAGE_RESULT "+json.dumps(result),flush=True)


def image_check(folder):
    return image(folder,publish=False)


def history(folder):
    extend = importlib.import_module(__package__+".extend")
    result = extend.run(folder/"december")
    (folder/"historical-summary.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("IGOD_HISTORY_RESULT "+json.dumps(result),flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=["check","image","image-check","history"])
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    globals()[args.task.replace("-","_")](args.out)
