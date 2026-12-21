"""Validate Codex Responses requests from the isolated Harbor mock runs."""
import hashlib
import json
from capture.validate import nested_tools, text_of
import presets as P
from subscription import require


def signature(body, model, effort, preset):
    require(body.get("model") == model and (body.get("reasoning") or {}).get("effort") == effort,
            "wire model or effort mismatch")
    require(body.get("service_tier") in (None, "default"), "unexpected service tier")
    dev, tools = [], list(nested_tools(body.get("tools")))
    for item in body["input"]:
        if item.get("role") == "developer":
            dev.extend(text_of(item.get("content")))
        if item.get("type") == "additional_tools":
            tools.extend(nested_tools(item["tools"]))
    base = body.get("instructions") or (dev[0] if dev else "")
    names = {t.split(".")[-1] for t in tools}
    require(names.intersection({"exec","shell","exec_command","local_shell"}) and
            not names.intersection({"web_search","web_search_preview"}), "unexpected tools")
    stock, aux = P.factors(preset)
    if not stock:
        require(base.strip() == P.BARE_PROMPT.strip(), "bare prompt mismatch")
    else:
        require(len(base) >= 2000, "stock instructions missing")
    if not aux:
        require(not any(t.startswith("collaboration.") for t in tools)
                and not names.intersection({"spawn_agent","update_plan","create_goal"})
                and not any(x.startswith(("<skills_instructions>","<multi_agent")) for x in dev),
                "stock feature in bare")
    else:
        require(any(t.startswith("collaboration.") for t in tools),"missing auxiliary tools")
    return dict(model=model, effort=effort, preset=preset, version=P.CODEX_VERSION,
                prompt_sha256=hashlib.sha256(base.encode()).hexdigest(),
                offered_tools=sorted(tools))


def check_capture(path, name, marker):
    from audit import parse_cell, cell_effort
    _, model, preset, _, _ = parse_cell(name)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    bodies = [r["body"] for r in rows if r["path"].split("?")[0].endswith("/responses")]
    require(len(bodies) >= 2, "no tool continuation")
    sig = signature(bodies[0], model, cell_effort(name), preset)
    messages = [s for item in bodies[0]["input"] if item.get("role")=="developer"
                for s in text_of(item.get("content"))]
    validate_surface(preset,bodies[0].get("instructions") or messages[0],messages,sig["offered_tools"])
    for body in bodies[1:]:
        if preset in P.CROSSED:
            require(signature(body,model,cell_effort(name),preset)==sig, "changed continuation surface")
        require(body.get("model")==model and body.get("reasoning",{}).get("effort")==sig["effort"]
                and body.get("service_tier") in (None,"default"), "continuation mismatch")
    require(any(marker in str(x.get("output")) for b in bodies[1:] for x in b["input"]
                if x.get("type","").endswith("_output")), "command did not execute in isolated task")
    return sig


def prompt_screen(models, efforts, catalog=None, arms=("full","bare"), observe=None):
    """Exercise the real version-pinned renderer, isolated from every auth profile."""
    import os
    import subprocess
    import tempfile
    import toml
    from pathlib import Path
    from subscription import CLI
    from isolated import config
    reference = {}
    for model in models:
        for effort in efforts:
            for preset in arms:
                with tempfile.TemporaryDirectory() as tmp:
                    d = Path(tmp)
                    cfg = config(preset,False)
                    if catalog is not None:
                        # Offline renderer only. Never copy the account cache envelope,
                        # change the controller config, or provide login credentials.
                        cfg["model_catalog_json"] = str(d/"catalog.json")
                        (d/"catalog.json").write_text(json.dumps({"models":catalog}))
                    if not P.factors(preset)[0]:
                        cfg["model_instructions_file"] = str(d/"bare.md")
                        (d/"bare.md").write_text(P.BARE_PROMPT)
                    (d/"config.toml").write_text(toml.dumps(cfg))
                    def render(*args):
                        raw = subprocess.check_output([CLI,*args,"--enable","unified_exec",
                            "-c","model="+json.dumps(model),"-c","model_reasoning_effort="+effort],
                            cwd=tmp,env=dict(PATH=os.environ["PATH"],HOME=tmp,CODEX_HOME=tmp),
                            timeout=30,text=True)
                        return json.loads(raw)
                    x = render("app-server","--strict-config","--print-startup-config")
                    require(x["appServerVersion"]==P.CODEX_VERSION and
                            x["configRequirements"]["requirements"]["allowedLoginMethods"]==["chatgpt"],
                            "wrong version or login method")
                    items = render("debug","prompt-input","test")
                    messages = [s for item in items if item.get("type")=="message" and
                                item.get("role")=="developer" for s in text_of(item.get("content"))]
                    tools = sorted(t for item in items if item["type"]=="additional_tools"
                                   for t in nested_tools(item.get("tools")))
                    validate_surface(preset, messages[0],messages,tools)
                    if observe:
                        observe(model, effort, preset, items, tmp)
                    pair = (messages[0],tools)
                    require(reference.setdefault((model,preset),pair)==pair,
                            "reasoning effort changed base instructions or tools")
                    print(model,effort,preset,len(messages[0]),"characters",len(tools),"tools")
    return reference


# The dedicated subscription profile refreshed this catalog before the first
# science trial. These are the SHA-256s of its instructions_template fields.
FULL_PINS = {
    "gpt-6.2-sol": "743a24a96365da64cba233f819d0490627b3eb26d2148257c0ff261ef496b809",
    "gpt-6-luna": "f1891928e62696ece33727a32751a9cfc3e3f7fe07b75dc988ab105eb938e1ee",
}


def catalog_entries(cache):
    require(cache.get("client_version")==P.CODEX_VERSION=="0.179.0", "catalog version mismatch")
    models = [m for m in cache["models"] if m["slug"] in FULL_PINS]
    require(sorted(m["slug"] for m in models)==sorted(FULL_PINS), "missing or duplicate catalog model")
    for m in models:
        text = m["model_messages"]["instructions_template"]
        require(hashlib.sha256(text.encode()).hexdigest()==FULL_PINS[m["slug"]],
                "stock ChatGPT instructions changed: "+m["slug"])
    return models


def catalog_proof(model, effort, preset, capture, bundled, authenticated):
    """Check both renderers against independent inputs, never a science rollout."""
    def rendered(pair):
        base, tools = pair
        return dict(model=model, effort=effort, preset=preset, version=P.CODEX_VERSION,
                    offered_tools=tools, prompt_sha256=hashlib.sha256(base.encode()).hexdigest())
    require(capture==rendered(bundled), "mock wire differs from bundled renderer")
    expected = rendered(authenticated)
    digest = FULL_PINS[model] if P.factors(preset)[0] else capture["prompt_sha256"]
    require(expected==dict(capture, prompt_sha256=digest),
            "ChatGPT renderer differs from pinned instructions or validated tool set")
    return expected


def validate_surface(preset,base,messages,tools):
    require(any(x.startswith("<permissions instructions>") for x in messages)
            and "functions.exec" in tools and "functions.wait" in tools, "missing execution surface")
    agents = any(t.startswith("collaboration.") for t in tools)
    skills = any(x.startswith("<skills_instructions>") for x in messages)
    stock, aux = P.factors(preset)
    require(len(base)>2000 if stock else base.strip()==P.BARE_PROMPT.strip(), "base mismatch")
    require(agents==skills==aux, "auxiliary feature mismatch")
