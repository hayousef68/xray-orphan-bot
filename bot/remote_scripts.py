"""Remote scripts executed on the target server over SSH.

Both scripts are self-contained (Python 3 standard library only) and print a
single JSON document to stdout. They are sent to the server through
``base64 -d | python3 -`` so no shell quoting is involved anywhere.

SCAN_SCRIPT is strictly read-only: it inspects /proc, systemd state and the
Rebecca panel database (SELECT only).
CLEAN_SCRIPT performs the confirmed cleanup of ONE orphan unit.
"""

SCAN_SCRIPT = r'''
import json, os, re, socket, subprocess, sys, time


def read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except Exception:
        return b""


def read_text(path):
    return read_bytes(path).decode("utf-8", "replace")


def proc_cmdline(pid):
    raw = read_bytes("/proc/%s/cmdline" % pid)
    if not raw:
        return []
    return [x.decode("utf-8", "replace") for x in raw.split(b"\0") if x]


def proc_exe(pid):
    try:
        return os.readlink("/proc/%s/exe" % pid)
    except Exception:
        return ""


def proc_ppid(pid):
    try:
        st = read_text("/proc/%s/stat" % pid)
        rest = st[st.rfind(")") + 2:].split()
        return int(rest[1])
    except Exception:
        return 0


def proc_cgroup_unit(pid):
    for line in read_text("/proc/%s/cgroup" % pid).splitlines():
        m = re.search(r"/([^/]+\.service)$", line.strip())
        if m:
            return m.group(1)
    return ""


def proc_environ(pid):
    env = {}
    for item in read_bytes("/proc/%s/environ" % pid).split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            env[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return env


def all_pids():
    out = []
    try:
        for name in os.listdir("/proc"):
            if name.isdigit():
                out.append(int(name))
    except Exception:
        pass
    return out


def parse_net_tcp(path, v6):
    res = {}
    for line in read_text(path).splitlines()[1:]:
        parts = line.split()
        if len(parts) < 10:
            continue
        try:
            hexip, hexport = parts[1].split(":")
            port = int(hexport, 16)
            raw = bytes.fromhex(hexip)
            if not v6:
                ip = socket.inet_ntop(socket.AF_INET, raw[::-1])
            else:
                words = [raw[i:i + 4][::-1] for i in range(0, 16, 4)]
                ip = socket.inet_ntop(socket.AF_INET6, b"".join(words))
            res[parts[9]] = (ip, port, parts[3])
        except Exception:
            continue
    return res


def pid_sockets(pid):
    inodes = set()
    try:
        fds = os.listdir("/proc/%d/fd" % pid)
    except Exception:
        return inodes
    for fd in fds:
        try:
            target = os.readlink("/proc/%d/fd/%s" % (pid, fd))
        except Exception:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inodes.add(target[8:-1])
    return inodes


def is_loopback(ip):
    return ip.startswith("127.") or ip in ("::1", "::ffff:127.0.0.1")


def systemctl_show(unit, props):
    cmd = ["systemctl", "show", unit, "--no-pager"]
    for p in props:
        cmd += ["-p", p]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        out = {}
        for line in r.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
        return out
    except Exception as exc:
        return {"error": str(exc)}


def unit_env_from_file(fragment):
    env = {}
    text = read_text(fragment) if fragment else ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Environment="):
            val = line[len("Environment="):].strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            for item in val.split():
                if "=" in item:
                    k, v = item.split("=", 1)
                    env[k.strip()] = v.strip()
    return env


def summarize_config(data_dir):
    out = {"path": os.path.join(data_dir, "xray-config-cache.json"),
           "exists": False, "applied_revision": None, "peer_ip": None, "inbounds": []}
    raw = read_text(out["path"])
    if not raw.strip():
        return out
    try:
        doc = json.loads(raw)
    except Exception:
        return out
    if not isinstance(doc, dict):
        return out
    out["exists"] = True
    out["applied_revision"] = doc.get("applied_revision")
    out["peer_ip"] = doc.get("peer_ip")
    cfg = doc.get("config")
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except Exception:
            cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    for inb in cfg.get("inbounds") or []:
        if not isinstance(inb, dict):
            continue
        stream = inb.get("streamSettings") or {}
        settings = inb.get("settings") or {}
        clients = settings.get("clients") if isinstance(settings, dict) else None
        network = stream.get("network") or stream.get("method") or ""
        if not network and stream.get("xhttpSettings"):
            network = "xhttp"
        security = stream.get("security") or ""
        if not security:
            if stream.get("realitySettings"):
                security = "reality"
            elif stream.get("tlsSettings"):
                security = "tls"
        out["inbounds"].append({
            "tag": inb.get("tag"),
            "port": inb.get("port"),
            "protocol": inb.get("protocol"),
            "network": network,
            "security": security,
            "clients": len(clients) if isinstance(clients, list) else 0,
        })
    return out


def load_panel():
    res = {"available": False, "source": None, "error": None, "nodes": []}
    env = {}
    for cand in ("/opt/rebecca/.env", "/opt/rebecca-bot/.env"):
        text = read_text(cand)
        if "MYSQL_DATABASE" in text or "SQLALCHEMY_DATABASE_URL" in text:
            res["source"] = cand
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
            break
    if not res["source"]:
        res["error"] = "panel env file not found (/opt/rebecca/.env)"
        return res
    db = env.get("MYSQL_DATABASE", "")
    user = env.get("MYSQL_USER", "")
    pw = env.get("MYSQL_PASSWORD", "")
    url = env.get("SQLALCHEMY_DATABASE_URL", "")
    m = re.match(r"mysql[^:]*://([^:]+):([^@]*)@([^:/]+)(?::(\d+))?/([^?]+)", url or "")
    if m:
        user = user or m.group(1)
        pw = pw or m.group(2)
        db = db or m.group(5)
    if not db or not user:
        res["error"] = "database credentials not found in panel env"
        return res
    sql = ("SELECT id,name,address,port,status,agent_status,xray_status,"
           "desired_revision,applied_revision,last_seen_at,created_at FROM nodes ORDER BY id")
    child_env = dict(os.environ)
    child_env["MYSQL_PWD"] = pw
    try:
        r = subprocess.run(["mysql", "-N", "-B", "-u", user, db, "-e", sql],
                           capture_output=True, text=True, timeout=20, env=child_env)
    except FileNotFoundError:
        res["error"] = "mysql client is not installed on the server"
        return res
    except Exception as exc:
        res["error"] = "mysql query failed: %s" % exc
        return res
    if r.returncode != 0:
        tail = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "unknown error"
        res["error"] = "mysql error: %s" % tail[:200]
        return res
    nodes = []
    for line in r.stdout.splitlines():
        cols = line.split("\t")
        if len(cols) < 11:
            continue

        def nz(x):
            return None if x == "NULL" else x

        try:
            nid = int(cols[0])
        except Exception:
            continue
        nodes.append({
            "id": nid, "name": cols[1], "address": cols[2],
            "port": int(cols[3]) if cols[3].isdigit() else None,
            "status": cols[4], "agent_status": cols[5], "xray_status": cols[6],
            "desired_revision": cols[7], "applied_revision": cols[8],
            "last_seen_at": nz(cols[9]), "created_at": nz(cols[10]),
        })
    res["available"] = True
    res["nodes"] = nodes
    return res


def local_ips():
    ips = set()
    try:
        r = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5)
        for tok in r.stdout.split():
            ips.add(tok.split("%")[0])
    except Exception:
        pass
    try:
        ips.add(socket.gethostbyname(socket.gethostname()))
    except Exception:
        pass
    return ips


def main():
    tcp = parse_net_tcp("/proc/net/tcp", False)
    tcp.update(parse_net_tcp("/proc/net/tcp6", True))
    pids = all_pids()
    units = {}
    xray_procs = []
    node_procs = []
    for pid in pids:
        args = proc_cmdline(pid)
        if not args:
            continue
        exe = proc_exe(pid)
        base_cmd = os.path.basename(args[0])
        base_exe = os.path.basename(exe) if exe else ""
        unit = proc_cgroup_unit(pid)
        if base_cmd == "xray" or base_exe == "xray":
            socks = pid_sockets(pid)
            listens = []
            established = 0
            for ino in socks:
                info = tcp.get(ino)
                if not info:
                    continue
                ip, port, state = info
                if state == "0A":
                    listens.append({"ip": ip, "port": port})
                elif state == "01":
                    established += 1
            xray_procs.append({"pid": pid, "ppid": proc_ppid(pid), "unit": unit,
                               "exe": exe, "args": args, "listens": listens,
                               "established": established})
            units.setdefault(unit, {"xray": [], "node": []})["xray"].append(pid)
        elif base_cmd == "rebecca-node" or base_exe == "rebecca-node":
            socks = pid_sockets(pid)
            listens = set()
            established = 0
            for ino in socks:
                info = tcp.get(ino)
                if not info:
                    continue
                ip, port, state = info
                if state == "0A" and not is_loopback(ip):
                    listens.add(port)
                elif state == "01":
                    established += 1
            node_procs.append({"pid": pid, "ppid": proc_ppid(pid), "unit": unit,
                               "exe": exe, "args": args,
                               "listen_ports": sorted(listens), "established": established})
            units.setdefault(unit, {"xray": [], "node": []})["node"].append(pid)

    panel = load_panel()
    ips = local_ips()
    hostname = socket.gethostname()
    instances = []
    for unit, members in units.items():
        if not members["xray"]:
            continue
        xpid = members["xray"][0]
        xproc = next(p for p in xray_procs if p["pid"] == xpid)
        xprocs = [p for p in xray_procs if p["unit"] == unit]
        nprocs = [p for p in node_procs if p["unit"] == unit]
        # If cgroup did not give a unit, fall back to parent process detection.
        if not unit:
            parent = next((p for p in node_procs if p["pid"] == xproc["ppid"]), None)
            if parent:
                unit = "manual"
                nprocs = [parent]
        show = systemctl_show(unit, ["ActiveState", "SubState", "UnitFileState",
                                     "FragmentPath", "MainPID", "LoadState"]) if unit != "manual" else {}
        fragment = show.get("FragmentPath") or ""
        env = {}
        if nprocs:
            env.update(proc_environ(nprocs[0]["pid"]))
        if not env.get("REBECCA_NODE_DATA_DIR") and fragment:
            env.update({k: v for k, v in unit_env_from_file(fragment).items() if k not in env})
        app_name = env.get("REBECCA_NODE_APP_NAME") or (unit[:-8] if unit.endswith(".service") else unit)
        data_dir = env.get("REBECCA_NODE_DATA_DIR") or env.get("REBECCA_DATA_DIR") or ("/var/lib/%s" % app_name)
        app_dir = env.get("REBECCA_NODE_APP_DIR") or ("/opt/%s" % app_name)
        cfg = summarize_config(data_dir)
        public_ports = sorted({l["port"] for p in xprocs for l in p["listens"] if not is_loopback(l["ip"])})
        loop_ports = sorted({l["port"] for p in xprocs for l in p["listens"] if is_loopback(l["ip"])})
        xray_bin = xproc["exe"] or xproc["args"][0]
        version = ""
        try:
            r = subprocess.run([xray_bin, "version"], capture_output=True, text=True, timeout=6)
            version = (r.stdout or r.stderr).strip().splitlines()[0][:120]
        except Exception:
            pass
        agent_pids = [p["pid"] for p in nprocs]
        control_ports = sorted({p for pr in nprocs for p in pr["listen_ports"]})
        agent_established = sum(pr["established"] for pr in nprocs)
        agent_bin = nprocs[0]["exe"] if nprocs else ""
        # Panel node mapping: control port + local address, then control port alone.
        node = None
        cands = [n for n in panel["nodes"] if n.get("port") in control_ports and (n.get("address") in ips or n.get("address") == cfg.get("peer_ip"))]
        if not cands:
            cands = [n for n in panel["nodes"] if n.get("port") in control_ports]
        if len(cands) == 1:
            node = cands[0]
        elif len(cands) > 1:
            live = [n for n in cands if n.get("status") != "deleted"]
            node = live[0] if len(live) == 1 else cands[0]
        # Leftover binaries in /usr/local/bin that belong to this node.
        bin_links = []
        sizes = set()
        for b in (xray_bin, agent_bin):
            try:
                if b and os.path.isfile(b):
                    sizes.add(os.path.getsize(b))
            except Exception:
                pass
        for name in {app_name, unit[:-8] if unit.endswith(".service") else unit}:
            if not name:
                continue
            link = "/usr/local/bin/%s" % name
            if not os.path.lexists(link):
                continue
            real = os.path.realpath(link)
            if real.startswith(app_dir + "/") or real.startswith(data_dir + "/"):
                bin_links.append(link)
            elif os.path.isfile(link) and os.path.getsize(link) in sizes:
                bin_links.append(link)
        instances.append({
            "unit": unit,
            "active_state": show.get("ActiveState", "unknown"),
            "sub_state": show.get("SubState", ""),
            "unit_file_state": show.get("UnitFileState", ""),
            "fragment_path": fragment or ("/etc/systemd/system/%s" % unit if unit.endswith(".service") else ""),
            "app_name": app_name,
            "app_dir": app_dir,
            "data_dir": data_dir,
            "xray_pids": sorted(p["pid"] for p in xprocs),
            "xray_pid": xpid,
            "xray_bin": xray_bin,
            "xray_version": version,
            "agent_pids": agent_pids,
            "agent_bin": agent_bin,
            "control_ports": control_ports,
            "agent_established": agent_established,
            "public_ports": public_ports,
            "loopback_ports": loop_ports,
            "established": sum(p["established"] for p in xprocs),
            "applied_revision": cfg.get("applied_revision"),
            "peer_ip": cfg.get("peer_ip"),
            "config_cache_exists": cfg.get("exists"),
            "inbounds": cfg.get("inbounds"),
            "panel_node": node,
            "bin_links": bin_links,
        })
    instances.sort(key=lambda i: i["unit"])
    out = {
        "ok": True,
        "hostname": hostname,
        "time": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "local_ips": sorted(ips),
        "panel": {"available": panel["available"], "source": panel["source"],
                  "error": panel["error"], "node_count": len(panel["nodes"])},
        "instances": instances,
    }
    print("===JSON===")
    print(json.dumps(out, ensure_ascii=False))


main()
'''


CLEAN_SCRIPT = r'''
import json, os, re, shutil, subprocess, sys, tarfile, time

SPEC = json.loads(__SPEC__)
steps = []


def step(name, ok, detail=""):
    steps.append({"step": name, "ok": bool(ok), "detail": str(detail)[:400]})
    return ok


def finish(ok, error=None, backup=None, backup_size=0):
    print("===JSON===")
    print(json.dumps({"ok": bool(ok), "error": error, "steps": steps,
                      "backup": backup, "backup_size": backup_size}, ensure_ascii=False))
    sys.exit(0)


def run(cmd, timeout=120, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except Exception:
        return ""


def parse_listen_owners():
    """Return {port: set(inodes)} and {inode: set(pids)} for TCP listeners."""
    import socket
    port_inodes = {}
    for path, v6 in (("/proc/net/tcp", False), ("/proc/net/tcp6", True)):
        for line in read_text(path).splitlines()[1:]:
            parts = line.split()
            if len(parts) < 10 or parts[3] != "0A":
                continue
            try:
                port = int(parts[1].split(":")[1], 16)
            except Exception:
                continue
            port_inodes.setdefault(port, set()).add(parts[9])
    inode_pids = {}
    needed = set()
    for inodes in port_inodes.values():
        needed |= inodes
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            fds = os.listdir("/proc/%d/fd" % pid)
        except Exception:
            continue
        for fd in fds:
            try:
                t = os.readlink("/proc/%d/fd/%s" % (pid, fd))
            except Exception:
                continue
            if t.startswith("socket:[") and t.endswith("]"):
                ino = t[8:-1]
                if ino in needed:
                    inode_pids.setdefault(ino, set()).add(pid)
    return port_inodes, inode_pids


def pids_of_unit(unit):
    pids = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        for line in read_text("/proc/%s/cgroup" % name).splitlines():
            if line.strip().endswith("/" + unit):
                pids.append(int(name))
                break
    return pids


unit = str(SPEC.get("unit") or "")
if not re.match(r"^[A-Za-z0-9_.@-]+\.service$", unit) or unit == "manual":
    finish(False, "invalid unit name")

orphan_pids = set(int(x) for x in SPEC.get("xray_pids") or [])
if not orphan_pids:
    finish(False, "no orphan pids in spec")

allowed_roots = ("/opt/", "/var/lib/", "/etc/systemd/system/", "/usr/local/bin/", "/lib/systemd/system/", "/usr/lib/systemd/system/")
def safe_path(p):
    if not p or not isinstance(p, str):
        return False
    if not p.startswith(allowed_roots):
        return False
    if ".." in p.split("/"):
        return False
    return len([x for x in p.split("/") if x]) >= 2

unit_file = SPEC.get("unit_file") or ""
app_dir = SPEC.get("app_dir") or ""
data_dir = SPEC.get("data_dir") or ""
extra = list(SPEC.get("extra_paths") or [])
remove_paths = [p for p in [app_dir, data_dir] + extra if p]
for p in [unit_file] + remove_paths:
    if p and not safe_path(p):
        finish(False, "refusing unsafe path: %s" % p)
if not app_dir or not data_dir:
    finish(False, "missing app_dir/data_dir")
if not os.path.lexists(app_dir) and not os.path.lexists(data_dir):
    finish(False, "nothing to remove: app_dir and data_dir do not exist")

# --- 1. port coverage pre-check -------------------------------------------
ports = [int(p) for p in SPEC.get("ports") or []]
port_inodes, inode_pids = parse_listen_owners()
for port in ports:
    owners = set()
    for ino in port_inodes.get(port, set()):
        owners |= inode_pids.get(ino, set())
    survivors = owners - orphan_pids
    if not survivors:
        finish(False, "port %d is not served by another process; aborting before any change" % port)
step("precheck_ports", True, "all %d shared ports have another listener" % len(ports))

# --- 2. backup --------------------------------------------------------------
backup = SPEC.get("backup_path") or ("/root/backup-orphan-%s-%s.tar.gz" % (unit, time.strftime("%Y%m%d-%H%M%S")))
if not backup.startswith("/root/"):
    finish(False, "backup path must be under /root")
backup = backup.replace("..", "_")
try:
    with tarfile.open(backup, "w:gz") as tf:
        for p in [unit_file] + remove_paths:
            if p and os.path.lexists(p):
                tf.add(p, arcname=p.lstrip("/"))
except Exception as exc:
    finish(False, "backup failed: %s" % exc)
if not os.path.isfile(backup) or os.path.getsize(backup) == 0:
    finish(False, "backup file was not created")
step("backup", True, "%s (%d bytes)" % (backup, os.path.getsize(backup)))

# --- 3. stop + disable ------------------------------------------------------
rc, out, err = run(["systemctl", "stop", unit], timeout=150)
if rc != 0 and "not loaded" not in err and "not found" not in err:
    finish(False, "systemctl stop failed: %s" % (err or out), backup, os.path.getsize(backup))
time.sleep(1)
left = pids_of_unit(unit)
if left:
    finish(False, "unit still has processes after stop: %s" % left, backup, os.path.getsize(backup))
step("stop", True, "unit stopped, no processes left")

rc, out, err = run(["systemctl", "disable", unit], timeout=60)
step("disable", rc == 0 or "disabled" in (out + err).lower() or "not found" in (out + err).lower(), (out or err)[:200])

# --- 4. post-stop port check ------------------------------------------------
port_inodes, inode_pids = parse_listen_owners()
missing = []
for port in ports:
    owners = set()
    for ino in port_inodes.get(port, set()):
        owners |= inode_pids.get(ino, set())
    if not owners:
        missing.append(port)
if missing:
    finish(False, "after stop these ports have no listener: %s" % missing, backup, os.path.getsize(backup))
step("postcheck_ports", True, "all ports still served")

# --- 5. remove files ---------------------------------------------------------
removed = []
for p in remove_paths + ([unit_file] if unit_file else []):
    if not p or not os.path.lexists(p):
        continue
    try:
        if os.path.islink(p) or os.path.isfile(p):
            os.unlink(p)
        elif os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.unlink(p)
        removed.append(p)
    except Exception as exc:
        step("remove", False, "failed to remove %s: %s" % (p, exc))
        finish(False, "could not remove %s: %s" % (p, exc), backup, os.path.getsize(backup))
step("remove", True, "removed: " + ", ".join(removed) if removed else "nothing left to remove")

# --- 6. reload systemd --------------------------------------------------------
run(["systemctl", "daemon-reload"], timeout=60)
run(["systemctl", "reset-failed", unit], timeout=60)
step("daemon_reload", True, "systemd reloaded")

# --- 7. final verification ----------------------------------------------------
still = [p for p in remove_paths + [unit_file] if p and os.path.lexists(p)]
left = pids_of_unit(unit)
rc, out, err = run(["systemctl", "show", unit, "-p", "LoadState", "--value"], timeout=15)
load_state = out.strip()
ok = (not still) and (not left) and (load_state in ("not-found", ""))
step("verify", ok, "leftover_paths=%s processes=%s load_state=%s" % (still, left, load_state))
finish(ok, None if ok else "final verification failed", backup, os.path.getsize(backup) if os.path.isfile(backup) else 0)
'''
