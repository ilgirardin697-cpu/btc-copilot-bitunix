"""Container launcher: drop root before imports, verify allowlist, then start paper."""
import sys
sys.dont_write_bytecode = True  # -I ignores PYTHONDONTWRITEBYTECODE.
import importlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[12]
# Locate the exported app root without importing any repository runtime.
for parent in Path(__file__).resolve().parents:
    if (parent/"source_manifest.json").is_file() and (parent/"research").is_dir():
        ROOT = parent
        break
sys.path.insert(0,str(ROOT))
MODULE = "research.confluence_1h_phase2.event_proximity.strict_series_audit.turn_intensity_phase1.phase1b_diagnostics.forward_shadow.turn_latency.tradingone_v2.seq.a26.a27.rsi_v1"


def main():
    data = Path("/data")
    safety = importlib.import_module(MODULE+".safety")
    safety.check_environment(os.environ)
    if os.name == "posix":
        if os.geteuid() == 0:
            data.mkdir(parents=True,exist_ok=True)
            os.chown(data,10001,10001)
            os.setgroups([])
            os.setgid(10001)
            os.setuid(10001)
        if os.geteuid() != 10001:
            raise PermissionError("UNPRIVILEGED_PAPER_UID_REQUIRED")
    safety.install(data,ROOT/"source_manifest.json")
    if "--isolation-check" in sys.argv:
        checks = {}
        for label,event,args in (
            ("private_dns","socket.getaddrinfo",("api.bitunix.com",443,0,0,0)),
            ("private_socket","socket.connect",(None,("127.0.0.1",443))),
            ("order_http","http.client.send",(None,b"POST /api/v3/order HTTP/1.1\r\n\r\n")),
            ("order_get","http.client.send",(None,b"GET /api/v3/order HTTP/1.1\r\n\r\n")),
            ("executor","subprocess.Popen",("anything",[],None,None))):
            try:
                sys.audit(event,*args)
            except PermissionError:
                checks[label] = "DENIED_BEFORE_IO"
            else:
                raise RuntimeError("CAPABILITY_CHECK_FAILED_"+label)
        for label,path,mode in (("private_file",ROOT/".env","rb"),
                                ("outside_volume_write",ROOT/"probe-write.txt","wb")):
            try:
                with path.open(mode):
                    pass
            except PermissionError:
                checks[label] = "DENIED_BEFORE_IO"
            else:
                raise RuntimeError("FILESYSTEM_CHECK_FAILED_"+label)
        module = importlib.import_module(MODULE+".service")
        import numpy as np
        x = np.arange(300)
        bars = np.column_stack((x*3600000,100+x*.01,101+x*.01,99+x*.01,100+x*.01,np.ones(300)))
        # Exercise the exported pure numerical modules and original source/settings hashes.
        original = importlib.import_module(MODULE.rsplit(".a26.a27.",1)[0]+".maths")
        original.Frame(bars,"1h",300*3600000)
        print(json.dumps(dict(checks=checks,pure_indicator_smoke=300,real_execution=False,trade_authority="NONE")))
        return
    if "--public-data-check" in sys.argv:
        public = importlib.import_module(MODULE+".public")
        client = public.Client()
        stamp,clock_receipt = client.server_time()
        quote_receipt = client.quote()
        quote = public.normalize_quote(quote_receipt)
        data.mkdir(parents=True,exist_ok=True)
        (data/"clock.json").write_bytes(clock_receipt.raw)
        (data/"quote.json").write_bytes(quote_receipt.raw)
        proof = dict(status="PUBLIC_DATA_DIAGNOSTIC_ONLY",server_time=stamp,
            clock=clock_receipt.metadata(),quote=quote_receipt.metadata(),
            market_timestamp_verified=False,bid=quote["bid"],ask=quote["ask"],
            accounts_armed=0,real_execution=False,trade_authority="NONE")
        (data/"public-check.json").write_text(json.dumps(proof,indent=2)+"\n",encoding="utf-8")
        print(json.dumps(proof),flush=True)
        return
    service = importlib.import_module(MODULE+".service")
    service.run(data)


if __name__ == "__main__":
    main()
