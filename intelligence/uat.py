"""Offline acceptance runner for an already prepared project Python."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def git_value(args):
    try:
        result = subprocess.run(["git",*args], cwd=ROOT, capture_output=True,
                                text=True, timeout=10, check=True)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def working_tree_clean():
    """Include untracked, non-ignored files in the UAT evidence cleanliness check."""
    return git_value(["status", "--porcelain", "--untracked-files=normal"]) == ""


def run_group(name, args, *, folder, env, timeout=300):
    path = folder / (name + ".log")
    print("RUN " + name, flush=True)
    with path.open("wb") as log:
        try:
            code = subprocess.run(args, cwd=ROOT, env=env, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=timeout, check=False).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.write(("\n" + type(exc).__name__ + "\n").encode())
            code = 1
    print(("PASS " if code == 0 else "FAIL ") + name, flush=True)
    return {"name": name, "returncode": code, "status": "PASS" if code == 0 else "FAIL", "log": path.name}


def main():
    if sys.version_info[:2] not in ((3,12),(3,13)):
        print("Python 3.12 or 3.13 required", file=sys.stderr)
        return 1
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    folder = ROOT / ".uat-evidence" / stamp
    folder.mkdir(parents=True, exist_ok=False)
    # Disable external integrations and isolate all DB defaults during automated acceptance.
    env = {k:v for k,v in os.environ.items() if k not in (
        "NEXSCOPE_API_KEY","SHOPEE_FEED_TOKEN","SHOPEE_FEED_ALLOWED_HOSTS",
        "SHOPEE_LMSTUDIO_TOKEN","SHOPEE_OPERATOR_TOKEN")}
    env.update(SELEKT_LICENSE_SECRET="", SHOPEE_LMSTUDIO_MODEL="", PYTHONUTF8="1")
    report = {"commit":git_value(["rev-parse","HEAD"]),
              "branch":git_value(["branch","--show-current"]),
              "working_tree_clean":working_tree_clean(),
              "os":platform.system(), "os_release":platform.release(),
              "macos_version":platform.mac_ver()[0], "architecture":platform.machine(),
              "python":platform.python_version(), "groups":[],
              "not_verified":["system-default browser and native window integration",
                              "physical LM Studio inference","authorized live Shopee data",
                              "platform fee tiers","production readiness"]}
    with tempfile.TemporaryDirectory(prefix="shopee-uat-") as tmp:
        env["SELEKT_DB_PATH"] = str(Path(tmp)/"isolated.db")
        browser_install = [sys.executable, "-m", "playwright", "install"]
        if platform.system() == "Linux":
            browser_install.append("--with-deps")
        browser_install.append("chromium")
        report["groups"].append(run_group("browser_setup", browser_install,
                                          folder=folder, env=env, timeout=900))
        for name, args in (
            ("dependencies",[sys.executable,"-m","pip","check"]),
            ("syntax",[sys.executable,"-m","compileall","-q","intelligence","selekt/selekt-frontend/main.py","tests"]),
            ("offline_http_and_browser",[sys.executable,"-m","unittest","discover","-s","tests","-p","test_intelligence_*.py","-v"]),
        ):
            report["groups"].append(run_group(name,args,folder=folder,env=env,timeout=600))
    passed = all(g["returncode"] == 0 for g in report["groups"])
    report["status"] = "OFFLINE_PASS" if passed else "OFFLINE_FAIL"
    (folder/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(report["status"], flush=True)
    print("EVIDENCE=" + str(folder), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
