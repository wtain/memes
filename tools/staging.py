"""Local staging stack (A0): the real prod configuration of environment `it` (Postgres, backend with APP_STAGE=prod, Caddy with TLS from
a local CA) in Docker on the workstation. Operator guide: deploy/staging/README.md.

    python -m tools.staging init [--lan-ip IP]   write deploy/staging/env/staging.env (ports, random passwords) and the ssh host's three
                                                 keypairs in deploy/staging/state/keys/; run again keeps values and keys
    python -m tools.staging up                   build the images and the prod web build, provision Postgres (first run only; an existing
                                                 database takes the VPS release path), migrate, start everything, then export Caddy's
                                                 local root CA to deploy/staging/state/caddy-root.crt
    python -m tools.staging export-ca            only that last step (a stack that is already up)
    python -m tools.staging down                 stop and remove the containers (data in deploy/staging/state/ and volumes stay)
    python -m tools.staging reset                down -v, then delete deploy/staging/state/ and the env file (asks for `reset staging`)
    python -m tools.staging status               addresses and `docker compose ps` of both projects
    python -m tools.staging clone-dev            start the dev clone database, copy the live dev `it` database into it through
        [--live-env-dir DIR]                     DATABASE_URL_READONLY of environments/.env.it only, write environments/.env.it.staging
                                                 and environments/.env.it.staging.sync (the dev side of the sync tools' --profile staging);
                                                 from a worktree, DIR = <main checkout>/environments holds the live env files

Every argument list comes from tools/staging_steps.py. A failed step stops `up` with one line naming it (exit 1); `down` can always
remove what a failed `up` started. No password is ever printed or put in an argument list.
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Protocol

from tools import staging_steps as steps
from tools.staging_steps import StagingError, Step


class Runner(Protocol):
    def run(self, step: Step) -> int: ...


class SubprocessRunner:
    """Runs a step with the console attached (build and compose output is shown as it comes). The inherited environment loses every key
    the env file sets, so a DATABASE_URL (or any other value) exported in the operator's shell can never override the staging one."""

    def __init__(self, strip: Iterable[str]):
        self.strip = set(strip)

    def environment(self, step: Step) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in self.strip}
        env.update(step.env)
        return env

    def run(self, step: Step) -> int:
        program = shutil.which(step.argv[0])  # finds pnpm.cmd and docker.exe on Windows
        if program is None:
            return 127
        try:
            return subprocess.run([program, *step.argv[1:]], env=self.environment(step), check=False).returncode
        except OSError:
            return 126


def git_tracked(path: Path) -> bool:
    """True when git tracks `path` in the checkout that holds it. A git that cannot answer is a refusal, not a "no"."""
    root = steps.ROOT
    try:
        done = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", str(path)], capture_output=True, text=True)
    except OSError:
        raise StagingError("git is not available to check that the env file is untracked") from None
    if done.returncode == 0:
        return True
    if done.returncode == 1:
        return False
    if "outside repository" in done.stderr:
        return False
    raise StagingError("git could not tell whether the env file is tracked")


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Whether something accepts connections on host:port. Connects only; never binds."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def git_bash() -> str:
    """Git Bash (provision.sh is a bash script). The `bash` of System32 or WindowsApps would be WSL's, which cannot run docker.exe."""
    git = shutil.which("git")
    if git:
        # git on the PATH is Git/cmd or Git/bin (from PowerShell), or Git/mingw64/bin (from Git Bash)
        for base in list(Path(git).parents)[1:3]:
            for candidate in (base / "bin" / "bash.exe", base / "usr" / "bin" / "bash.exe"):
                if candidate.is_file():
                    return candidate.as_posix()
    return "bash"


def _err(message: str) -> None:
    print(f"staging: {message}", file=sys.stderr)


def _step_failed(step: Step, code: int) -> None:
    why = f"exit {code}"
    if code == 127:
        why += f", {step.argv[0]} not found"
    _err(f"step {step.name} failed ({why})")


# ---------------------------------------------------------------------------------------------------------------- commands

def cmd_init(root: Path, lan_ip: str | None, port_in_use: Callable[..., bool], is_tracked: Callable[[Path], bool],
             runner: Runner) -> int:
    path = steps.env_file(root)
    try:
        lan = steps.validate_lan_ip(lan_ip) if lan_ip is not None else None
    except StagingError as exc:
        _err(str(exc))
        return 2
    if is_tracked(path):
        _err(f"refusing to write {path}: git tracks it (secrets only go to untracked files)")
        return 2
    existing = steps.parse_env(path.read_text(encoding="utf-8")) if path.is_file() else {}
    values, added = steps.init_values(root, existing, lan)
    problems = steps.port_problems(values)
    if not problems:
        # Only new ports are probed: on a second run the kept ports may be held by the running staging stack itself.
        for key in steps.PORT_DEFAULTS:
            if key in added and port_in_use(int(values[key])):
                problems.append(f"port {values[key]} ({key}) is in use on 127.0.0.1; set another value in {path.name} or free it")
        if lan and lan != existing.get("STAGING_LAN_BIND") and port_in_use(int(values["STAGING_HTTPS_PORT"]), lan):
            problems.append(f"{lan}:{values['STAGING_HTTPS_PORT']} (STAGING_HTTPS_PORT on the LAN address) is in use")
    if problems:
        for problem in problems:
            _err(problem)
        return 1
    _write_private(path, steps.render_env(values))
    if run_steps(runner, steps.env_acl_steps(root, key_owner()), stop_on_failure=True) != 0:
        _err(f"{path} holds every staging password: restrict it to your account by hand (icacls) before going on")
        return 1
    kept = "kept the existing values" if existing else "new passwords generated"
    print(f"staging: wrote {path} ({kept})")
    cfg = steps.StagingConfig(values=values, root=root, env_path=path)
    for line in steps.summary(cfg):
        print(f"  {line}")
    # The ssh host's keys (missing ones only): the private halves stay in state/keys/ and are never printed.
    (cfg.state / "keys").mkdir(parents=True, exist_ok=True)
    if run_steps(runner, steps.keygen_steps(root), stop_on_failure=True) != 0:
        return 1
    if run_steps(runner, steps.key_acl_steps(root, key_owner()), stop_on_failure=True) != 0:
        return 1
    print(f"staging: ssh keys in {cfg.state / 'keys'}; add this to ~/.ssh/config (the aliases of --profile staging):")
    print()
    print(steps.ssh_config_block(cfg))
    return 0


def run_steps(runner: Runner, plan: list[Step], stop_on_failure: bool) -> int:
    failed = 0
    for index, step in enumerate(plan, 1):
        print(f"staging: [{index}/{len(plan)}] {step.name}", flush=True)
        try:
            code = runner.run(step)
        except KeyboardInterrupt:
            _err(f"interrupted during step {step.name}; `python -m tools.staging down` removes what was started")
            return 130
        if code != 0:
            _step_failed(step, code)
            failed = 1
            if stop_on_failure:
                return 1
    return failed


_sleep = time.sleep      # the retry clock of export_ca (tests replace both)
_clock = time.monotonic


def export_ca(cfg: steps.StagingConfig, runner: Runner, *, sleep: Callable[[float], None] | None = None,
              clock: Callable[[], float] | None = None, timeout: float = steps.EXPORT_CA_TIMEOUT_S) -> int:
    """Copy Caddy's local root CA to state/caddy-root.crt. Caddy creates it lazily on its first TLS start, so a failed copy is retried
    every EXPORT_CA_INTERVAL_S for up to `timeout` seconds; only the last failure is reported."""
    sleep, clock = sleep or _sleep, clock or _clock
    step = steps.export_ca_step(cfg)
    print(f"staging: {step.name} (Caddy's local root CA, waiting up to {int(timeout)} s)", flush=True)
    deadline = clock() + timeout
    while True:
        try:
            code = runner.run(step)
        except KeyboardInterrupt:
            _err(f"interrupted during step {step.name}")
            return 130
        if code == 0:
            print(f"staging: Caddy's root CA in {steps.ca_file(cfg.root)} (trust it in a browser or on the phone; the sync tools' "
                  "--profile staging read it through sync.prod.ca_file)")
            return 0
        if clock() >= deadline:
            _step_failed(step, code)
            return 1
        sleep(steps.EXPORT_CA_INTERVAL_S)


def _up_after_probe(cfg: steps.StagingConfig, runner: Runner) -> int:
    """Probe the running db, then run the first-provisioning or the release path (see staging_steps.up_tail_steps)."""
    probe = steps.provision_probe_step()
    print(f"staging: {probe.name} (does memes_it have a schema?)", flush=True)
    try:
        code = runner.run(probe)
    except KeyboardInterrupt:
        _err(f"interrupted during step {probe.name}; `python -m tools.staging down` removes what was started")
        return 130
    if code == steps.PROBE_FIRST_PROVISIONING:
        print("staging: no schema yet: first provisioning (provision-apply, migrate, provision-grants)", flush=True)
        first = True
    elif code == 0:
        print("staging: existing database: the release path (migrate, provision-grants; no provision-apply)", flush=True)
        first = False
    else:
        _step_failed(probe, code)
        return 1
    return run_steps(runner, steps.up_tail_steps(cfg, first_provisioning=first), stop_on_failure=True)


def cmd_up(cfg: steps.StagingConfig, runner: Runner) -> int:
    for sub in steps.STATE_SUBDIRS:
        (cfg.state / sub).mkdir(parents=True, exist_ok=True)
    code = run_steps(runner, steps.up_head_steps(cfg), stop_on_failure=True)
    if code == 0:
        code = _up_after_probe(cfg, runner)
    if code == 0:
        code = export_ca(cfg, runner)
    if code == 0:
        print("staging: up")
        for line in steps.summary(cfg):
            print(f"  {line}")
    return code


def _remove_tree(path: Path) -> None:
    def on_error(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    if path.exists():
        shutil.rmtree(path, onerror=on_error)


def cmd_reset(root: Path, runner: Runner, confirm: Callable[[str], str], bash: str) -> int:
    path = steps.env_file(root)
    answer = confirm(f"This removes the staging containers, volumes (Caddy's local CA too), {steps.state_dir(root)} and {path}.\n"
                     f"Type `{steps.CONFIRM_RESET}` to go on: ")
    if answer.strip() != steps.CONFIRM_RESET:
        _err(f"reset refused (type exactly: {steps.CONFIRM_RESET})")
        return 1
    if path.is_file():
        cfg = steps.load_config(path, root=root, check=False, bash=bash)
        if run_steps(runner, steps.down_steps(cfg, volumes=True), stop_on_failure=False) != 0:
            _err("reset stopped before deleting files; fix the failure and run reset again")
            return 1
    else:
        print(f"staging: no {path.name}, so no compose project to take down")
    _remove_tree(steps.state_dir(root))
    path.unlink(missing_ok=True)
    print("staging: reset done; `python -m tools.staging init` starts over")
    return 0


def key_owner() -> str:
    """The account that keeps full control of the private keys on Windows."""
    return os.environ.get("USERNAME") or getpass.getuser()


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def cmd_clone_dev(cfg: steps.StagingConfig, runner: Runner, is_tracked: Callable[[Path], bool],
                  live_env_dir: str | None = None) -> int:
    """Clone the live dev `it` database into the dev clone and write the two env files of --profile staging. The live env files (of
    `live_env_dir`, default <root>/environments) are read into dicts (python-dotenv), never into os.environ; only
    DATABASE_URL_READONLY and BASE_PATH of .env.it are used, and the database names of every live file's two URLs are checked against
    the clone's. The outputs always go to <root>/environments, never next to the live files."""
    from dotenv import dotenv_values

    root = cfg.root
    folder = steps.live_env_dir(root, live_env_dir)
    if live_env_dir is not None and not folder.is_dir():
        raise StagingError(f"--live-env-dir {folder.as_posix()} is not a directory")
    live_path = steps.live_env_file(root, live_env_dir)
    shown = steps.shown_live_file(live_env_dir)
    if not live_path.is_file():
        raise StagingError(f"no {shown}: clone-dev reads the live dev database of it through it")
    target = steps.devclone_database()
    readonly_url, base_path = steps.clone_source(dotenv_values(live_path), target, shown)
    others = {steps.shown_live_file(live_env_dir, env): dotenv_values(folder / f".env.{env}")
              for env in steps.LIVE_ENVIRONMENTS if env != steps.LIVE_ENV and (folder / f".env.{env}").is_file()}
    steps.check_live_names(others, target)
    outputs = (steps.clone_env_file(root), steps.clone_sync_file(root))
    for path in outputs:
        if is_tracked(path):
            raise StagingError(f"refusing to write environments/{path.name}: git tracks it (secrets only go to untracked files)")
    plan = steps.clone_steps(cfg, readonly_url, target)  # refusals (a bad URL) before anything runs
    cfg.state.mkdir(parents=True, exist_ok=True)
    code = run_steps(runner, plan, stop_on_failure=True)
    dump = steps.dump_file(root)
    if code != 0:
        # Best effort: the container's copy of the dump is private data too (the container may not even be running).
        cleanup = steps.clone_cleanup_step()
        try:
            cleaned = runner.run(cleanup) == 0
        except Exception:  # noqa: BLE001 - best effort; the failure above is what the operator must see
            cleaned = False
        where = "removed" if cleaned else f"could not be removed (`docker exec {steps.DEVCLONE_CONTAINER} rm -f " \
                                          f"{steps.DUMP_IN_CONTAINER}` removes it)"
        _err(f"clone-dev failed; the previous clone ({target}), if any, and environments/{outputs[0].name} are unchanged; "
             f"the container's copy of the dump {where}")
        if dump.exists():
            _err(f"{dump} (private data) is kept for diagnosis; delete it when done, or run clone-dev again")
        return code
    dump.unlink(missing_ok=True)
    _write_private(outputs[0], steps.render_clone_env(cfg, target, base_path))
    _write_private(outputs[1], steps.render_clone_sync(cfg))
    if run_steps(runner, steps.clone_acl_steps(root, key_owner()), stop_on_failure=True) != 0:
        _err(f"environments/{outputs[0].name} and environments/{outputs[1].name} hold passwords: restrict them to your account by "
             "hand (icacls) or run clone-dev again")
        return 1
    print(f"staging: dev clone {target} on 127.0.0.1:{cfg.values['STAGING_DEVCLONE_PORT']}; wrote environments/{outputs[0].name} "
          f"and environments/{outputs[1].name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.staging", description="Local staging stack of environment it (A0)")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="write deploy/staging/env/staging.env (keeps existing values)")
    init.add_argument("--lan-ip", help="also publish the HTTPS port on this LAN address of the workstation (for the phone)")
    for name, text in (("up", "build, provision, migrate and start the stack"), ("down", "stop and remove the containers"),
                       ("reset", "down -v and delete the state directory and the env file"), ("status", "addresses and containers"),
                       ("clone-dev", "copy the live dev it database (read-only URL) into the dev clone, write .env.it.staging*"),
                       ("export-ca", "copy Caddy's local root CA to deploy/staging/state/caddy-root.crt (up does it too)")):
        command = sub.add_parser(name, help=text)
        if name == "clone-dev":
            command.add_argument("--live-env-dir", default=None, metavar="DIR",
                                 help="read the live .env.{metal,general,it} from DIR instead of <repo>/environments "
                                      "(from a worktree: <main checkout>/environments); the written files stay in this repo")
    return parser


def main(argv: list[str] | None = None, *, root: Path = steps.ROOT, runner: Runner | None = None,
         port_in_use: Callable[..., bool] = port_in_use, is_tracked: Callable[[Path], bool] = git_tracked,
         confirm: Callable[[str], str] = input) -> int:
    args = build_parser().parse_args(argv)
    bash = git_bash()
    try:
        if args.command == "init":
            return cmd_init(root, args.lan_ip, port_in_use, is_tracked, runner or SubprocessRunner(strip=()))
        if args.command == "reset":
            return cmd_reset(root, runner or SubprocessRunner(strip=steps.example_keys()), confirm, bash)
        cfg = steps.load_config(steps.env_file(root), root=root, bash=bash)
        runner = runner or SubprocessRunner(strip=cfg.values)
        if args.command == "up":
            return cmd_up(cfg, runner)
        if args.command == "down":
            return run_steps(runner, steps.down_steps(cfg), stop_on_failure=False)
        if args.command == "clone-dev":
            return cmd_clone_dev(cfg, runner, is_tracked, args.live_env_dir)
        if args.command == "export-ca":
            return export_ca(cfg, runner)
        for line in steps.summary(cfg):
            print(line)
        return run_steps(runner, steps.status_steps(cfg), stop_on_failure=False)
    except StagingError as exc:
        _err(str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
