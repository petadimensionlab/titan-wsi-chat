"""Set up the local, synthetic-only origin on macOS. Never creates DNS or Access policies."""
import argparse
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
AGENTS = HOME / "Library/LaunchAgents"
STATE = HOME / ".cloudflared"
DOMAIN = f"gui/{os.getuid()}"
BASE = "org.titanviewer.pathology"
PORT = 8710


def stop(name):
    label = BASE + "." + name
    target = DOMAIN + "/" + label
    if not subprocess.run(["launchctl", "print", target], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode:
        subprocess.run(["launchctl", "bootout", target], check=True)
    (AGENTS / (label + ".plist")).unlink(missing_ok=True)


def start(name, command, env):
    label = BASE + "." + name
    path = AGENTS / (label + ".plist")
    log = str(STATE / (label + ".log"))
    job = dict(Label=label, ProgramArguments=command, RunAtLoad=True, KeepAlive=True,
               WorkingDirectory=str(ROOT), EnvironmentVariables=env, ThrottleInterval=30,
               StandardErrorPath=log, StandardOutPath=log, Umask=0o077)
    with path.open("xb") as out:
        plistlib.dump(job, out)
    # launchd may still be releasing this label after a successful bootout.
    for _ in range(10):
        job_start = subprocess.run(["launchctl", "bootstrap", DOMAIN, str(path)], capture_output=True)
        if job_start.returncode == 0:
            return
        if job_start.returncode != 5:
            break
        time.sleep(1)
    raise RuntimeError(job_start.stderr.decode(errors="replace"))


def verify_origin():
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in range(30):
        try:
            client.open(f"http://127.0.0.1:{PORT}/api/slides", timeout=2)
        except urllib.error.HTTPError as err:
            if err.code == 403 and err.headers.get("Cloudflare-CDN-Cache-Control") == "no-store":
                return
            raise
        except urllib.error.URLError:
            time.sleep(1)
            continue
        raise RuntimeError("Anonymous origin request succeeded. Refusing to connect.")
    raise RuntimeError("Origin did not start. Inspect the origin log in ~/.cloudflared.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["lock", "connect", "stop"])
    parser.add_argument("--host")
    parser.add_argument("--team")
    parser.add_argument("--aud")
    parser.add_argument("--tunnel")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("macOS only")
    if args.action != "stop" and not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", args.host or ""):
        parser.error("Provide the exact DNS hostname")
    os.umask(0o077)
    AGENTS.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(mode=0o700, exist_ok=True)
    if args.action == "stop":
        stop("tunnel")
        stop("origin")
        return
    env = dict(TITAN_PUBLIC_HOST=args.host, TITAN_PORT=str(PORT), PYTHONUNBUFFERED="1")
    if args.action == "lock":
        env["TITAN_ACCESS_LOCKED"] = "1"
    else:
        if not re.fullmatch("[a-z0-9-]+", args.team or "") or not re.fullmatch("[a-f0-9]{64}", args.aud or ""):
            parser.error("Supply the Access team slug and application AUD")
        env.update(TITAN_ACCESS_TEAM=args.team, TITAN_ACCESS_AUD=args.aud)
        tunnel = str(uuid.UUID(args.tunnel or ""))
        creds = STATE / (tunnel + ".json")
        binary = shutil.which("cloudflared")
        if not binary or not creds.is_file():
            parser.error("Install cloudflared and create the named tunnel first")
        config = STATE / "pathology.yml"
        template = (ROOT / "cloudflared.example.yml").read_text()
        for key, value in [("TUNNEL_UUID", tunnel), ("/absolute/path/to/" + tunnel + ".json", str(creds)),
                           ("viewer.example.org", args.host), ("TEAM_SLUG", args.team),
                           ("ACCESS_APP_AUD", args.aud), (":8700", f":{PORT}")]:
            template = template.replace(key, value)
        config.write_text(template)
        cmd = [binary, "tunnel", "--config", str(config)]
        subprocess.run(cmd + ["ingress", "validate"], check=True)
    stop("tunnel")
    stop("origin")
    start("origin", [str(ROOT / ".venv/bin/python"), str(ROOT / "app.py"), "--demo"], env)
    verify_origin()
    print("Origin rejects anonymous requests on loopback port", PORT)
    if args.action == "connect":
        start("tunnel", cmd + ["run", tunnel], {})


if __name__ == "__main__":
    main()
