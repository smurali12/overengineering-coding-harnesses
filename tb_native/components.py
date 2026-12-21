"""Two crossed presets on the original tb_native queue, image, guard and verifier."""
import asyncio
import fcntl
import hashlib
import json
import os
from pathlib import Path
from importlib.metadata import version

import audit
import extension as ext
import presets as P
from capture.matrix import FULL_PINS, catalog_entries, prompt_screen, text_of, signature
from subscription import require, PROFILE
from extension import read, save, sha, trial_dir

# Archive paths are for read-only replay. New runs use the same checkout and
# scheduler lock for both waves, with distinct evidence roots.
OLD = Path(os.environ.get("SOL_LUNA_ARCHIVE", ext.OUT)).resolve()
OUT = Path(os.environ.get("COMPONENT_ARCHIVE", ext.HERE/".local/sol-luna-components-v1")).resolve()
CATALOG = OLD/"audits"/ext.AUDIT/"catalog.json"
HISTORY = "aff1c4794d54eb77e8a4e20397a8968f18c146a353dce41bbef02e448f1669b5"
MOCKS = "be4e8b346ed6cf98f0727c4d47fd5f17f6a54cb27e421387425f9e07e3eb210b"
CATALOG_HASH = "f9da3eeef48432b4193a65920bdd491a4048f11e69c6d0fa091cfa01592e97eb"
ARMS = ("full","bare",*P.CROSSED)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def fingerprint(obj):
    return digest(json.dumps(obj,sort_keys=True,separators=(",",":")))


def queue(r):
    original = ext.matrix(r)
    arms = dict(zip(("full","bare"),P.CROSSED))
    cells = [r.cell("codex",model,arms[preset],task,effort)
             for _,model,effort,preset,task in (n.split("__") for n in original)]
    require(len(set(original+cells))==144, "duplicate factorial assignments")
    return cells


def initial(items):
    """Separate base, auxiliary instructions and complete tool schemas before first user item."""
    headers=[]
    for item in items:
        if item.get('role')=='user':
            break
        if item.get('role')=='developer' and item.get("type")=='message':
            headers.extend(text_of(item.get('content')))
    schemas = [i['tools'] for i in items if i['type']=='additional_tools']
    require(len(schemas)==1 and len(headers)>=2, "incomplete instruction/tool set")
    return headers,schemas[0]


def surface(items):
    messages,schemas=initial(items)
    return digest(messages[0]),fingerprint(messages[1:]),fingerprint(schemas)


def cross(values,arm):
    base,aux=P.factors(arm)
    return (values["full" if base else "bare"][0],*values["full" if aux else "bare"][1:])


def root_items(trial):
    roots=[]
    for path in (trial/'native-controller/sessions').rglob('rollout-*.jsonl'):
        events=[json.loads(line) for line in path.read_text().splitlines()]
        meta, = [x['payload'] for x in events if x['type']=='session_meta']
        if not meta.get("parent_thread_id") and not meta.get("agent_path"):
            roots.append([x['payload'] for x in events if x['type']=='response_item'])
    require(len(roots)==1,"expected exactly one root")
    return roots[0]


def task_hash(items):
    users=[i for i in items if i.get('role')=='user']
    require(len(users)>=2,"missing task prompt")
    return fingerprint(text_of(users[1]['content']))


def wire(trial,proof,expected,task):
    path=trial/'native-controller/requests.jsonl'
    bodies=[x["body"] for x in map(json.loads,path.read_text().splitlines())
            if x['path'].split('?')[0].endswith('/responses')]
    require(len(bodies)>=2, "no continuation")
    for body in bodies:
        require(body.get('parallel_tool_calls') is False and body.get("tool_choice")=="auto"
                and not body.get('tools') and not body.get('instructions'),"changed wire protocol")
        require(signature(body,proof["model"],proof["effort"],proof["preset"])==proof,
                "wire proof mismatch")
        require(surface(body["input"])==expected and task_hash(body["input"])==task,
                "wire changed base, developer messages, schemas or task")


def history_pins():
    def group(pattern):
        return digest(''.join(sha(p) for p in sorted(OLD.glob(pattern))))
    return dict(history=group('science/checkpoints/*.json'),
                validation=group('validation/*/accepted.json'),catalog=sha(CATALOG))


def verified_history(r, replication=False):
    """Verify the published archive by default, or a new first wave in this checkout."""
    if not replication:
        require(sha(OLD/'manifest.json')==ext.ORIGINAL_MANIFEST and sha(CATALOG)==CATALOG_HASH,
                "original manifest/catalog changed")
    manifest=read(OLD/'manifest.json')
    require(manifest['queue']==ext.matrix(r),"historical allocation changed")
    checkpoints=OLD/'science/checkpoints'
    roots=sorted(checkpoints.glob('*.json'))
    mocks=sorted((OLD/'validation').glob('*/accepted.json'))
    require(len(roots)==72 and len(mocks)==12,"incomplete first wave")
    pins=history_pins()
    if replication:
        require(OLD==ext.OUT and manifest['key']==ext.source_key(r,manifest['queue']),
                "replication must use this checkout's verified first wave")
    else:
        require(pins==dict(history=HISTORY,validation=MOCKS,catalog=CATALOG_HASH),
                "prior proof set changed")
    catalog_entries(read(CATALOG))
    rows=[]; surfaces={}; tasks={}; receipts={}; revisions={}
    def remember(mode,name,tr):
        items=root_items(tr)
        _,model,effort,arm,task=name.split('__')
        s=surface(items)
        bank=surfaces.setdefault((mode,model),{})
        require(bank.setdefault(arm,s)==s,"variable historical surface")
        require(tasks.setdefault(task,task_hash(items))==task_hash(items),"historical task drift")
        revision=read(tr/'result.json')['task_checksum']
        require(revisions.setdefault(task,revision)==revision,"task checksum drift")
        return s
    for path in mocks:
        ptr=read(path); job,=(path.parent/ptr["attempt"]/'jobs').iterdir()
        tr=trial_dir(job)
        require(ptr['key']==manifest['key'] and ptr['evidence']==ext.evidence(tr)
                and ptr['capture']==sha(tr/'native-controller/requests.jsonl'),"invalid original mock")
        row=audit.inspect_cell(str(job.parent),job.name)
        proof=ext.inspect_proof(job.name,tr,'capture',row)
        require(proof==ptr['proof'] and row['status']=='ok' and row['tool_calls']>0,"invalid original wire")
        wire(tr,proof,remember('capture',job.name,tr),tasks[row['task']])
        receipts[ext.label(job.name)]=proof
    require(len(receipts)==12, "duplicate first-wave captures")
    for name in manifest['queue']:
        job=OLD/'science/jobs'/name
        tr=trial_dir(job)
        cp=read(checkpoints/(name+'.json'))
        row=audit.inspect_cell(str(job.parent),name)
        require(row['status']=='ok' and cp==dict(cell=name,key=manifest['key'],status='ok',
            evidence=ext.evidence(tr),audit=ext.AUDIT,proof=cp['proof'],capture=receipts[ext.label(name)]),
            "invalid parent checkpoint")
        _,model,_,arm,_=name.split('__')
        expected=dict(receipts[ext.label(name)],prompt_sha256=FULL_PINS[model]
                      if arm=='full' else digest(P.BARE_PROMPT.strip()))
        require(cp['proof']==expected,"parent live proof differs from catalog")
        ext.inspect_proof(name,tr,'science',row,expected)
        remember('science',name,tr)
        rows.append(row)
    print("Verified 72 historical cells, 12 mock receipts and six task identities")
    return rows,surfaces,tasks,revisions


def offline(r):
    history=verified_history(r,replication=True)
    # Check actual pinned CLI renders on both catalogs. No API calls, no signed-in CLI home.
    bundled=None
    for catalog in [None,catalog_entries(read(CATALOG))]:
        renders={}
        def collect(m,h,a,items,tmp):
            # Only normalize the isolated renderer home. Docker evidence is compared exactly.
            items=json.loads(json.dumps(items).replace(tmp,"{render_home}"))
            renders.setdefault((m,h),{})[a]=surface(items)
        result=prompt_screen(r.SOL_LUNA,r.EFFORTS,catalog=catalog,arms=ARMS,observe=collect)
        if catalog is None:
            bundled=result
        require(len(renders)==6,"missing model/effort")
        for (model,effort),group in renders.items():
            for a in P.CROSSED:
                require(group[a]==cross(group,a),"uncrossed CLI renderer: "+a)
                mode='capture' if catalog is None else 'science'
                require(group[a][0]==cross(history[1][mode,model],a)[0],"wrong stock or bare instructions")
    print("PASS 48 native renders across 2 catalogs, 2 models, 3 efforts and 4 presets")
    return history,bundled


class ComponentGuard(ext.Guard):
    arms=P.CROSSED
    output=OUT
    binary=OLD/'codex'
    policy="base-aux-v1"
    catalog_path=CATALOG

    def __init__(self,r,manifest,history):
        super().__init__(r,manifest)
        self.old,self.surfaces,self.tasks,self.revisions=history

    def verify_combination(self,name,tr,mode):
        _,model,effort,arm,task=name.split('__')
        require(arm in P.CROSSED and name in self.manifest['queue'],"unassigned or historical cell")
        expected=cross(self.surfaces[mode,model],arm)
        items=root_items(tr)
        require(surface(items)==expected,"changed "+mode+" base, supplementary instructions or tool schemas")
        require(task_hash(items)==self.tasks[task] and
                read(tr/'result.json')['task_checksum']==self.revisions[task],"task revision/prompt mismatch")
        if mode=='capture':
            wire(tr,read(tr/'native-controller/wire.json'),expected,self.tasks[task])

    def audit_capture(self,name,base,trial,pointer):
        self.verify_combination(name,trial,'capture')
        super().audit_capture(name,base,trial,pointer)

    async def before(self,runner,name):
        require(name in self.manifest['queue'] and name.split('__')[3] in P.CROSSED,
                "unassigned or historical cell")
        require(not (self.checkpoint/(name+".json")).exists(),"checkpoint already exists")
        job=self.base/'jobs'/name
        if job.exists():
            row=audit.inspect_cell(str(job.parent),name)
            require(row["status"]=="limit","only a confirmed quota interruption can be retried")
            self.verify_removed(trial_dir(job))
            ext.inspect_proof(name,trial_dir(job),"science",row)
        return await super().before(runner,name)

    def record(self,name,row,trial):
        self.verify_combination(name,trial,"science")
        if not (self.checkpoint/(name+".json")).exists():
            self.verify_removed(trial)
        require(row["tests_total"] and row["tests_passed"] is not None,"missing independent verification")
        super().record(name,row,trial)


def setup(r,cells):
    require(version("harbor")=="0.28.0","wrong Harbor version")
    repo=r.TASKS_DIR.parent
    require(ext.command('git','-C',repo,'rev-parse','HEAD')==r.TB_REVISION and
            not ext.command('git','-C',repo,'status','--porcelain','--','tasks'),"task revision mismatch")
    ext.docker_clean()
    parent=read(OLD/"manifest.json")
    require(sha(OLD/'codex')==parent['binary'] and
            ext.command("docker","image","inspect","--format","{{.Id}}",parent['image'])==parent['image'],
            "original controller/executor unavailable")
    record=dict(key=ext.source_key(r,cells),queue=cells,image=parent['image'],binary=parent['binary'],
                policy=ComponentGuard.policy,**history_pins())
    path=OUT/'manifest.json'
    if path.exists():
        require(read(path)==record,"component release changed")
    else:
        require(not (OUT/'science').exists() and not (OUT/'validation').exists(),"missing component manifest")
        save(path,record)
    return record


def dispatch(r,args):
    cells=queue(r)
    if args.command=="plan":
        print(*cells,sep='\n')
        print("72 new assignments. Reuse 72 historical assignments.")
        return
    require(OLD==ext.OUT and OUT==ext.HERE/".local/sol-luna-components-v1",
            "archive variables are read-only, unset them for independent replication")
    os.umask(0o077)
    OUT.mkdir(exist_ok=True,parents=True)
    with r.LOCK.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        require(not ext.STOP.exists(),"STOP present")
        history,bundled=offline(r)
        manifest=setup(r,cells)
        guard=ComponentGuard(r,manifest,history)
        asyncio.run(ext.execute(r,args,cells,manifest,bundled,guard))
        if len(guard.rows)==72:
            import factorial
            factorial.report(guard.old,list(guard.rows.values()),OLD/'science',guard.base)
