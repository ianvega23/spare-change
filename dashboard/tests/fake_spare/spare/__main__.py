"""Fake `python -m spare` for bridge tests. Behaviour comes from stub_mode.json in the cwd.

Modes: ok, exit (code), stderr_code (code + exit), exit_with_snapshot, sleep, spawn_child, big,
bad_json, wrong_major, bad_shape, remote_key.
Records argv and the environment key names next to itself so tests can check them.
"""
import json
import os
import runpy
import sys
import time
from pathlib import Path

cfg = json.loads(Path("stub_mode.json").read_text(encoding="utf-8"))
Path("argv.json").write_text(json.dumps(sys.argv), encoding="utf-8")
Path("env_keys.json").write_text(json.dumps(sorted(os.environ)), encoding="utf-8")
mode = cfg["mode"]
golden = cfg["golden"]

if mode == "ok":
    sys.argv = ["stub_exporter.py", golden]
    runpy.run_path(cfg["stub"], run_name="__main__")
elif mode == "exit":
    sys.stderr.write("Traceback: secret-looking raw stderr that must never reach the site\n")
    sys.exit(cfg["code"])
elif mode == "stderr_code":
    sys.stderr.write(json.dumps({"error": cfg["error"]}))
    sys.exit(cfg["code"])
elif mode == "exit_with_snapshot":
    sys.argv = ["stub_exporter.py", golden]
    runpy.run_path(cfg["stub"], run_name="__main__")
    sys.stdout.flush()
    sys.exit(cfg["code"])
elif mode == "spawn_child":
    import subprocess
    code = ("import time, pathlib\n"
            "while True:\n"
            " pathlib.Path('heartbeat.txt').write_text(str(time.time()))\n"
            " time.sleep(0.1)\n")
    subprocess.Popen([sys.executable, "-c", code])
    time.sleep(60)
elif mode == "remote_key":
    snap = json.loads(Path(golden).read_text(encoding="utf-8"))
    snap["config"]["expected_remote"] = "me/private"
    sys.stdout.write(json.dumps(snap))
elif mode == "sleep":
    time.sleep(60)
elif mode == "big":
    sys.stdout.write("x" * 2_000_000)
elif mode == "bad_json":
    sys.stdout.write("{not json")
elif mode == "wrong_major":
    snap = json.loads(Path(golden).read_text(encoding="utf-8"))
    snap["schema_version"] = 2
    sys.stdout.write(json.dumps(snap))
elif mode == "bad_shape":
    snap = json.loads(Path(golden).read_text(encoding="utf-8"))
    del snap["producer"]
    sys.stdout.write(json.dumps(snap))
