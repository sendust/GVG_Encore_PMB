#!/usr/bin/env python3
"""Encore virtual PMB panel backend — web server.

  python3 server.py --config config.json

User page :  http://<host>:<port>/<route>      (password per route)
Admin page:  http://<host>:<port>/admin        (admin password; first login sets it)
Only the Python standard library is used.
"""
import argparse
import asyncio
import csv
import io
import json
import logging
import logging.handlers
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import Config, check_password, hash_password, panel_defaults  # noqa: E402
from panel import VirtualPanel, norm  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
log = logging.getLogger("server")


class HttpError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


class Request:
    def __init__(self, method, path, query, headers, body, client_ip, server_ip):
        self.method, self.path, self.query = method, path, query
        self.headers, self.body = headers, body
        self.client_ip, self.server_ip = client_ip, server_ip
        self.cookies = {}
        for part in headers.get("cookie", "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                self.cookies[k] = v

    def json(self):
        try:
            return json.loads(self.body or b"{}")
        except ValueError:
            raise HttpError(400, "bad json")


class App:
    def __init__(self, cfg):
        self.cfg = cfg
        self.panels = {}                    # route(lower) -> VirtualPanel
        self.subscribers = {}               # route(lower) -> set of asyncio.Queue
        self.admin_subs = set()
        os.makedirs(cfg.file("log_dir"), exist_ok=True)
        self.take_log = open(os.path.join(cfg.file("log_dir"), "takes.jsonl"), "a", encoding="utf-8")
        self.access_log = logging.getLogger("access")

    # ---------------------------------------------------------------- panels
    # ---------------------------------------------------------------- persistent state (protect timeouts)
    def load_state(self):
        try:
            with open(self.cfg.file("state_file"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_state(self):
        st = self.load_state()
        st["protect_until"] = {route: dict(vp.prot_until) for route, vp in self.panels.items() if vp.prot_until}
        path = self.cfg.file("state_file")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
        os.replace(path + ".tmp", path)

    async def protect_timeout_loop(self):
        """Release protects made from the web UI after cfg protect_timeout_hours (default 12)."""
        while True:
            await asyncio.sleep(30)
            now = time.time()
            for route, vp in list(self.panels.items()):
                for dst, until in list(vp.prot_until.items()):
                    if until > now or vp.state != "ready":
                        continue
                    if vp.protect_state(dst) != "mine":         # already released (panel, other user ...)
                        vp.prot_until.pop(dst, None)
                        self.save_state()
                        continue
                    vp.event("info", f"protect timeout: releasing {dst}")
                    res = await vp.protect(dst, False)
                    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "client_ip": "timeout", "route": vp.route,
                           "panel": vp.name, "action": "auto-unprotect", "dst": dst, "src": ""}
                    rec.update(res)
                    self.log_take(rec)
                    vp.event("info" if res["ok"] else "error",
                             f"AUTO-UNPROTECT {dst} {'OK' if res['ok'] else 'FAILED: ' + res.get('error', '')}")
                    if res["ok"] or res.get("state") != "mine":
                        vp.prot_until.pop(dst, None)
                        self.save_state()
                        self.emit(vp, "state", vp.snapshot())

    async def start_panels(self):
        for p in self.cfg.data["panels"]:
            if p.get("enabled", True):
                await self.start_panel(p)

    async def start_panel(self, pcfg):
        vp = VirtualPanel(pcfg, self.cfg.data, self.emit)
        vp.order = {"src": self.cfg.load_list("sources_file"), "dst": self.cfg.load_list("dests_file")}
        vp.prev_by_dst.update(self.previous_sources(pcfg["route"]))
        vp.prot_until.update(self.load_state().get("protect_until", {}).get(pcfg["route"].lower(), {}))
        await vp.start()
        self.panels[pcfg["route"].lower()] = vp

    async def stop_panel(self, route):
        vp = self.panels.pop(route.lower(), None)
        if vp:
            await vp.stop()

    def emit(self, vp, kind, data):
        msg = {"type": kind, "data": data}
        for q in list(self.subscribers.get(vp.route.lower(), ())) + list(self.admin_subs):
            if q.qsize() < 500:
                q.put_nowait(msg)

    def previous_sources(self, route):
        """'previous source' per destination, rebuilt from the take log (last successful take wins)."""
        prev = {}
        try:
            with open(os.path.join(self.cfg.file("log_dir"), "takes.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if (r.get("route", "").lower() == route.lower() and r.get("ok")
                            and r.get("action", "take") == "take" and r.get("before") and r.get("before") != r.get("src")):
                        prev[r["dst"]] = r["before"]
        except OSError:
            pass
        return prev

    def log_take(self, rec):
        self.take_log.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.take_log.flush()
        if rec.get("action", "take") == "take":
            what = f'{rec["src"]} -> {rec["dst"]} (was {rec.get("before", "")})'
        else:
            what = f'{rec["action"].upper()} {rec["dst"]}'
        logging.getLogger("take").info(
            "%s client=%s route=%s panel=%s %s %s %s", time.strftime("%F %T"),
            rec["client_ip"], rec["route"], rec["panel"], what, "OK" if rec["ok"] else "FAIL", rec.get("error", ""))

    # ---------------------------------------------------------------- auth
    def user_scope(self, pcfg):
        return f"route:{pcfg['route'].lower()}:{(pcfg.get('password') or '')[-12:]}"

    def admin_scope(self):
        return f"admin:{self.cfg.data['admin_password'][-12:]}"

    def require_user(self, req, pcfg):
        tok = req.cookies.get("evp_" + pcfg["route"].lower(), "")
        if not self.cfg.check_token(self.user_scope(pcfg), tok):
            raise HttpError(401, "login required")

    def require_admin(self, req):
        if not self.cfg.check_token(self.admin_scope(), req.cookies.get("evp_admin", "")):
            raise HttpError(401, "admin login required")

    # ---------------------------------------------------------------- views
    def dest_names(self):
        """scanned destination list, plus any destination assigned to a panel that the scan did not return"""
        names = list(self.cfg.load_list("dests_file"))
        seen = set(names)
        for q in self.cfg.data["panels"]:
            for d in q.get("dsts", []):
                if d not in seen:
                    names.append(d)
                    seen.add(d)
        return names

    def dests(self):
        al = self.cfg.data.get("dst_aliases", {})
        return [{"name": d, "alias": al.get(d, "")} for d in self.dest_names()]

    def sources(self):
        aliases = self.cfg.data.get("aliases", {})
        return [{"name": s, "alias": aliases.get(s, "")} for s in self.cfg.load_list("sources_file")]

    def panel_view(self, req, pcfg):
        vp = self.panels.get(pcfg["route"].lower())
        enc = self.cfg.data["encore"]
        snap = vp.snapshot() if vp else {"state": "stopped", "buses": [], "servers": {}}
        aliases = self.cfg.data.get("aliases", {})
        for b in snap["buses"]:
            b["alias"] = aliases.get(b["src"], "")
            b["prev_alias"] = aliases.get(b.get("prev", ""), "")
            b["dst_alias"] = self.cfg.data.get("dst_aliases", {}).get(b["dst"], "")
        return {
            "route": pcfg["route"], "name": pcfg["name"],
            "client_ip": req.client_ip, "server_ip": req.server_ip,
            "local_ip": pcfg.get("local_ip") or self.cfg.data["local_ip"], "udp_port": pcfg["port"],
            "encore": {"primary": enc.get("primary"), "backup": enc.get("backup")},
            "panel": snap,
            "dst_aliases": {d: self.cfg.data.get("dst_aliases", {}).get(norm(d), "") for d in pcfg.get("dsts", [])},
            "protect_timeout_hours": self.cfg.data.get("protect_timeout_hours", 12),
            "log": list(vp.logbuf)[-100:] if vp else [],
        }

    # ---------------------------------------------------------------- routing
    async def handle(self, req, writer):
        parts = [urllib.parse.unquote(p) for p in req.path.strip("/").split("/") if p]
        m = req.method
        if not parts:
            return self.page("index.html")
        if parts[0] == "static" and len(parts) == 2:
            return self.static(parts[1])
        if parts == ["admin"]:
            return self.page("admin.html")
        if parts[0] == "api":
            return await self.api(req, parts[1:], m, writer)
        if len(parts) == 1 and self.cfg.panel(parts[0]):
            return self.page("user.html")
        raise HttpError(404, "not found")

    async def api(self, req, p, m, writer):
        cfg = self.cfg
        # ---------- public
        if p == ["routes"] and m == "GET":
            return 200, {"routes": [{"route": q["route"], "name": q["name"]} for q in cfg.data["panels"]]}
        # ---------- user
        if len(p) >= 2 and p[0] == "p":
            pcfg = cfg.panel(p[1])
            if not pcfg:
                raise HttpError(404, "no such panel")
            sub = p[2:]
            if sub == ["login"] and m == "POST":
                pw = req.json().get("password", "")
                if pcfg.get("password") and check_password(pw, pcfg["password"]):
                    self.access_log.info("login ok route=%s client=%s", pcfg["route"], req.client_ip)
                    tok = cfg.make_token(self.user_scope(pcfg))
                    return 200, {"ok": True}, [("Set-Cookie", f"evp_{pcfg['route'].lower()}={tok}; Path=/; HttpOnly; SameSite=Strict")]
                self.access_log.warning("login FAILED route=%s client=%s", pcfg["route"], req.client_ip)
                await asyncio.sleep(1.0)
                raise HttpError(403, "wrong password" if pcfg.get("password") else "no password set for this panel - ask the administrator")
            if sub == ["info"] and m == "GET":       # no auth: what the login screen shows
                return 200, {"route": pcfg["route"], "name": pcfg["name"], "client_ip": req.client_ip,
                             "server_ip": req.server_ip}
            self.require_user(req, pcfg)
            if sub == ["state"] and m == "GET":
                return 200, self.panel_view(req, pcfg)
            if sub == ["sources"] and m == "GET":
                return 200, {"sources": self.sources()}
            if sub == ["events"] and m == "GET":
                return await self.sse(writer, self.subscribers.setdefault(pcfg["route"].lower(), set()))
            if sub == ["take"] and m == "POST":
                return 200, await self.do_take(req, pcfg)
            if sub == ["protect"] and m == "POST":
                return 200, await self.do_protect(req, pcfg)
            raise HttpError(404, "unknown api")
        # ---------- admin
        if p == ["admin", "login"] and m == "POST":
            pw = req.json().get("password", "")
            if not cfg.data["admin_password"]:
                if len(pw) < 6:
                    raise HttpError(400, "first login sets the admin password: min 6 chars")
                cfg.data["admin_password"] = hash_password(pw)
                cfg.save()
                self.access_log.warning("admin password initialised by client=%s", req.client_ip)
            elif not check_password(pw, cfg.data["admin_password"]):
                self.access_log.warning("admin login FAILED client=%s", req.client_ip)
                await asyncio.sleep(1.0)
                raise HttpError(403, "wrong password")
            self.access_log.info("admin login client=%s", req.client_ip)
            return 200, {"ok": True}, [("Set-Cookie", f"evp_admin={cfg.make_token(self.admin_scope())}; Path=/; HttpOnly; SameSite=Strict")]
        if p == ["admin", "status"] and m == "GET":
            return 200, {"initialised": bool(cfg.data["admin_password"]),
                         "logged_in": cfg.check_token(self.admin_scope(), req.cookies.get("evp_admin", ""))}
        if p and p[0] == "admin":
            self.require_admin(req)
            return await self.admin_api(req, p[1:], m, writer)
        raise HttpError(404, "unknown api")

    async def admin_api(self, req, p, m, writer):
        cfg = self.cfg
        if p == ["config"] and m == "GET":
            panels = []
            for q in cfg.data["panels"]:
                vp = self.panels.get(q["route"].lower())
                d = {k: v for k, v in q.items() if k != "password"}
                d["has_password"] = bool(q.get("password"))
                d["status"] = vp.snapshot() if vp else {"state": "stopped"}
                panels.append(d)
            return 200, {"panels": panels, "encore": cfg.data["encore"], "local_ip": cfg.data["local_ip"],
                         "http": cfg.data["http"], "keypad": cfg.data["keypad"],
                         "sources": self.sources(), "dests": cfg.load_list("dests_file"), "dst_list": self.dests(),
                         "next_ip": cfg.next_free_ip(), "max_dsts": int(cfg.data.get("max_dsts_per_panel", 32)), "client_ip": req.client_ip, "server_ip": req.server_ip}
        if p == ["panel"] and m == "POST":                       # create or update
            body = req.json()
            old_route = body.get("old_route") or None
            old = cfg.panel(old_route) if old_route else None
            if old_route and not old:
                raise HttpError(404, "no such panel")
            newp = dict(old) if old else panel_defaults(body.get("route", ""), body.get("name", ""), 6000, cfg.next_free_ip())
            for k in ("route", "name", "local_ip", "enabled", "load_buses"):
                if k in body:
                    newp[k] = body[k]
            if "port" in body:
                newp["port"] = int(body["port"])
            if "dsts" in body:
                newp["dsts"] = [norm(d) for d in body["dsts"] if norm(d)]
            if body.get("password"):
                newp["password"] = hash_password(body["password"])
            err = cfg.validate_panel(newp, old_route)
            if err:
                raise HttpError(400, err)
            if old:
                await self.stop_panel(old["route"])
                cfg.data["panels"][cfg.data["panels"].index(old)] = newp
            else:
                cfg.data["panels"].append(newp)
            cfg.save()
            if newp.get("enabled", True):
                await self.start_panel(newp)
            self.access_log.info("admin %s panel route=%s client=%s", "updated" if old else "created", newp["route"], req.client_ip)
            return 200, {"ok": True}
        if len(p) == 2 and p[0] == "panel" and m == "DELETE":
            q = cfg.panel(p[1])
            if not q:
                raise HttpError(404, "no such panel")
            await self.stop_panel(q["route"])
            cfg.data["panels"].remove(q)
            cfg.save()
            self.access_log.info("admin deleted panel route=%s client=%s", q["route"], req.client_ip)
            return 200, {"ok": True}
        if len(p) == 3 and p[0] == "panel" and p[2] == "restart" and m == "POST":
            q = cfg.panel(p[1])
            if not q:
                raise HttpError(404, "no such panel")
            await self.stop_panel(q["route"])
            if q.get("enabled", True):
                await self.start_panel(q)
            return 200, {"ok": True}
        if p == ["aliases", "export"] and m == "GET":
            fmt = (req.query.get("fmt") or ["csv"])[0]
            sal, dal = cfg.data.get("aliases", {}), cfg.data.get("dst_aliases", {})
            snames = cfg.load_list("sources_file") or sorted(sal)
            dnames = self.dest_names() or sorted(dal)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            if fmt == "json":
                data = json.dumps({"src": {n: sal.get(n, "") for n in snames},
                                   "dst": {n: dal.get(n, "") for n in dnames}},
                                  ensure_ascii=False, indent=1).encode()
                ctype, ext = "application/json", "json"
            else:
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["type", "name", "alias"])
                for n in snames:
                    w.writerow(["src", n, sal.get(n, "")])
                for n in dnames:
                    w.writerow(["dst", n, dal.get(n, "")])
                data = ("\ufeff" + buf.getvalue()).encode()      # BOM: Excel opens Korean correctly
                ctype, ext = "text/csv", "csv"
            return 200, data, [("Content-Type", ctype + "; charset=utf-8"),
                               ("Content-Disposition", f'attachment; filename="alias_{stamp}.{ext}"')]
        if p == ["aliases", "import"] and m == "POST":
            text = req.json().get("data", "").lstrip("\ufeff")
            rows = []                                  # (type or None, name, alias)
            try:
                if text.lstrip(" \r\n\t").startswith(("{", "[")):
                    obj = json.loads(text)
                    if isinstance(obj, dict) and ("src" in obj or "dst" in obj):
                        for t in ("src", "dst"):
                            rows += [(t, k, v) for k, v in (obj.get(t) or {}).items()]
                    elif isinstance(obj, dict):        # old flat format {"SRC-1": "Color Bar"}
                        rows = [(None, k, v) for k, v in obj.items()]
                    else:
                        rows = [(o.get("type"), o.get("name") or o.get("source"), o.get("alias", "")) for o in obj]
                else:
                    for row in csv.reader(io.StringIO(text)):
                        row = [c.strip() for c in row]
                        if not row or not row[0] or row[0].lower() in ("type", "source", "name"):
                            continue
                        if row[0].lower() in ("src", "dst"):
                            rows.append((row[0].lower(), row[1] if len(row) > 1 else "", row[2] if len(row) > 2 else ""))
                        else:                          # old 2-column format: source,alias
                            rows.append((None, row[0], row[1] if len(row) > 1 else ""))
            except (ValueError, AttributeError) as ex:
                raise HttpError(400, f"cannot parse file: {ex}")
            known = {"src": set(cfg.load_list("sources_file")), "dst": set(self.dest_names())}
            if not known["src"] and not known["dst"]:
                raise HttpError(409, "source/destination lists are empty - run the scans first")
            tables = {"src": dict(cfg.data.get("aliases", {})), "dst": dict(cfg.data.get("dst_aliases", {}))}
            res = {"src": [0, 0], "dst": [0, 0]}       # updated, cleared
            skipped = []
            for typ, name, alias in rows:
                name, alias = norm(str(name or "")), str(alias or "").strip()[:40]
                if typ not in ("src", "dst"):
                    typ = "src" if name in known["src"] else "dst" if name in known["dst"] else None
                if typ is None or name not in known[typ]:
                    skipped.append(name)
                    continue
                al = tables[typ]
                if alias:
                    if al.get(name) != alias:
                        al[name] = alias
                        res[typ][0] += 1
                elif name in al:
                    del al[name]
                    res[typ][1] += 1
            cfg.data["aliases"], cfg.data["dst_aliases"] = tables["src"], tables["dst"]
            cfg.save()
            self.access_log.info("admin alias import client=%s src=%s dst=%s skipped=%d",
                                 req.client_ip, res["src"], res["dst"], len(skipped))
            return 200, {"ok": True, "src_updated": res["src"][0], "src_cleared": res["src"][1],
                         "dst_updated": res["dst"][0], "dst_cleared": res["dst"][1], "skipped": skipped}
        if p == ["aliases"] and m == "POST":
            body = req.json()
            clean = lambda d: {norm(k): str(v).strip()[:40] for k, v in (d or {}).items() if str(v).strip()}
            if "aliases" in body:
                cfg.data["aliases"] = clean(body["aliases"])
            if "dst_aliases" in body:
                cfg.data["dst_aliases"] = clean(body["dst_aliases"])
            cfg.save()
            return 200, {"ok": True, "src": len(cfg.data.get("aliases", {})), "dst": len(cfg.data.get("dst_aliases", {}))}
        if p == ["settings"] and m == "POST":
            body = req.json()
            for k in ("primary", "backup"):
                if k in body:
                    cfg.data["encore"][k] = body[k].strip()
            if "local_ip" in body:
                cfg.data["local_ip"] = body["local_ip"].strip()
            if body.get("admin_password"):
                if len(body["admin_password"]) < 6:
                    raise HttpError(400, "admin password: min 6 chars")
                cfg.data["admin_password"] = hash_password(body["admin_password"])
            cfg.save()
            return 200, {"ok": True, "note": "Encore / local IP changes apply after panel restart"}
        if p == ["scan", "status"] and m == "GET":
            return 200, {"scans": {v.route: v.scan for v in self.panels.values() if v.scan.get("kind")}}
        if p == ["scan", "cancel"] and m == "POST":
            for v in self.panels.values():
                if v.scan.get("running"):
                    v.scan["cancel"] = True
            return 200, {"ok": True}
        if len(p) == 2 and p[0] == "scan" and p[1] in ("src", "dst") and m == "POST":
            if any(v.scan.get("running") for v in self.panels.values()):
                raise HttpError(409, "a scan is already running")
            route = req.json().get("route")
            vp = self.panels.get((route or "").lower()) or next(
                (v for v in self.panels.values() if v.state == "ready"), None)
            if not vp:
                raise HttpError(409, "no panel is online to scan with")
            vp.event("info", f"scanning {'source' if p[1] == 'src' else 'destination'} list (admin)")
            names = await vp.enumerate(p[1])
            if not vp.scan.get("complete"):
                raise HttpError(409, f"scan not completed ({len(names)} names read) - list not saved, see log")
            cfg.save_list("sources_file" if p[1] == "src" else "dests_file", names)
            for v in self.panels.values():
                v.order[p[1]] = names
            vp.event("info", f"scan done: {len(names)} names")
            return 200, {"ok": True, "count": len(names), "names": names}
        if p == ["takes"] and m == "GET":
            path = os.path.join(cfg.file("log_dir"), "takes.jsonl")
            try:
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()[-300:]
            except OSError:
                lines = []
            return 200, {"takes": [json.loads(x) for x in lines if x.strip()]}
        if p == ["events"] and m == "GET":
            return await self.sse(writer, self.admin_subs)
        raise HttpError(404, "unknown admin api")

    async def do_protect(self, req, pcfg):
        body = req.json()
        dst, on = norm(body.get("dst")), bool(body.get("on"))
        vp = self.panels.get(pcfg["route"].lower())
        action = "protect" if on else "unprotect"
        rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "client_ip": req.client_ip, "route": pcfg["route"],
               "panel": pcfg["name"], "action": action, "dst": dst, "src": ""}
        if not vp:
            res = {"ok": False, "error": "panel not running"}
        else:
            vp.event("info", f"{action.upper()} request {dst} from {req.client_ip}")
            res = await vp.protect(dst, on)
            vp.event("info" if res["ok"] else "error",
                     f"{action.upper()} {dst} {'OK' if res['ok'] else 'FAILED: ' + res.get('error', '')}",
                     client_ip=req.client_ip)
        if vp and res.get("ok"):
            hours = float(self.cfg.data.get("protect_timeout_hours", 12))
            if on and res.get("state") == "mine" and hours > 0:
                vp.prot_until[dst] = time.time() + hours * 3600
                res["until"] = vp.prot_until[dst]
            elif not on:
                vp.prot_until.pop(dst, None)
            self.save_state()
            self.emit(vp, "state", vp.snapshot())
        rec.update(res)
        self.log_take(rec)
        return res

    async def do_take(self, req, pcfg):
        body = req.json()
        dst, src = norm(body.get("dst")), norm(body.get("src"))
        vp = self.panels.get(pcfg["route"].lower())
        rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "client_ip": req.client_ip, "route": pcfg["route"],
               "panel": pcfg["name"], "action": "take", "dst": dst, "src": src,
               "src_alias": self.cfg.data.get("aliases", {}).get(src, ""),
               "dst_alias": self.cfg.data.get("dst_aliases", {}).get(dst, "")}
        if src not in self.cfg.load_list("sources_file"):
            res = {"ok": False, "error": "unknown source"}
        elif not vp:
            res = {"ok": False, "error": "panel not running"}
        else:
            vp.event("info", f"TAKE request {src} -> {dst} from {req.client_ip}")
            res = await vp.take(dst, src)
            vp.event("info" if res["ok"] else "error",
                     f"TAKE {src} -> {dst} {'OK' if res['ok'] else 'FAILED: ' + res.get('error', '')}"
                     + (f" (was {res.get('before')})" if res.get("before") else ""), client_ip=req.client_ip)
        rec.update(res)
        self.log_take(rec)
        return res

    # ---------------------------------------------------------------- responses
    def page(self, name):
        with open(os.path.join(STATIC, name), "rb") as f:
            return 200, f.read(), [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-cache")]

    def static(self, name):
        path = os.path.join(STATIC, os.path.basename(name))
        if not os.path.isfile(path):
            raise HttpError(404, "not found")
        ctype = {"js": "application/javascript", "css": "text/css", "html": "text/html"}.get(
            name.rsplit(".", 1)[-1], "application/octet-stream")
        with open(path, "rb") as f:
            return 200, f.read(), [("Content-Type", ctype + "; charset=utf-8"), ("Cache-Control", "no-cache")]

    async def sse(self, writer, subs):
        q = asyncio.Queue()
        subs.add(q)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\n"
                     b"Connection: keep-alive\r\nX-Accel-Buffering: no\r\n\r\n")
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), 15)
                    writer.write(f"data: {json.dumps(msg, ensure_ascii=False)}\n\n".encode())
                except asyncio.TimeoutError:
                    writer.write(b": keepalive\n\n")
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            subs.discard(q)
        return None


async def serve_conn(app, reader, writer):
    peer = writer.get_extra_info("peername") or ("?", 0)
    sock = writer.get_extra_info("sockname") or ("?", 0)
    try:
        while True:
            try:
                line = await asyncio.wait_for(reader.readline(), 60)
            except asyncio.TimeoutError:
                break
            if not line:
                break
            try:
                method, target, _ = line.decode("latin1").split(" ", 2)
            except ValueError:
                break
            headers = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode("latin1").partition(":")
                headers[k.strip().lower()] = v.strip()
            n = int(headers.get("content-length", "0") or 0)
            if n > 1_000_000:
                break
            body = await reader.readexactly(n) if n else b""
            u = urllib.parse.urlsplit(target)
            client_ip = peer[0]
            if client_ip.startswith("::ffff:"):
                client_ip = client_ip[7:]
            server_ip = sock[0][7:] if sock[0].startswith("::ffff:") else sock[0]
            req = Request(method, u.path, urllib.parse.parse_qs(u.query), headers, body, client_ip, server_ip)
            extra = []
            try:
                res = await app.handle(req, writer)
                if res is None:              # SSE stream finished
                    break
                code, payload = res[0], res[1]
                extra = list(res[2]) if len(res) > 2 else []
            except HttpError as ex:
                code, payload = ex.code, {"error": ex.msg}
            except Exception as ex:          # never kill the server on a handler bug
                log.exception("handler error")
                code, payload = 500, {"error": str(ex)}
            if isinstance(payload, (dict, list)):
                data = json.dumps(payload, ensure_ascii=False).encode()
                if not any(k == "Content-Type" for k, _ in extra):
                    extra.append(("Content-Type", "application/json; charset=utf-8"))
            else:
                data = payload
            reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
                      409: "Conflict", 500: "Internal Server Error"}.get(code, "OK")
            head = [f"HTTP/1.1 {code} {reason}", f"Content-Length: {len(data)}", "Connection: keep-alive"]
            head += [f"{k}: {v}" for k, v in extra]
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + data)
            await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


def setup_logging(log_dir, debug):
    os.makedirs(log_dir, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    fh = logging.handlers.TimedRotatingFileHandler(os.path.join(log_dir, "backend.log"), when="midnight", backupCount=60, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    th = logging.handlers.TimedRotatingFileHandler(os.path.join(log_dir, "takes.log"), when="midnight", backupCount=365, encoding="utf-8")
    th.setFormatter(logging.Formatter("%(message)s"))
    logging.getLogger("take").addHandler(th)


async def amain(args):
    cfg = Config(args.config)
    setup_logging(cfg.file("log_dir"), args.debug)
    app = App(cfg)
    host, port = cfg.data["http"]["host"], int(cfg.data["http"]["port"])
    srv = await asyncio.start_server(lambda r, w: serve_conn(app, r, w), host, port)
    log.info("http on %s:%s  config=%s", host, port, cfg.path)
    await app.start_panels()
    asyncio.ensure_future(app.protect_timeout_loop())
    async with srv:
        await srv.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
