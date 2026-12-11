"""Fail-closed application capability guard. No secret values are logged."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys
import sysconfig
import urllib.parse

_installed = False
SECRET_NAME = re.compile(r"BITUNIX|API.?KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|PRIVATE.?KEY|AUTHORIZATION",re.I)


def python_read_paths():
    """Interpreter-derived library locations; never trust PYTHONPATH or a whole prefix."""
    paths = sysconfig.get_paths()
    base = sysconfig.get_paths(vars=dict(base=sys.base_prefix,platbase=sys.base_exec_prefix,
        installed_base=sys.base_prefix,installed_platbase=sys.base_exec_prefix,
        prefix=sys.base_prefix,exec_prefix=sys.base_exec_prefix))
    modules = {Path(p[k]).resolve() for p in (paths,base) for k in ("stdlib","platstdlib") if p.get(k)}
    packages = {Path(paths[k]).resolve() for k in ("purelib","platlib") if paths.get(k)}
    active = {Path(p).resolve() for p in sys.path if p}
    packages.update(Path(base[k]).resolve() for k in ("purelib","platlib")
                    if base.get(k) and Path(base[k]).resolve() in active)
    shared = sysconfig.get_config_var("DESTSHARED")
    if shared:
        modules.add(Path(shared).resolve())
    # Windows venv extensions live in the base DLLs directory, not its Lib.
    if os.name == "nt":
        modules.add((Path(sys.base_prefix)/"DLLs").resolve())
    return modules,packages


def check_environment(environ):
    forbidden = [name for name in environ if SECRET_NAME.search(name)]
    if forbidden:
        raise PermissionError("PRIVATE_CREDENTIAL_ENVIRONMENT_REFUSED")
    for key,expected in (("TRADE_AUTHORITY","NONE"),("REAL_EXECUTION_DISABLED","1"),("PAPER_ONLY","1")):
        if environ.get(key,expected) != expected:
            raise PermissionError("PAPER_FLAGS_REQUIRED")


def install(data, manifest=None):
    global _installed
    if _installed:
        return
    check_environment(os.environ)
    data = Path(data).resolve()
    if data == Path(data.anchor) or data == Path.home():
        raise PermissionError("DEDICATED_DATA_DIRECTORY_REQUIRED")
    manifest = Path(manifest or os.environ.get("IGOD_SOURCE_MANIFEST","/app/source_manifest.json"))
    declared = json.loads(manifest.read_text("utf-8"))
    app = manifest.parent.resolve()
    allowed = set()
    for name,digest in declared["files"].items():
        path = (app/name).resolve()
        if not path.is_relative_to(app) or SECRET_NAME.search(path.name) or ".git" in path.parts or path.name.startswith(".env"):
            raise PermissionError("UNSAFE_IMAGE_CONTENT")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise PermissionError("IMAGE_SOURCE_HASH")
        allowed.add(path)
    modules,packages = python_read_paths()
    def library_read(path):
        if any(path.is_relative_to(p) for p in packages):
            return True
        return (path.suffix.lower() in (".py",".pyc",".pyd",".so") and
                not any(part in ("site-packages","dist-packages") for part in path.parts) and
                any(path.is_relative_to(p) for p in modules))
    addresses = set()
    original_dns = socket.getaddrinfo

    def dns(host,port,*args,**kwargs):
        if host != "data-api.binance.vision" or port != 443:
            raise PermissionError("PRIVATE_OR_ORDER_NETWORK_DISABLED")
        results = original_dns(host,port,*args,**kwargs)
        for result in results:
            ip = result[4][0]
            if not ipaddress.ip_address(ip).is_global:
                raise PermissionError("PRIVATE_NETWORK_ADDRESS_REFUSED")
            addresses.add(ip)
        return results

    def audit(event,args):
        if event == "socket.getaddrinfo" and (args[0] != "data-api.binance.vision" or args[1] != 443):
            raise PermissionError("PRIVATE_OR_ORDER_NETWORK_DISABLED")
        if event == "socket.connect":
            address = args[1]
            if not isinstance(address,tuple) or address[0] not in addresses or address[1] != 443:
                raise PermissionError("NON_PUBLIC_DATA_CONNECTION_DISABLED")
        if event == "http.client.connect" and (args[1] != "data-api.binance.vision" or args[2] != 443):
            raise PermissionError("PRIVATE_HTTP_CONNECTION_DISABLED")
        if event == "http.client.send":
            raw = args[1]
            if not isinstance(raw,bytes):
                raise PermissionError("UNVERIFIABLE_HTTP_REQUEST")
            first = raw.split(b"\r\n",1)[0].decode("ascii")
            parts = first.split(" ")
            if len(parts) != 3 or parts[0] != "GET" or not parts[1].startswith("/"):
                raise PermissionError("ONLY_PUBLIC_GET_ENABLED")
            route = urllib.parse.urlsplit(parts[1])
            if route.path not in ("/api/v3/time","/api/v3/klines","/api/v3/ticker/bookTicker") or route.fragment:
                raise PermissionError("ORDER_ENDPOINT_DISABLED")
            if re.search(br"(?im)^(authorization|x-mbx-apikey|cookie):",raw):
                raise PermissionError("PRIVATE_AUTH_HEADER_DISABLED")
        if event in ("subprocess.Popen","os.system","os.exec","os.posix_spawn","os.spawn","pty.spawn"):
            raise PermissionError("EXECUTORS_AND_CHILD_PROCESSES_DISABLED")
        if event == "open" and not isinstance(args[0],int):
            path = Path(args[0]).resolve()
            trusted_module = library_read(path) and path.suffix.lower() in (".py",".pyc",".pyd",".so")
            if any(part in (".git",".ssh",".aws") or part.startswith(".env") for part in path.parts) or (SECRET_NAME.search(path.name) and not trusted_module):
                raise PermissionError("PRIVATE_CREDENTIAL_FILE_DISABLED")
            write = (isinstance(args[1],str) and any(c in args[1] for c in "wax+")) or bool(args[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND))
            if write and not path.is_relative_to(data):
                raise PermissionError("WRITES_OUTSIDE_PAPER_VOLUME_DISABLED")
            system = str(path).startswith("/etc/ssl/") or str(path) in ("/etc/hosts","/etc/resolv.conf","/etc/nsswitch.conf")
            cached = path.suffix == ".pyc" and any(path.name.startswith(p.stem+".") and path.parent.parent == p.parent for p in allowed)
            if not (path in allowed or path.is_relative_to(data) or library_read(path) or system or cached):
                raise PermissionError("READ_OUTSIDE_ALLOWLIST_DISABLED")
    socket.getaddrinfo = dns
    sys.addaudithook(audit)
    _installed = True
