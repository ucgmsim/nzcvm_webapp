#!/usr/bin/env python3
"""Stand in for the commands that the Mantle scripts call.

The ``mantle`` fixture links this file into a folder at the front of PATH
under each command's name. State lives in a JSON file, so that commands run by
different processes see each other's effects. A call that the stand-ins do not
know, or that names the failing RAID, is written to ``violations`` and fails
the test.
"""

import gzip
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import NoReturn

FAKE = Path(os.environ["FAKE_MANTLE_DIR"])
ROOT = os.environ["NZCVM_WEBAPP_TEST_ROOT"]
UNIT = Path(ROOT) / "etc/systemd/system/nzcvm_webapp.service"
SERVICE = "nzcvm_webapp.service"
LABEL = "org.quakecore.nzcvm-webapp.service"
RAID = "/mnt/mantle_data"


def load() -> dict:
    """Read the shared state."""
    return json.loads((FAKE / "state.json").read_text())


def save(state: dict) -> None:
    """Replace the shared state in one step."""
    temporary = FAKE / f"state.{os.getpid()}"
    temporary.write_text(json.dumps(state))
    temporary.replace(FAKE / "state.json")


def violation(message: str) -> NoReturn:
    """Record a call that should never happen, and stop."""
    with (FAKE / "violations").open("a") as stream:
        stream.write(message + "\n")
    sys.exit(f"stand-in: {message}")


def fail(message: str, status: int = 1) -> NoReturn:
    """Fail as the real command would."""
    print(message, file=sys.stderr)
    sys.exit(status)


def record(argv: list[str]) -> None:
    """Log the call, its settings and the unit that systemd would act on."""
    entry = {
        "argv": argv,
        "env": {k: v for k, v in os.environ.items() if k.startswith("NZCVM_")},
        "unit_text": UNIT.read_text() if UNIT.exists() else None,
        "loaded_unit": load()["loaded_unit"],
    }
    with (FAKE / "calls.jsonl").open("a") as stream:
        stream.write(json.dumps(entry) + "\n")


def is_new(image: str) -> bool:
    """Tell an image of the release being installed from the previous one's."""
    return image in load()["new_images"]


def make_run(state: dict) -> None:
    """Leave the folder of an unfinished run where the live release keeps it."""
    container = state["containers"]["nzcvm_webapp_backend"]
    (Path(container["scratch"]) / "some-run/nzcvm_output").mkdir(parents=True)


def render(template: str, name: str, container: dict) -> str:
    """Fill in the few Go templates that the scripts use."""
    values = {
        ".Names": name,
        ".Image": container["image"],
        ".State.Status": container["status"],
        ".State.Health.Status": container["health"],
        ".HostConfig.RestartPolicy.Name": container["restart"],
        f'.Label "{LABEL}"': container["label"],
        f'index .Config.Labels "{LABEL}"': container["label"],
    }

    def value(match: re.Match) -> str:
        if match[1] not in values:
            violation(f"unknown template {match[0]}")
        return values[match[1]]

    return re.sub(r"\{\{(.*?)\}\}", value, template)


def start_container(state: dict, name: str) -> None:
    """Start a container, unless its host port is taken."""
    container = state["containers"][name]
    for other_name, other in state["containers"].items():
        if (
            other_name != name
            and container["port"]
            and other["port"] == container["port"]
            and other["status"] == "running"
        ):
            fail(f"Bind for {container['port']} failed: port is already allocated")
    container["status"] = "running"


def compose(args: list[str]) -> None:
    """Act on the containers of one compose project."""
    try:
        os.stat(".")
    except PermissionError:
        # sudo keeps the caller's folder, which this account may not enter.
        fail("stat .: permission denied")
    options = {}
    while args and args[0] in {"-p", "-f"}:
        options[args[0]], args = args[1], args[2:]
    project = options.get("-p") or violation("compose without -p")
    if not Path(options.get("-f", "")).is_file():
        violation("compose without a compose file")
    state = load()
    containers = state["containers"]
    ours = [n for n, c in containers.items() if c["project"] == project]
    verb, flags = args[0], args[1:]
    if verb == "up":
        if not set(flags) <= {"--no-build", "--abort-on-container-exit", "-d"}:
            violation(f"unknown compose up flags {flags}")
        for source in ("NZCVM_WEBAPP_DATA_DIR", "NZCVM_WEBAPP_SCRATCH_DIR"):
            if not Path(os.environ[source]).is_dir():
                fail("invalid mount config: bind source path does not exist")
        prefix = os.environ.get("NZCVM_WEBAPP_NAME_PREFIX", "")
        trial = prefix == "trial-"
        for part in ("backend", "frontend"):
            name = f"{prefix}nzcvm_webapp_{part}"
            if name in containers:
                fail(f'Conflict. The container name "/{name}" is already in use')
            image = os.environ[f"NZCVM_WEBAPP_{part.upper()}_IMAGE_ID"]
            unhealthy = trial and "trial_unhealthy" in state["faults"]
            containers[name] = {
                "image": image,
                "status": "created",
                "health": "unhealthy" if unhealthy else "healthy",
                "restart": "no",
                "label": SERVICE,
                "project": project,
                "port": os.environ.get("NZCVM_WEBAPP_PUBLISH", "8888")
                if part == "frontend"
                else "",
                "scratch": os.environ["NZCVM_WEBAPP_SCRATCH_DIR"],
                "models": os.environ.get("NZCVM_WEBAPP_MODEL_VERSIONS", ""),
                "engine": os.environ.get("NZCVM_WEBAPP_ENGINE_VERSION", ""),
                "data_tag": os.environ.get("NZCVM_WEBAPP_DATA_TAG", ""),
            }
            save(state)
            start_container(state, name)
        if trial and "model_started_during_trial" in state["faults"]:
            make_run(state)
        state["trials"] += trial
    elif verb == "stop" and flags in ([], ["--timeout", "30"]):
        for name in ours:
            containers[name]["status"] = "exited"
    elif verb == "down" and not flags:
        for name in ours:
            del containers[name]
    else:
        violation(f"unknown compose command {args}")
    save(state)


def docker(args: list[str]) -> None:
    """Act on the recorded containers and images."""
    if args[:2] != ["--host", "unix:///run/user/1009/docker.sock"]:
        violation(f"docker called for another account: {args}")
    args = args[2:]
    state = load()
    containers = state["containers"]
    if state["docker_delays"]:
        state["docker_delays"] -= args[0] == "info"
        save(state)
        fail("Cannot connect to the Docker daemon")

    def named(name: str) -> dict:
        if name not in containers:
            fail(f"Error response from daemon: No such container: {name}")
        return containers[name]

    match args:
        case ["info", *_]:
            print("28.1.1")
        case ["system", "df"]:
            print("TYPE      TOTAL  ACTIVE  SIZE\nImages    2      2       2.1GB")
        case ["image", "inspect", "--format", "{{.Id}}", image]:
            if image not in state["images"]:
                fail(f"Error response from daemon: No such image: {image}")
            print(image)
        case ["image", "load"]:
            loaded = gzip.decompress(sys.stdin.buffer.read()).decode().split()
            if "another_image_is_loaded" in state["faults"]:
                loaded = ["sha256:" + "d" * 64]
            state["images"] += loaded
            print(*(f"Loaded image ID: {image}" for image in loaded), sep="\n")
        case ["container", "ls", "--all", "--format", template]:
            for name, container in containers.items():
                print(render(template, name, container))
        case ["container", "inspect", "--format", template, name]:
            print(render(template, name, named(name)))
        case ["exec", name, "sh", "-c", script]:
            container = named(name)
            if container["status"] != "running":
                fail(f"container {name} is not running")
            if "exec_fails" in state["faults"]:
                fail("OCI runtime exec failed: exec failed")
            # Run the real command on the folder that the container would see.
            environment = {"PATH": "/usr/bin:/bin"}
            if container["scratch"] != state["container_tmp"]:
                environment["NZCVM_SCRATCH_DIR"] = container["scratch"]
            script = script.replace("/tmp", state["container_tmp"])
            result = subprocess.run(["sh", "-c", script], env=environment, check=False)
            sys.exit(result.returncode)
        case ["compose", *rest]:
            compose(rest)
            return
        case _:
            violation(f"unknown docker command {args}")
    save(state)


def unit_commands(text: str, key: str) -> list[list[str]]:
    """List the commands that a unit gives for one key."""
    return [
        shlex.split(ROOT + line.removeprefix(f"{key}=").removeprefix("-"))
        for line in text.splitlines()
        if line.startswith(f"{key}=")
    ]


def clean_environment() -> dict[str, str]:
    """Drop the caller's settings, as systemd and sudo do."""
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("NZCVM_") or k == "NZCVM_WEBAPP_TEST_ROOT"
    }


def systemctl(args: list[str]) -> None:
    """Run the loaded unit's own commands, in systemd's order."""
    state = load()
    unit = state["loaded_unit"]
    verb = args[0]
    if verb == "daemon-reload":
        state["loaded_unit"] = UNIT.read_text()
        save(state)
        return
    if args[-1] != SERVICE:
        violation(f"systemctl called for another service: {args}")
    if verb == "reset-failed":
        # Nothing keeps a unit loaded that is neither running nor enabled.
        if not state["enabled"] and state["service"] == "inactive":
            fail(f"Failed to reset failed state of unit {SERVICE}: not loaded.")
        return
    if verb == "is-active":
        if "--quiet" not in args:
            print(state["service"])
        sys.exit(0 if state["service"] == "active" else 3)
    if RAID in unit:
        violation(f"systemctl {verb} while the old unit is loaded")

    def run(key: str) -> bool:
        return all(
            subprocess.run(command, check=False, env=clean_environment()).returncode
            == 0
            for command in unit_commands(unit, key)
        )

    if verb == "enable":
        state["enabled"] = True
        save(state)
    elif verb == "stop":
        if "service_stop_fails" in state["faults"]:
            fail(f"Job for {SERVICE} canceled.")
        if "interrupted_during_stop" in state["faults"]:
            # Only the client dies; systemd carries on stopping the service.
            state["faults"] = []
            state["service"] = "deactivating"
            save(state)
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
            os.killpg(os.getpgrp(), signal.SIGHUP)
        run("ExecStop")
        run("ExecStopPost")
        state = load()
        state["service"] = "inactive"
        save(state)
    elif verb == "start":
        if state["service"] == "active":
            return  # it runs already, whatever its unit says by now
        if state["service"] == "deactivating":
            # A start waits for the stop that is under way.
            run("ExecStop")
            run("ExecStopPost")
            state = load()
        new = f"/releases/{state['new_release']}/" in unit
        faults = state["faults"] if new else []
        state["service"] = "activating"
        save(state)
        started = run("ExecStartPre") and run("ExecStart") and run("ExecStartPost")
        state = load()
        if not started or "new_service_fails_to_start" in faults:
            # Restart=always: the unit stays "activating" and tries again.
            run("ExecStop")
            run("ExecStopPost")
            fail(f"Job for {SERVICE} failed.")
        if "wrong_image_running" in faults:
            state["containers"]["nzcvm_webapp_backend"]["image"] = "sha256:" + "f" * 64
        state["service"] = "active"
        if "service_dies_after_start" in faults:
            state["service"] = "activating"
        save(state)
        for fault, number in (
            ("sighup_during_start", signal.SIGHUP),
            ("sigint_during_start", signal.SIGINT),
        ):
            if fault in faults:
                # A terminal signals its whole foreground group, this included.
                signal.signal(number, signal.SIG_DFL)
                os.killpg(os.getpgrp(), number)
        if "output_lost_during_start" in faults:
            # Closing a terminal signals the installer, not the commands it waits
            # for, so a start in progress runs to its end.
            (FAKE / "starting").touch()
            time.sleep(1)
    else:
        violation(f"unknown systemctl command {args}")


def curl(args: list[str]) -> None:
    """Answer from whichever container holds the port, as its release does."""
    state = load()
    url = args[-1]
    match = re.fullmatch(
        r"http://127\.0\.0\.1:(\d+)/(model-versions/list|api/settings)", url
    )
    if not match:
        violation(f"unknown address {url}")
    ports = {match[1], f"127.0.0.1:{match[1]}"}
    serving = [
        name
        for name, container in state["containers"].items()
        if container["port"] in ports and container["status"] == "running"
    ]
    backends = [name.replace("frontend", "backend") for name in serving]
    if not serving or state["containers"][backends[0]]["status"] != "running":
        fail("curl: (7) Failed to connect", 7)
    if "nothing_answers" in state["faults"] and "8888" in ports:
        fail("curl: (28) Operation timed out", 28)
    container = state["containers"][serving[0]]
    of_new_release = is_new(container["image"]) and "8888" in ports
    if "port_does_not_answer" in state["faults"] and of_new_release:
        fail("curl: (28) Operation timed out", 28)
    # Release 2 has the first address, the releases after it the second.
    if match[2] == "model-versions/list" and container["models"]:
        versions = container["models"].split()
        print(json.dumps({"model_versions": [{"version": v} for v in versions]}))
    elif match[2] == "api/settings" and container["engine"]:
        engine, data = container["engine"], container["data_tag"]
        if "wrong_engine" in state["faults"]:
            engine = "2026.1.1"
        if "wrong_data_tag" in state["faults"]:
            data = "v2026.1.1"
        print(json.dumps({"engine": engine, "data": data, "start": {}}))
    else:
        fail("curl: (22) The requested URL returned error: 404", 22)


def main() -> None:
    """Dispatch on the name that this file was called by."""
    command, args = Path(sys.argv[0]).name, sys.argv[1:]
    if any(RAID in argument for argument in args):
        violation(f"{command} was given a path on the RAID: {args}")
    record([command, *args])
    state = load()
    match command, args:
        case "docker", _:
            docker(args)
        case "systemctl", _:
            systemctl(args)
        case "curl", _:
            curl(args)
        case "sudo", ["-u", "nzcvm_webapp", *rest]:
            os.execvpe(rest[0], rest, clean_environment())
        case "hostname", ["-s"]:
            print(state["host"])
        case "id", ["-u"]:
            print(state["uid"])
        case "id", ["-u", "nzcvm_webapp"]:
            print(1009)
        case "id", ["-g", "nzcvm_webapp"]:
            print(1010)
        case "mountpoint", ["-q", path] if path == f"{ROOT}/mnt/new_data":
            sys.exit(0 if state["mounted"] else 32)
        case "install", _:
            # Ownership needs root; everything else is done for real.
            kept = list(args)
            for flag in ("-o", "-g"):
                if flag in kept:
                    at = kept.index(flag)
                    del kept[at : at + 2]
            if "unit_write_fails" in state["faults"] and str(UNIT) in kept[-1]:
                Path(kept[-1]).write_text("[Unit]\nDescr")
                fail("install: error writing: No space left on device")
            os.execv("/usr/bin/install", ["install", *kept])
        case "df", ["--output=avail", "--block-size=1", "/home"]:
            print(f"Avail\n{state['free']}")
        case "df", ["-h", "/home"]:
            print("Filesystem  Size  Used Avail Use% Mounted on")
        case "chown", _:
            if "copy_is_damaged" in state["faults"]:
                damaged = Path(args[-1]) / "models/ep2020.zarr/zarr.json"
                damaged.write_text("{damaged}\n")
        case "systemd-analyze", ["verify", path]:
            if not Path(path).is_file():
                fail(f"Failed to load {path}")
        case "journalctl", _:
            print("stand-in journal line")
        case "sleep", _:
            time.sleep(0.01)
        case _:
            violation(f"unknown command {command} {args}")


if __name__ == "__main__":
    main()
