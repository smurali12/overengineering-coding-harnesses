"""Harbor NativeCodex variant. Only the native exec-server runs in the task.

The two loopback endpoints use Docker stdio pipes. No ports, shared volumes,
account tokens, Docker socket or inbound network are exposed to the task.
"""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import tarfile
import tempfile

import toml

from native_agents import NativeCodex, refreshed
from phase3 import containment
from study.harbor_lifecycle import prepare_agent_logs, CREDENTIAL_ISOLATION, HIDDEN_VERIFIER
from subscription import AUTH, auth_check, require
import presets as P

ROOT = Path(__file__).resolve().parent
# A local listener accepts exactly one connection, then hands off to the next
# listener. All endpoints are constants, never supplied by the task.
RELAY = """
import os,socket,select,sys
if sys.argv[1]=='listen':
    listener=socket.create_server(('127.0.0.1',8792))
    print('ready',flush=True)
    s,_=listener.accept()
    listener.close()
    print('connected',flush=True)
else:
    s=socket.create_connection(('127.0.0.1',8791))
while True:
    for fd in select.select([0,s],[],[])[0]:
        if fd==0:
            data=os.read(0,65536)
            if not data: sys.exit(0)
            s.sendall(data)
        else:
            data=s.recv(65536)
            if not data: sys.exit(0)
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
"""
# Python 3.11 (bun task) lacks os.unshare. Execute the identical kernel check.
UNSHARE = """
import os
if not hasattr(os,'unshare'):
    import ctypes
    def probe_unshare(flags):
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.unshare(flags)!=0: raise OSError(ctypes.get_errno(),'unshare')
    os.unshare=probe_unshare
    os.CLONE_NEWUSER=0x10000000
"""


async def docker(*args, data=None, timeout=45, output=None, operation=None):
    p = await asyncio.create_subprocess_exec("docker", *args, stdin=asyncio.subprocess.PIPE,
            stdout=output if output is not None else asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    try:
        result, _ = await asyncio.wait_for(p.communicate(data),timeout)
        require(p.returncode == 0, f"{operation or args[0]} failed (exit {p.returncode})")
        if output is None:
            return result.decode().strip()
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()


async def pipe(src, dest):
    try:
        while data := await src.read(65536):
            dest.write(data)
            await dest.drain()
    finally:
        dest.close()


async def relay(ctrl, task, ready, connected):
    children = []
    async def endpoint(container, side):
        p = await asyncio.create_subprocess_exec("docker","exec","-i",container,
                "python3","-I","-c",RELAY,side,stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        children.append(p)
        return p
    async def session(a):
        b = await endpoint(task,"connect")
        await asyncio.gather(pipe(a.stdout,b.stdin),pipe(b.stdout,a.stdin))
    try:
        async with asyncio.TaskGroup() as group:
            while True:
                a = await endpoint(ctrl,"listen")
                require(await a.stdout.readline()==b"ready\n", "controller listener failed")
                ready.set()
                require(await a.stdout.readline()==b"connected\n","remote executor disconnected")
                connected.set()
                group.create_task(session(a))
    finally:
        for p in children:
            if p.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    p.kill()
        await asyncio.gather(*(p.wait() for p in children))


def config(preset, mock):
    cfg = dict(P.CODEX_COMMON, **P.CODEX[preset]["config"], service_tier="default",
               model_provider="openai", cli_auth_credentials_store="file")
    if mock:
        cfg["openai_base_url"] = "http://127.0.0.1:8793/v1"
    else:
        cfg["forced_login_method"] = "chatgpt"
    return cfg


def restore_login(path):
    auth_check(path)
    old = json.loads(AUTH.read_text())
    new = json.loads(path.read_text())
    require(old["tokens"].get("account_id") and
            old["tokens"]["account_id"] == new["tokens"].get("account_id"), "login mismatch")
    if new != old:
        require(refreshed(new, old) is not None, "unverified credential update")
        os.replace(path, AUTH)


def unpack_sessions(stream, folder):
    """Never extract links, devices, paths outside sessions or archive metadata."""
    stream.seek(0)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp) / "sessions"
        root.mkdir(mode=0o700)
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            for member in archive:
                path = Path(member.name)
                require(path.parts[:1] == ("sessions",) and ".." not in path.parts,
                        "unsafe controller session path")
                target = Path(tmp) / path
                if member.isdir():
                    target.mkdir(mode=0o700, parents=True, exist_ok=True)
                    continue
                require(member.isreg(), "unsafe controller session entry")
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with archive.extractfile(member) as src, target.open("xb") as dest:
                    os.fchmod(dest.fileno(), 0o600)
                    shutil.copyfileobj(src, dest)
                    require(dest.tell() == member.size, "incomplete session export")
        require(not (folder/"sessions").exists(), "session evidence already exists")
        root.rename(folder/"sessions")


async def export_sessions(ctrl, folder):
    # Docker's archive API cannot reliably see /private-home, a running tmpfs.
    # Read only sessions, from inside the controller's mount namespace.
    await docker("exec",ctrl,"mkdir","-p","/private-home/sessions")
    with tempfile.TemporaryFile(dir=folder) as stream:
        await docker("exec",ctrl,"tar","-C","/private-home","-cf","-","sessions",
                     output=stream, operation="controller session export")
        unpack_sessions(stream, folder)


async def export_login(ctrl):
    # Keep secrets off the evidence path, command line and logs. Validate the
    # remote file permissions as well as the local copy and account identity.
    with tempfile.TemporaryDirectory(dir=AUTH.parent) as tmp:
        new = Path(tmp)/"auth.json"
        with new.open("xb") as dest:
            os.fchmod(dest.fileno(), 0o600)
            await docker("exec",ctrl,"python3","-I","-c",
                         "import os,stat,sys,shutil; "
                         "f=os.fdopen(os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW),'rb'); "
                         "s=os.fstat(f.fileno()); "
                         "stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 "
                         "and s.st_uid==os.getuid() or sys.exit(1); "
                         "shutil.copyfileobj(f,sys.stdout.buffer)",
                         "/private-home/auth.json", output=dest, operation="controller login export")
        restore_login(new)


class SeparatedCodex(NativeCodex):
    async def setup(self, environment):
        # Never invoke the stock installer/auth upload in the untrusted environment.
        await prepare_agent_logs(environment, self.environment_logs_dir)
        self.evidence = self.logs_dir.parent / "native-controller"
        self.evidence.mkdir(mode=0o700)
        cmd = containment.KERNEL_COMMAND
        try:
            containment.KERNEL_COMMAND = "python3 -I -c "+shlex.quote(UNSHARE+containment.KERNEL)
            report = await containment.capture(environment,self.evidence/"containment.json")
        finally:
            containment.KERNEL_COMMAND = cmd
        require(not report["failed"], "task containment failed")
        self.task = report["docker"]["id"]
        check = await environment.exec(CREDENTIAL_ISOLATION+" && "+HIDDEN_VERIFIER+
                " && test ! -d /tests && test ! -e /private-home && test ! -e /tmp/native-location-proof"
                " && test \"$PWD\" = /app", timeout_sec=10)
        require(check.return_code == 0, "task credential or verifier isolation failed")
        self.mock = os.environ["TB_MODE"] == "capture"
        require(os.environ["TB_MODE"] in ("capture","science"),"missing experiment mode")
        self.ctrl = os.environ["TB_CONTROLLER"]
        self.marker = secrets.token_hex(24)
        if self.mock:
            await docker("exec","-i",self.task,"sh","-c","cat >/tmp/native-location-proof",
                         data=self.marker.encode())
        # Official Linux CLI extracted from the very same image as the controller.
        await docker("cp",os.environ["TB_EXEC_BIN"],self.task+":/tmp/native-codex")
        require(await docker("exec",self.task,"/tmp/native-codex","--version") ==
                "codex-cli "+P.CODEX_VERSION, "wrong task CLI")
        await docker("exec","-d",self.task,"/tmp/native-codex","exec-server",
                     "--listen","ws://127.0.0.1:8791")
        await docker("exec",self.task,"python3","-I","-c",
                     "import socket,time\nfor i in range(80):\n try: socket.create_connection(('127.0.0.1',8791)).close(); break\n except OSError: time.sleep(.1)\nelse: raise SystemExit(1)")

    def populate_context_post_run(self, context):
        if not hasattr(self, "evidence"):
            return
        original = self.logs_dir
        try:
            self.logs_dir = self.evidence
            super().populate_context_post_run(context)
        finally:
            self.logs_dir = original

    async def run(self, instruction, environment, context):
        ctrl, folder = self.ctrl, self.evidence
        model, effort = self._resolved_model_name(), self.options.reasoning_effort
        spec = config(self.preset,self.mock)
        ready, connected = asyncio.Event(), asyncio.Event()
        link = process = None
        copied = False
        try:
            await docker("run","--name",ctrl,"-d","--cap-drop=ALL","--security-opt=no-new-privileges",
                         "--network","none" if self.mock else "bridge","--no-healthcheck",
                         "--tmpfs","/private-home:rw,mode=0700","-e","CODEX_HOME=/private-home",
                         "-e","CODEX_EXEC_SERVER_URL=ws://127.0.0.1:8792",os.environ["TB_IMAGE"])
            await docker("exec","-i",ctrl,"sh","-c","umask 077; cat >/private-home/config.toml",
                         data=toml.dumps(spec).encode())
            if not P.factors(self.preset)[0]:
                await docker("exec","-i",ctrl,"sh","-c","mkdir /tmp/native-bare && cat >"+P.CODEX_PROMPT_PATH,
                             data=P.BARE_PROMPT.encode())
            if self.mock:
                await docker("cp",str(ROOT/"capture/mock_server.py"),ctrl+":/tmp/server.py")
                await docker("exec","-d",ctrl,"python3","/tmp/server.py","8793","/tmp/wire",
                             "--tool-call","--task-marker")
            else:
                auth_check(AUTH)
                await docker("exec","-i",ctrl,"sh","-c","umask 077; cat >/private-home/auth.json",
                             data=AUTH.read_bytes())
                copied = True
            link = asyncio.create_task(relay(ctrl,self.task,ready,connected))
            await asyncio.wait_for(ready.wait(),15)
            args = ["docker","exec","-i"]
            if self.mock:
                args += ["-e","CODEX_API_KEY=sk-mock-not-a-key"]
            # Keep the CLI in its own process group so deadline cleanup cannot
            # terminate the controller or erase its tmpfs before log export.
            launch = ("import os,sys; "
                      "os.getpgrp()==os.getpid() or os.setpgid(0,0); "
                      "open('/tmp/cli-pgid','w').write(str(os.getpid())); "
                      "os.execvp('codex',sys.argv[1:])")
            args += [ctrl,"python3","-I","-c",launch,"codex","exec","--dangerously-bypass-approvals-and-sandbox",
                     "--skip-git-repo-check","--model",model,"--json","--enable","unified_exec",
                     *shlex.split(self.build_cli_flags()),"--","-"]
            with (folder/"codex.txt").open("xb") as log:
                process = await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,
                                                              stdout=log,stderr=log)
                await process.communicate(instruction.encode())
            require(connected.is_set() and not link.done(), "remote executor unavailable")
            if self.mock:
                from capture.matrix import check_capture
                await docker("cp",ctrl+":/tmp/wire",str(folder/"requests.jsonl"))
                sig = check_capture(folder/"requests.jsonl",os.environ["TB_CELL"],self.marker)
                (folder/"wire.json").write_text(json.dumps(sig))
            require(process.returncode == 0,"Codex failed, see private log")
        finally:
            if process and process.returncode is None:
                with contextlib.suppress(RuntimeError, TimeoutError):
                    await docker("exec",ctrl,"python3","-I","-c",
                                 "import os,signal; pg=int(open('/tmp/cli-pgid').read()); "
                                 "pg>1 and os.killpg(pg,signal.SIGTERM)",timeout=4)
                    await asyncio.wait_for(process.wait(),4)
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            if link:
                link.cancel()
                await asyncio.gather(link,return_exceptions=True)
            try:
                try:
                    if copied:
                        await export_login(ctrl)
                finally:
                    await export_sessions(ctrl, folder)
            finally:
                await docker("rm","-f",ctrl)
            (folder/"execution.json").write_text(json.dumps(dict(
                mode=os.environ["TB_MODE"],cell=os.environ["TB_CELL"],model=model,effort=effort,
                preset=self.preset,remote=connected.is_set(),config=spec,cleanup=True)))
