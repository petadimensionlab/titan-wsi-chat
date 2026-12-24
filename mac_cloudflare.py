"""Set up the local, isolated demo origin on macOS. Never creates DNS or Access policies."""
import argparse
import json
import os
import plistlib
import re
import shutil
import secrets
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
STRATA_PORT = 18970
STRATA_BIN = Path("/Applications/Strata.app/Contents/Resources/control/bin/strata")
STRATA_KEY = STATE / "pathology-strata.key"


def strata_profile(model):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}", model) or "cloud" in model.lower():
        raise ValueError("Invalid Strata profile name")
    profile = HOME / ".local/share/strata/install" / f"strata-{model}.json"
    if not profile.is_file() or not STRATA_BIN.is_file():
        raise ValueError("Install the Strata application and model first")
    return profile


def start_strata(model):
    strata_profile(model)
    if not STRATA_KEY.exists():
        with os.fdopen(os.open(STRATA_KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    start("strata", [str(ROOT / ".venv/bin/python"), str(Path(__file__).resolve()),
                     "serve-strata", "--strata", model], {})


def serve_strata(model):
    profile = strata_profile(model)
    os.environ["STRATA_API_KEY"] = STRATA_KEY.read_text().strip()
    os.execv(str(STRATA_BIN), [str(STRATA_BIN), "serve", "--profile", str(profile),
                              "--host", "127.0.0.1", "--port", str(STRATA_PORT),
                              "--offline", "--max-queue", "2", "--quiet"])



def stop(name):
    label = BASE + "." + name
    target = DOMAIN + "/" + label
    if not subprocess.run(["launchctl", "print", target], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode:
        subprocess.run(["launchctl", "bootout", target], check=True)
    (AGENTS / (label + ".plist")).unlink(missing_ok=True)


def start(name, command, env, *, workdir=ROOT):
    label = BASE + "." + name
    path = AGENTS / (label + ".plist")
    log = str(STATE / (label + ".log"))
    job = dict(Label=label, ProgramArguments=command, RunAtLoad=True, KeepAlive=True,
               WorkingDirectory=str(workdir), EnvironmentVariables=env, ThrottleInterval=30,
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


def irodori_ready():
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with client.open("http://127.0.0.1:8088/health", timeout=2) as response:
            status = json.load(response)
            return status.get("status") == "ok" and status.get("model", {}).get("id") == "irodori-tts"
    except (OSError, ValueError, AttributeError):
        return False


def start_irodori(source):
    if irodori_ready():
        return
    stop("irodori")
    start("irodori", [str(source / ".venv/bin/python"), "-m", "irodori_openai_tts",
                      "--host", "127.0.0.1", "--port", "8088"],
          {"IRODORI_PRELOAD": "false", "IRODORI_ALLOW_NO_REF_VOICE": "true",
           "IRODORI_MODEL_NAME": "irodori-tts"}, workdir=source)
    for _ in range(15):
        if irodori_ready():
            return
        time.sleep(1)
    stop("irodori")
    raise RuntimeError("Irodori did not start on 127.0.0.1:8088. Check ~/.cloudflared/org.titanviewer.pathology.irodori.log.")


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
    parser.add_argument("action", choices=["lock", "connect", "stop", "serve-strata", "start-irodori"])
    parser.add_argument("--host")
    engine = parser.add_mutually_exclusive_group()
    engine.add_argument("--strata", metavar="MODEL")
    engine.add_argument("--ollama", metavar="MODEL")
    parser.add_argument("--pannuke", action="store_true", help="Include verified public lung tiles")
    parser.add_argument("--data", metavar="ROOT", help="Serve this research root behind Access instead of the demo")
    parser.add_argument("--team")
    parser.add_argument("--aud")
    parser.add_argument("--tunnel")
    parser.add_argument("--irodori-dir", type=Path, metavar="ROOT", help="Irodori TTS checkout with a working .venv")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("macOS only")
    if args.action == "serve-strata":
        serve_strata(args.strata)
        return
    if args.action in ("lock", "connect") and not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", args.host or ""):
        parser.error("Provide the exact DNS hostname")
    if args.action == "start-irodori" and not args.irodori_dir:
        parser.error("Provide --irodori-dir")
    if args.irodori_dir and args.action not in ("start-irodori", "connect"):
        parser.error("--irodori-dir is available with start-irodori or connect")
    source = args.irodori_dir.expanduser().resolve() if args.irodori_dir else None
    if source and not os.access(source / ".venv/bin/python", os.X_OK):
        parser.error("Install Irodori's Python dependencies in --irodori-dir/.venv first")
    os.umask(0o077)
    AGENTS.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(mode=0o700, exist_ok=True)
    if args.action == "stop":
        stop("tunnel")
        stop("origin")
        stop("strata")
        stop("irodori")
        return
    if args.action == "start-irodori":
        start_irodori(source)
        print("Irodori is ready on 127.0.0.1:8088")
        return
    env = dict(TITAN_PUBLIC_HOST=args.host, TITAN_PORT=str(PORT), PYTHONUNBUFFERED="1",
               PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")
    command = [str(ROOT / ".venv/bin/python"), str(ROOT / "app.py")]
    if args.data:
        data_root = Path(args.data).expanduser().resolve()
        if not (data_root / "results").is_dir():
            parser.error("--data root must contain a results/ directory")
        env.update(TITAN_ROOT=str(data_root), TITAN_PUBLIC_DATA="1",
                   TITAN_CACHE=str(STATE / "origin-cache"))
    else:
        command.append("--demo")
    if args.pannuke:
        import reference_samples, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            if not reference_samples.load(Path(tmp)):
                parser.error("Run prepare_pannuke.py first")
        command.append("--pannuke")
    for key in ("TITAN_ACCESS_EMAILS_FILE", "TITAN_TELEGRAM_BOT_TOKEN_FILE",
                "TITAN_TELEGRAM_CHAT_ID", "TITAN_TELEGRAM_HERMES_ENV_FILE"):
        if os.getenv(key):
            env[key] = os.environ[key]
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
    if args.strata and args.action == "connect":
        strata_profile(args.strata)
        env.update(TITAN_PUBLIC_CHAT="strata", TITAN_LLM_MODEL=args.strata,
                   TITAN_LLM_URL=f"http://127.0.0.1:{STRATA_PORT}/v1",
                   TITAN_LLM_KEY_FILE=str(STRATA_KEY))
    if args.ollama and args.action == "connect":
        ollama = shutil.which("ollama")
        if not ollama or "cloud" in args.ollama.lower():
            parser.error("Provide an installed local Ollama model")
        subprocess.run([ollama, "show", args.ollama], check=True, stdout=subprocess.DEVNULL)
        env.update(TITAN_PUBLIC_CHAT="ollama", TITAN_LLM_MODEL=args.ollama,
                   TITAN_LLM_URL="http://127.0.0.1:11434/v1")
    if source:
        start_irodori(source)
    stop("tunnel")
    stop("origin")
    stop("strata")
    if env.get("TITAN_PUBLIC_CHAT") == "strata":
        start_strata(args.strata)
    start("origin", command, env)
    verify_origin()
    print("Origin rejects anonymous requests on loopback port", PORT)
    if args.action == "connect":
        start("tunnel", cmd + ["run", tunnel], {})


if __name__ == "__main__":
    main()
