"""Fail-closed, read-only observation of the designated Harbor task before cleanup."""
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time

NETWORK = Path(__file__).resolve().with_name("task-network.yaml")
KERNEL = NETWORK.with_name("linux_probe.py").read_text()
KERNEL_COMMAND = "python3 -I -c " + shlex.quote(KERNEL)


def inspect_main(task):
    # Same project-scoped ps + exact ID check as the Phase 2 production adapter.
    if not re.fullmatch("[0-9a-f]{64}", task):
        raise ValueError("unique task ID required")
    def docker(*args):
        return subprocess.check_output(["docker", *args], text=True,
                                       timeout=10, stderr=subprocess.DEVNULL).strip()
    host = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if os.environ.get("DOCKER_HOST") or not host.startswith("unix:///"):
        raise ValueError("local Docker required")
    record, = json.loads(docker("--host", host, "inspect", "--type", "container", task))
    if record["Id"] != task:
        raise ValueError("container identity mismatch")
    labels = record["Config"]["Labels"]
    config = record["HostConfig"]
    settings = record["NetworkSettings"]
    networks = settings["Networks"]
    # Never store the complete inspection, environment, mount sources or labels.
    return {
        "id": task, "running": record["State"]["Running"],
        "service": labels["com.docker.compose.service"],
        "project": labels["com.docker.compose.project"],
        "network_mode": config["NetworkMode"],
        "networks": sorted(networks),
        # The daemon's shared host sandbox uses the "default" key.
        "private_sandbox": bool(re.fullmatch("[0-9a-f]{64}", settings["SandboxID"])
                                and Path(settings["SandboxKey"]).name in
                                (settings["SandboxID"][:12], settings["SandboxID"])),
        "endpoint_configured": any(endpoint.get(field) for endpoint in networks.values()
            for field in ("IPAddress", "GlobalIPv6Address", "Gateway", "IPv6Gateway", "IPAMConfig")),
        "ipc_mode": config["IpcMode"], "userns_mode": config["UsernsMode"],
        "cap_drop": config["CapDrop"], "cap_add": config["CapAdd"] or [],
        "security_opt": config["SecurityOpt"],
        "extra_devices": any(config[k] for k in ("Devices", "DeviceRequests", "DeviceCgroupRules")),
        "privileged": config["Privileged"], "pid_mode": config["PidMode"],
        "mount_targets": sorted(m["Destination"] for m in record["Mounts"]),
    }


# netdevice name -> (rtnetlink kind, ARPHRD type, sysfs flags).
# A matching name is never sufficient. See Linux include/uapi/linux/if_tunnel.h.
DEVICES = {
    "lo": ("", 772, 0x9),
    "tunl0": ("ipip", 768, 0x80), "sit0": ("sit", 776, 0x80),
    "gre0": ("gre", 778, 0x80), "ip6gre0": ("ip6gre", 823, 0x80),
    "gretap0": ("gretap", 1, 0x1002), "erspan0": ("erspan", 1, 0x1002),
    "ip_vti0": ("vti", 768, 0x80), "ip6_vti0": ("vti6", 769, 0x80),
    "ip6tnl0": ("ip6tnl", 769, 0x80),
}


def device_views(k):
    """Cross-check the raw interface views available even in the earlier diagnostic."""
    names = k["interfaces"]
    if ("lo" not in names or names != sorted(set(names)) or names != k["proc_dev"]
            or k["sysfs"] not in (names, sorted(["bonding_masters", *names]))):
        return False
    indices = set()
    for name in names:
        if name not in DEVICES:
            return False
        _, hardware, flags = DEVICES[name]
        index = int(k[name+".ifindex"])
        if (index < 1 or index in indices or int(k[name+".type"]) != hardware
                or int(k[name+".flags"], 16) != flags
                or k[name+".operstate"] != ("unknown" if name == "lo" else "down")
                or int(k[name+".iflink"]) != (index if name == "lo" else 0)):
            return False
        indices.add(index)
    return True


def unconfigured(kind, params):
    # Require explicit zero parent, endpoints and keys, including IPv6 endpoints.
    width = 16 if kind in ("ip6gre", "ip6tnl", "vti6") else 4
    fields = {1: 4}
    if kind in ("gre", "ip6gre", "gretap", "erspan"):
        fields.update({4: 4, 5: 4, 6: width, 7: width})
        if "18" in params:  # collect metadata
            return False
        optional = (14, 16, 17, 20, 21)
    elif kind in ("vti", "vti6"):
        fields.update({2: 4, 3: 4, 4: width, 5: width})
        optional = (6,)
    else:
        fields.update({2: width, 3: width})
        if "19" in params:
            return False
        optional = (15, 17, 18, 20)
    return (all(params.get(str(i)) == "00"*size for i, size in fields.items())
            and all(int(params[str(i)], 16) == 0 for i in optional if str(i) in params))


def link_views(k):
    if (k["controls"] != sorted(set(k["sysfs"]) - set(k["interfaces"]))
            or sorted(link["name"] for link in k["links"]) != k["interfaces"]):
        return False
    for link in k["links"]:
        name = link["name"]
        kind, hardware, flags = DEVICES[name]
        if (link["kind"] != kind or link["index"] != int(k[name+".ifindex"])
                or link["hardware"] != hardware or link["master"] is not False
                or link["cross_namespace"] is not False):
            return False
        if name == "lo":
            # rtnetlink may also report IFF_RUNNING and IFF_LOWER_UP.
            if link["flags"] & ~0x10040 != flags or link["parameters"] != {}:
                return False
        elif link["flags"] != flags or not unconfigured(kind, link["parameters"]):
            return False
    return True


def local_addresses(k):
    lo = int(k["lo.ifindex"])
    for version, af in (("4", 2), ("6", 10)):
        rows = k["addresses"+version]
        if not isinstance(rows, list) or (af == 2 and not rows):
            return False
        for row in rows:
            if (row["family"] != af or row["index"] != lo or not row["values"]
                    or not isinstance(row["values"], list)
                    or row["prefix"] != (8 if af == 2 else 128)
                    or set(row["values"]) != {"127.0.0.1" if af == 2 else "::1"}):
                return False
    return True


def local_routes(k):
    lo = int(k["lo.ifindex"])
    if (len(k["ipv4"]) != 1 or not k["ipv4"][0].startswith("Iface")
            or not isinstance(k["ipv6"], list) or not isinstance(k["fib"], list)):
        return False
    fib_ips = re.findall(r"(?:\d+\.){3}\d+", " ".join(k["fib"]))
    if "127.0.0.1" not in fib_ips or any(not ipaddress.ip_address(ip).is_loopback for ip in fib_ips):
        return False
    zero = "0"*32
    local6 = False
    for line in k["ipv6"]:
        dst, bits, src, sbits, nexthop, metric, _, _, flags, device = line.split()
        if (device, src, sbits, nexthop) != ("lo", zero, "00", zero):
            return False
        if (dst, bits) == (zero[:-1]+"1", "80"):
            local6 = True
        elif not (dst == zero and bits == "00" and metric == "ffffffff"
                  and int(flags, 16) & 0x201 == 0x200):  # unreachable sentinel, never UP
            return False
    for version, af in (("4", 2), ("6", 10)):
        rows = k["routes"+version]
        if not isinstance(rows, list):
            return False
        destinations = set()
        for row in rows:
            if (row["family"] != af or row["index"] != lo or row["indirect"] is not False
                    or row["table"] != 255):  # RT_TABLE_LOCAL
                return False
            destinations.add((row["destination"], row["prefix"], row["kind"]))
        if af == 2:
            if destinations != {("127.0.0.0", 8, 2), ("127.0.0.1", 32, 2), ("127.255.255.255", 32, 3)}:
                return False
        elif destinations != ({("::1", 128, 2)} if local6 else set()) or local6 != bool(k["addresses6"]):
            return False
    return True


def hardened(config):
    return (config["cap_drop"] == ["ALL"] and config["cap_add"] == [] and
            config["security_opt"] in (["no-new-privileges:true"], ["no-new-privileges=true"],
                                       ["no-new-privileges"]))


def privileges(k):
    for pid in ("1", "self"):
        fields = k[pid]
        if (any(type(value) is not int for value in fields.values())
                or any(fields["Cap"+suffix] != 0 for suffix in ("Eff", "Prm", "Inh", "Amb", "Bnd"))
                or fields["NoNewPrivs"] != 1 or fields["Seccomp"] != 2 or fields["Seccomp_filters"] < 1):
            return False
    return (all(type(k[name]) is int for name in ("userns_errno", "vsock_errno", "named_sockets"))
            and k["userns_errno"] in (1, 13) and k["vsock_errno"] in (1, 13, 97)
            and k["named_sockets"] == 0 and k["host_paths"] == [])


def failures(report):
    """No missing field, failed query or contradiction can certify isolation."""
    reasons = []
    try:
        c, d, k = (report[key] for key in ("compose", "docker", "kernel"))
        if report["errors"] != {} or k["errors"] != {} or not k["release"]:
            reasons.append("incomplete")
        if (c["overlay"] is not True or c["network_mode"] != "none" or c["networks"] != []
                or not c["project"] or c["project"] != d["project"] or not hardened(c)):
            reasons.append("compose")
        if (not re.fullmatch("[0-9a-f]{64}", d["id"]) or d["running"] is not True
                or d["service"] != "main" or d["network_mode"] != "none"
                or d["networks"] != ["none"] or d["endpoint_configured"] is not False
                or d["private_sandbox"] is not True
                or d["privileged"] is not False or d["pid_mode"] != "" or d["userns_mode"] != ""
                or d["ipc_mode"] != "private" or d["mount_targets"] != []
                or d["extra_devices"] is not False or not hardened(d)):
            reasons.append("docker")
        if not re.fullmatch(r"net:\[\d+\]", k["netns"]) or k["netns"] != k["init_netns"]:
            reasons.append("namespace")
        if not privileges(k):
            reasons.append("privileges_or_host_access")
        if not device_views(k) or not link_views(k):
            reasons.append("interfaces")
        if not local_addresses(k):
            reasons.append("addresses")
        if not local_routes(k):
            reasons.append("routes")
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, OverflowError):
        reasons.append("incomplete")
    return sorted(set(reasons))


async def capture(environment, destination):
    """Persist all available observations even if a query fails."""
    report = {"time": time.time(), "errors": {}}
    async def compose(*args):
        result = await environment._run_docker_compose_command(list(args), timeout_sec=10)
        if result.return_code:
            raise RuntimeError("compose command failed")
        return (result.stdout or "").strip()

    async def observe(stage, fn):
        try:
            report[stage] = await fn()
        except Exception as error:
            # Harbor exceptions can contain complete commands and environments.
            report["errors"][stage] = type(error).__name__

    async def resolved():
        model = json.loads(await compose("config", "--format", "json"))
        main = model["services"]["main"]
        files = [p.resolve() for p in environment._docker_compose_paths]
        return {"project": model["name"], "files": [p.name for p in files],
                "overlay": NETWORK in files, "network_mode": main.get("network_mode"),
                "networks": sorted(main.get("networks") or {}),
                "cap_drop": main["cap_drop"], "cap_add": main.get("cap_add", []),
                "security_opt": main["security_opt"]}

    async def inspected():
        task = await compose("ps", "-q", "main")
        return await asyncio.to_thread(inspect_main, task)

    async def output(command):
        result = await environment.exec(command, timeout_sec=8)
        if result.return_code:
            raise RuntimeError("observation command failed")
        return result.stdout or ""

    async def kernel():
        return json.loads(await output(KERNEL_COMMAND))

    await observe("kernel", kernel)
    await observe("docker", inspected)
    await observe("compose", resolved)
    report["failed"] = failures(report)
    with destination.open("x") as fp:
        json.dump(report, fp, indent=2)
        fp.flush()
        os.fsync(fp.fileno())
    return report
