"""Read-only network inspection for the Python 3.12 fixture, run with python -I."""
import json
import os
from pathlib import Path
import socket
import stat
import struct


def attributes(data):
    fields = {}
    while data:
        size, key = struct.unpack_from("=HH", data)
        key &= 0x3fff  # strip nested and network-order markers
        if size < 4 or size > len(data) or key in fields:
            raise ValueError("invalid netlink attribute")
        fields[key] = data[4:size]
        data = data[(size + 3) & ~3:]
    return fields


def dump(request, layout, family=0):
    # RTM_GET* only. A partial dump must never look like an empty table.
    header = struct.Struct("=IHHII")
    length = struct.calcsize(layout)
    body = bytes([family]) + bytes(length - 1)
    with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, socket.NETLINK_ROUTE) as s:
        s.settimeout(1)
        s.bind((0, 0))
        s.sendto(header.pack(16 + length, request, 0x301, 1, 0) + body, (0, 0))
        while True:
            packet, _, flags, peer = s.recvmsg(1 << 18)
            if flags & socket.MSG_TRUNC or peer != (0, 0) or not packet:
                raise ValueError("invalid netlink response")
            while packet:
                size, kind, flags, seq, _ = header.unpack_from(packet)
                if not 16 <= size <= len(packet) or seq != 1 or flags & 16:
                    raise ValueError("incomplete netlink response")
                payload = packet[16:size]
                packet = packet[(size + 3) & ~3:]
                if kind == 3:  # NLMSG_DONE
                    if packet or (payload and struct.unpack_from("=i", payload)[0]):
                        raise ValueError("failed netlink dump")
                    return
                if kind != request - 2:
                    raise ValueError("unexpected netlink response")
                yield struct.unpack_from(layout, payload), attributes(payload[length:])


def link(header, attrs):
    _, _, hardware, index, flags, _ = header
    info = attributes(attrs.get(18, b""))  # IFLA_LINKINFO
    data = attributes(info.get(2, b""))
    return dict(name=attrs[3].rstrip(b"\0").decode(), index=index, hardware=hardware,
                flags=flags, kind=info.get(1, b"").rstrip(b"\0").decode(),
                master=10 in attrs, cross_namespace=37 in attrs,
                parameters={str(k): v.hex() for k, v in data.items()})


def addresses(family):
    for (af, prefix, _, _, index), attrs in dump(22, "=BBBBI", family):
        yield dict(family=af, index=index, prefix=prefix,
                   values=[socket.inet_ntop(af, attrs[k]) for k in (1, 2) if k in attrs])


def routes(family):
    for (af, prefix, _, _, table, _, _, kind, _), attrs in dump(26, "=BBBBBBBBI", family):
        yield dict(family=af, table=table, kind=kind, prefix=prefix,
                   destination=socket.inet_ntop(af, attrs[1]) if 1 in attrs else None,
                   index=struct.unpack("=I", attrs[4])[0] if 4 in attrs else None,
                   indirect=bool(attrs.keys() & {5, 9, 18, 21, 22, 30}))


def privileges(pid):
    keys = {"CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb", "NoNewPrivs",
            "Seccomp", "Seccomp_filters"}
    fields = (line.split(":", 1) for line in Path("/proc", pid, "status").read_text().splitlines())
    return {k: int(v, 16 if k.startswith("Cap") else 10) for k, v in fields if k in keys}


def userns_errno():
    # Only the disposable child tries unshare. Never map IDs or alter any interface.
    pid = os.fork()
    if not pid:
        try:
            os.unshare(os.CLONE_NEWUSER)
        except OSError as error:
            os._exit(error.errno)
        except BaseException:
            os._exit(255)
        os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def vsock_errno():
    try:
        with socket.socket(40, socket.SOCK_STREAM):  # Linux AF_VSOCK, no connect
            return 0
    except OSError as error:
        return error.errno


def host_paths():
    found = []
    for path in ("/run/docker.sock", "/var/run/docker.sock", "/run/containerd/containerd.sock",
                 "/run/crio/crio.sock", "/run/podman/podman.sock", "/run/dbus/system_bus_socket",
                 "/dev/net/tun", "/dev/vsock", "/dev/kvm"):
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        found.append(path)
    return found


def snapshot():
    d = {"errors": {}}

    def read(key, fn):
        try:
            d[key] = fn()
        except Exception as error:
            d["errors"][key] = [type(error).__name__, getattr(error, "errno", None)]

    read("release", lambda: os.uname().release)
    read("netns", lambda: os.readlink("/proc/self/ns/net"))
    read("init_netns", lambda: os.readlink("/proc/1/ns/net"))
    read("interfaces", lambda: sorted(n for _, n in socket.if_nameindex()))
    root = Path("/sys/class/net")
    read("sysfs", lambda: sorted(os.listdir(root)))
    read("controls", lambda: [n for n in d["sysfs"] if stat.S_ISREG((root/n).lstat().st_mode)])
    for name in d.get("sysfs", []):
        if name not in d.get("controls", []):
            for field in ("type", "flags", "operstate", "ifindex", "iflink"):
                read(name+"."+field, lambda: (root/name/field).read_text().strip())
    read("proc_dev", lambda: sorted(row.split(":")[0].strip() for row in
                                    Path("/proc/net/dev").read_text().splitlines()[2:]))
    for key, filename in (("ipv4", "route"), ("ipv6", "ipv6_route"), ("fib", "fib_trie")):
        read(key, lambda: Path("/proc/net", filename).read_text().splitlines())
    read("links", lambda: [link(h, a) for h, a in dump(18, "=BBHiII")])
    for family in (socket.AF_INET, socket.AF_INET6):
        suffix = "4" if family == socket.AF_INET else "6"
        read("addresses"+suffix, lambda: list(addresses(family)))
        read("routes"+suffix, lambda: list(routes(family)))
    for pid in ("self", "1"):
        read(pid, lambda: privileges(pid))
    read("named_sockets", lambda: sum(len(line.split()) > 7 for line in
                                     Path("/proc/net/unix").read_text().splitlines()[1:]))
    read("host_paths", host_paths)
    read("vsock_errno", vsock_errno)
    read("userns_errno", userns_errno)
    return d


if __name__ == "__main__":
    print(json.dumps(snapshot()))
