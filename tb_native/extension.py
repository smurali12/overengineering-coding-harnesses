"""Guard hooks for run.Runner. The existing Harbor queue owns every trial."""
import asyncio
import fcntl
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

import audit
import contrasts
import presets
from phase3 import containment
from subscription import AUTH, PROFILE, CLI, require, inspect as account

HERE = Path(__file__).resolve().parent
OUT = HERE/".local/sol-luna"
STOP = HERE/"STOP"
AUDIT = "chatgpt-catalog-v1"
ORIGINAL_MANIFEST = "3fb818a2dd957329840e2740aa3bc0386f079fd94bb59a7e0baf23bbc50ebce4"


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",dir=path.parent,delete=False) as f:
        json.dump(data,f,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def command(*args):
    return subprocess.check_output(args,text=True,timeout=60).strip()


def matrix(r):
    tasks = r.resolve_tasks("parley6")
    queue = r.build_queue(["codex"],tasks,1,matrix=True)
    require(len(queue)==len(set(queue))==72 and len(set(tuple(k.split("__")[1:4]) for k in queue))==12,
            "incorrect schedule")
    return queue


def label(name):
    return "__".join(name.split("__")[1:4])


def docker_clean():
    endpoint = command("docker","context","inspect","--format","{{.Endpoints.docker.Host}}")
    require(not os.environ.get("DOCKER_HOST") and endpoint.startswith("unix:///"), "local Docker required")
    try:
        running = command("docker","ps","-q")
    except subprocess.CalledProcessError:
        raise SystemExit("STOP: Docker Desktop daemon unavailable. No cell launched by this check.") from None
    require(not running,"running containers: inspect before resuming")
    require(not command("docker","ps","-aq","--filter","name=tb-sol-luna-"),"orphaned controller")


def source_key(r, queue, prior=None):
    paths = [*HERE.glob("*.py"),*HERE.glob("capture/*.py"),HERE/"controller.Dockerfile",
             containment.NETWORK, Path(containment.__file__), containment.NETWORK.with_name("linux_probe.py")]
    if prior is not None:
        # Only these two audit files changed. Replay the original key over
        # every other current input and the two archived original sources.
        paths = [prior/(p.name+".before") if p in (HERE/"extension.py",HERE/"capture/matrix.py")
                 else p for p in paths]
    return hashlib.sha256(json.dumps([queue,r.TB_REVISION,sorted(sha(p) for p in paths)]).encode()).hexdigest()


def audit_binding(r, queue):
    folder = OUT/"audits"/AUDIT
    return dict(version=AUDIT, manifest=sha(OUT/"manifest.json"), prior=source_key(r,queue,folder),
                current=source_key(r,queue), catalog=sha(folder/"catalog.json"),
                original_evidence=sha(folder/"original-evidence.json"))


def verify_sources(r, queue, record):
    require(record["queue"]==queue,"schedule mismatch")
    if record["key"]==source_key(r,queue):
        return
    # Explicit one-time binding for the already launched cohort. Never auto-migrate
    # arbitrary edits, replace a mock receipt, or rebuild the approved controller.
    folder = OUT/"audits"/AUDIT
    require(sha(OUT/"manifest.json")==ORIGINAL_MANIFEST and (folder/"binding.json").is_file(),
            "unrecognized code change since execution")
    binding = audit_binding(r,queue)
    require(binding["prior"]==record["key"] and read(folder/"binding.json")==binding,
            "code, schedule or catalog audit binding changed")


def setup(r, queue):
    require(version("harbor")=="0.28.0","Harbor 0.28.0 required")
    repo = r.TASKS_DIR.parent
    require(command("git","-C",repo,"rev-parse","HEAD")==r.TB_REVISION and
            not command("git","-C",repo,"status","--porcelain","--","tasks"),"task revision mismatch")
    docker_clean()
    manifest = OUT/"manifest.json"
    if manifest.exists():
        record = read(manifest)
        verify_sources(r,queue,record)
        require(command("docker","image","inspect","--format","{{.Id}}",record["image"])==record["image"]
                and sha(OUT/"codex")==record["binary"],"controller or executor mismatch")
        return record
    tag = "tb-sol-luna:"+presets.CODEX_VERSION
    subprocess.run(["docker","build","-t",tag,"--build-arg","VERSION="+presets.CODEX_VERSION,"-"],
                   stdin=(HERE/"controller.Dockerfile").open("rb"), check=True)
    image = command("docker","image","inspect","--format","{{.Id}}",tag)
    container = command("docker","create",image)
    try:
        command("docker","cp",container+":/opt/pinned-codex",OUT/"codex")
    finally:
        command("docker","rm",container)
    record = dict(key=source_key(r,queue),queue=queue,image=image,binary=sha(OUT/"codex"))
    save(manifest,record)
    return record


def inspect_proof(name, trial, mode, row, expected=None):
    from isolated import config
    folder = trial/"native-controller"
    report = read(folder/"containment.json")
    require(not containment.failures(report),"missing task isolation proof")
    execution = read(folder/"execution.json")
    _, model, preset, _, _ = audit.parse_cell(name)
    effort = audit.cell_effort(name)
    remote = execution.get("remote") if row["status"]=="limit" else True
    require(execution == dict(mode=mode,cell=name,model=model,effort=effort,preset=preset,
            remote=remote,cleanup=True,config=config(preset, mode=="capture")), "execution proof mismatch")
    if row["status"] == "limit":
        return
    require(row["status"] in ("ok","timeout") and row["reward"] in (0,1),
            "unscored cell: "+row["status"])
    if mode=="capture":
        require(row["tests_total"] and row["tests_passed"] is not None,
                "no independent test summary on mock run")
    proof = read(folder/"wire.json") if mode=="capture" else expected
    observed = dict(model=model,preset=preset,effort=effort,version=row["cli_version"],
                    offered_tools=row["offered_tools"],prompt_sha256=row["prompt_sha256"])
    require(proof and proof["version"]==presets.CODEX_VERSION,"missing or wrong proof version")
    changed = [k for k in observed if proof.get(k)!=observed[k]]
    require(proof==observed, "rollout/serialized treatment mismatch: "+",".join(changed or ["schema"]))
    verify_developer_message(folder, proof)
    return proof


def verify_developer_message(folder, proof):
    """Cross-check session_meta against the root's actual initial developer message."""
    from capture.matrix import text_of, validate_surface
    roots = 0
    for path in (folder/"sessions").glob("**/rollout-*.jsonl"):
        events = audit._lines(str(path))
        meta = next(x["payload"] for x in events if x["type"]=="session_meta")
        if meta.get("parent_thread_id") or meta.get("agent_path"):
            continue
        roots += 1
        messages = [text for x in events if x["type"]=="response_item"
                    and x["payload"].get("role")=="developer"
                    for text in text_of(x["payload"].get("content"))]
        require(messages and hashlib.sha256(messages[0].encode()).hexdigest()==proof["prompt_sha256"],
                "root developer instructions mismatch")
        validate_surface(proof["preset"],messages[0],messages,proof["offered_tools"])
    require(roots==1,"ambiguous root rollout")


def evidence(trial):
    base = trial/"native-controller"
    files = [trial/"result.json",base/"execution.json",
             base/"containment.json",base/"codex.txt",*base.glob("sessions/**/rollout-*.jsonl")]
    if (trial/"verifier/ctrf.json").exists():
        files.append(trial/"verifier/ctrf.json")
    return {str(p.relative_to(trial)):sha(p) for p in files}


def trial_dir(job):
    trials = [p.parent for p in job.glob("*__*/result.json")]
    require(len(trials)==1,"expected one Harbor result, retained "+str(job))
    return trials[0]


class Guard:
    arms = ("full","bare")
    output = OUT
    binary = OUT/"codex"
    policy = AUDIT

    def __init__(self, r, manifest):
        self.r, self.manifest = r, manifest
        self.mode = "capture"
        self.proofs = {}
        self.live_proofs = {}
        self.rows = {}
        self.base = self.output/"science"
        self.checkpoint = self.base/"checkpoints"
        self.until = self.base/"pause.json"

    def environment(self, name):
        env = {k:os.environ[k] for k in ("PATH","HOME","TMPDIR","USER","LANG","PYTHONPATH")
               if k in os.environ}
        return dict(env, HARBOR_TELEMETRY="0", LITELLM_LOCAL_MODEL_COST_MAP="True",
                    PYTHONDONTWRITEBYTECODE="1", TB_MODE=self.mode, TB_CELL=name,
                    TB_IMAGE=self.manifest["image"], TB_EXEC_BIN=str(self.binary),
                    TB_CONTROLLER="tb-sol-luna-"+secrets.token_hex(10))

    def paths(self, base):
        self.r.JOBS, self.r.LOGS, self.r.REPLACED = base/"jobs", base/"logs", base/"jobs_replaced"
        self.r.LOGS.mkdir(parents=True,exist_ok=True)

    async def capture(self, name):
        key = label(name)
        root = self.output/"validation"/key
        pointer = root/"accepted.json"
        if pointer.exists():
            previous = read(pointer)
            base = root/previous["attempt"]
        else:
            base = root/str(time.time_ns())
            self.paths(base)
            with (base/"logs/harbor.log").open("xb") as log:
                proc = await asyncio.create_subprocess_exec(*self.r.harbor_args(name),
                    env=self.environment(name),cwd=HERE,stdout=log,stderr=log)
                code = await proc.wait()
            docker_clean()
            require(code==0,"synthetic Harbor process failed: "+str(base))
        trial = trial_dir(base/"jobs"/name)
        self.verify_removed(trial)
        self.audit_capture(name,base,trial,pointer)

    def audit_capture(self,name,base,trial,pointer):
        key = label(name)
        row = audit.inspect_cell(str(base/"jobs"),name)
        if row["status"]!="ok" or not row.get("tool_calls"):
            # Use only controlled labels here. Never relay arbitrary trial text.
            folder = trial/"native-controller"
            phase = row.get("export_phase") or ("agent_or_verifier" if row.get("exception") else "audit")
            raise RuntimeError(f"mock/verification failed: phase={phase} status={row['status']} "
                f"terminal={row.get('terminal')} tools={row.get('tool_calls')} "
                f"wire={(folder/'wire.json').exists()} sessions={(folder/'sessions').is_dir()} "
                f"tests={row.get('tests_passed')}/{row.get('tests_total')} "
                f"evidence={trial}")
        proof = inspect_proof(name,trial,"capture",row)
        manifest = dict(attempt=base.name,key=self.manifest["key"],evidence=evidence(trial),
                        capture=sha(trial/"native-controller/requests.jsonl"),proof=proof)
        if pointer.exists():
            require(read(pointer)==manifest,"corrupted validation evidence")
        else:
            save(pointer,manifest)
        self.proofs[key] = proof
        print("PASS",key,"tool execution, containment and independent verifier",flush=True)

    @staticmethod
    def verify_removed(trial):
        report = read(trial/"native-controller/containment.json")
        require(not containment.failures(report), "containment failed: "+str(trial))
        cid = report["docker"]["id"]
        require(not command("docker","ps","-aq","--filter","id="+cid), "task container retained")

    async def validate(self):
        # Each effort/model combination exercises both arms on the same task.
        for i, task in enumerate(self.r.TASK_SETS["parley6"]):
            model, effort = self.r.SOL_LUNA[i//3], self.r.EFFORTS[i%3]
            for preset in self.arms:
                require(not STOP.exists(),"STOP present")
                await self.capture(self.r.cell("codex",model,preset,task,effort))
        require(len(self.proofs)==12,"incomplete captures")
        self.paths(self.base)
        self.mode = "science"

    def bind_catalog(self,bundled):
        from capture.matrix import catalog_entries, catalog_proof, prompt_screen
        source = getattr(self,"catalog_path",None) or (OUT/"audits"/AUDIT/"catalog.json" if sha(OUT/"manifest.json")==ORIGINAL_MANIFEST
                  else PROFILE/"models_cache.json")
        catalog = read(source)
        entries = catalog_entries(catalog)
        rendered = prompt_screen(self.r.SOL_LUNA,self.r.EFFORTS,catalog=entries,arms=self.arms)
        proofs = {}
        for model in self.r.SOL_LUNA:
            for effort in self.r.EFFORTS:
                for preset in self.arms:
                    key = "__".join((model,effort,preset))
                    proofs[key] = catalog_proof(model,effort,preset,self.proofs[key],
                                                bundled[model,preset],rendered[model,preset])
        require(len(proofs)==len(self.proofs)==12,"incomplete catalog audit")
        # Preserve just the pinned public model definitions for the second wave.
        if self.arms==("full","bare") and sha(OUT/"manifest.json")!=ORIGINAL_MANIFEST:
            path=OUT/"audits"/AUDIT/"catalog.json"
            snapshot=dict(client_version=catalog["client_version"],models=entries)
            if path.exists():
                require(read(path)==snapshot,"first-wave catalog changed")
            else:
                save(path,snapshot)
        self.live_proofs = proofs

    async def before(self, runner, name):
        require(name not in self.rows, "already completed")
        docker_clean()
        health = await account(self.r.SOL_LUNA,self.r.EFFORTS)
        save(self.base/"usage"/(str(time.time_ns())+".json"),health)
        if health["state"]=="paused":
            until = max(time.time()+60,health["reset"] or time.time()+1800)
            save(self.until,dict(until=until))
            runner.pause["codex"] = until
            return False
        if STOP.exists():
            return False
        from capture.matrix import catalog_entries
        catalog_entries(read(PROFILE/"models_cache.json"))
        require(label(name) in self.live_proofs,"missing authenticated proof")
        self.needles = credential_tokens()
        return True

    def record(self, name, row, trial):
        proof = inspect_proof(name,trial,"science",row,self.live_proofs[label(name)])
        record = dict(cell=name,key=self.manifest["key"],status=row["status"],evidence=evidence(trial),
                      audit=self.policy,proof=proof,capture=self.proofs[label(name)])
        cp = self.checkpoint/(name+".json")
        if cp.exists():
            require(read(cp)==record,"checkpoint mismatch: "+name)
        else:
            save(cp,record)
        self.rows[name] = row
        print(f"Checkpoint {len(self.rows)}/72  {name}  reward={row['reward']}",flush=True)

    def recover(self):
        for name in self.manifest["queue"]:
            job = self.r.JOBS/name
            row = audit.inspect_cell(str(self.r.JOBS),name)
            if row["status"] in self.r.VALID:
                if not (self.checkpoint/(name+".json")).exists():
                    require(not any(self.r._scan(p, credential_tokens()) for p in
                                    (job,self.r.LOGS/(name+".log"))), "credential leak on resume")
                self.record(name,row,trial_dir(job))
            else:
                require(not (self.checkpoint/(name+".json")).exists(), "completed evidence missing")
                if job.exists():
                    require(row["status"]=="limit","unresolved prior attempt: "+str(job))
                    inspect_proof(name,trial_dir(job),"science",row)
        contrasts.report(list(self.rows.values()),self.base)
        print("Verified",len(self.rows),"of 72 scored cells",flush=True)

    def after(self,name,code):
        docker_clean()
        job = self.r.JOBS/name
        needles = self.needles+credential_tokens()
        require(not any(self.r._scan(p,needles) for p in [job,self.r.LOGS/(name+".log")]),
                "credential found in local output")
        row = audit.inspect_cell(str(self.r.JOBS),name)
        trial = trial_dir(job)
        self.verify_removed(trial)
        save(self.base/"attempts"/(str(time.time_ns())+".json"),
             {k:row.get(k) for k in [*contrasts.FIELDS,"diagnostic_reward"] if k not in ("reason","exception")})
        if row["status"]=="limit":
            inspect_proof(name,trial,"science",row)
            save(self.until,dict(until=self.r.codex_pause_until(row)))
        else:
            require(code==0,"Harbor failed: "+str(trial))
            self.record(name,row,trial)
            contrasts.report(list(self.rows.values()),self.base)


def credential_tokens():
    return [v for k,v in read(AUTH)["tokens"].items() if k!="account_id" and isinstance(v,str)]


def dedicated_login():
    require(command(CLI,"--version")=="codex-cli "+presets.CODEX_VERSION, "pinned CLI unavailable")
    require(PROFILE.resolve()==PROFILE and not PROFILE.is_symlink(), "unexpected profile link")
    if AUTH.exists():
        return
    PROFILE.mkdir(parents=True,mode=0o700,exist_ok=True)
    config = PROFILE/"config.toml"
    if not config.exists():
        with config.open("x") as f:
            f.write('cli_auth_credentials_store = "file"\n')
    require(config.read_text().strip()=='cli_auth_credentials_store = "file"',
            "unexpected dedicated profile config")
    env = {k:os.environ[k] for k in ("PATH","HOME","TMPDIR","USER","LANG") if k in os.environ}
    subprocess.run([CLI,"login"],cwd=PROFILE,env=dict(env,CODEX_HOME=str(PROFILE)),check=True)
    AUTH.chmod(0o600)


async def execute(r, args, queue, manifest, bundled, guard=None):
    guard = guard or Guard(r,manifest)
    await guard.validate()
    if (guard.base/"jobs").exists() or guard.arms==presets.CROSSED:
        guard.bind_catalog(bundled)
    guard.recover()
    if args.command=="check" or len(guard.rows)==72:
        return
    dedicated_login()
    snapshot = await account(r.SOL_LUNA,r.EFFORTS)
    if not guard.live_proofs:
        guard.bind_catalog(bundled)
    print("Subscription metadata",snapshot,flush=True)
    # This setting is not exposed by the rate-limit RPC. Never assume false.
    require(sys.stdin.isatty() and input(
        "Check Usage & Billing for this account. Automatic reload and paid overage must be OFF, "
        "and automatic resets disabled. Enter OFF only if verified, otherwise press Return: "
        ).strip()=="OFF", "automatic spending controls unverified")
    args.wait, args.start_max = True, 70
    runner = r.Runner(queue,1,1,False,guard=guard)
    if guard.until.exists():
        runner.pause["codex"] = read(guard.until)["until"]
    await runner.main()
    guard.recover()
    require(not runner.blocked and not runner.gave_up,"queue halted")


def dispatch(r, args):
    os.umask(0o077)
    queue = matrix(r)
    if args.command=="plan":
        for name in queue:
            print(name)
        print("72 unique trials, 36 paired comparisons. No model calls.")
        return
    require(not STOP.exists(),"STOP present")
    OUT.mkdir(parents=True,exist_ok=True)
    with r.LOCK.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        from capture.matrix import prompt_screen
        bundled = prompt_screen(r.SOL_LUNA, r.EFFORTS)
        manifest = setup(r,queue)
        asyncio.run(execute(r,args,queue,manifest,bundled))
