"""Linux smoke test of the input boundary, not a model host. No fallback."""
import json
from pathlib import Path
import subprocess
import tempfile

import synthetic
import vault

# Run a fixed probe, never a caller-supplied program or company case.
PROBE = r"""
import json, os, socket
with open('/input/packet.json','rb') as f:
    packet=json.load(f)
visible=os.listdir('/input')
blocked=[n for n in ('/workspace','/home','/vault','/proc','/tmp','/.git') if not os.path.exists(n)]
try:
    with open('/input/packet.json','a'): pass
    readonly=False
except PermissionError:
    readonly=True
except OSError as exc:
    import errno
    readonly=exc.errno==errno.EROFS
print(json.dumps(dict(inputs=visible, blocked=blocked,
    packet_read=set(packet)=={'as_of','mode','task','method','sources'}
                and set(packet['sources'])=={'S001.txt'},
    network_interfaces=[name for _,name in socket.if_nameindex()],readonly=readonly,
    inherited_secret='P0_PROBE_PRIVATE' in os.environ)))
"""


def smoke():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        spec = synthetic.fixture(root)
        run = root / spec["run_id"]
        first = vault.prepare(run, spec, root / "inputs", root / "objects")
        vault.export_packet(run, first["pin"], root / "runner")
        packet = root / "runner/packet.json"
        cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--dir", "/input",
               "--ro-bind", str(packet), "/input/packet.json", "--chdir", "/input",
               "--", "/usr/bin/python3", "-IBS", "-c", PROBE]
        p = subprocess.run(cmd, env={"PATH": "/usr/bin:/bin", "P0_PROBE_PRIVATE": "synthetic"},
                           check=True, stdout=subprocess.PIPE, text=True, timeout=15)
        results = json.loads(p.stdout)
        if not (results["inputs"] == ["packet.json"] and len(results["blocked"]) == 6
                and results["readonly"] and results["packet_read"]
                and not results["inherited_secret"] and set(results["network_interfaces"]) <= {"lo"}):
            raise SystemExit("Isolation checks failed")
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    smoke()
