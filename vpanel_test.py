#!/usr/bin/env python3
"""Virtual PMB panel — sign-on / keep-alive test (step 2). Sends NO button events.

Behaves like the captured real panel (VideoTP):
  * binds UDP <local-ip>:6000
  * sends sign-on (Issue PID 0x2011, type 0x0028) to every server, twice, ~100 ms apart
  * answers each POLL (event 0x0492) with ONLINE (event 0x002C) to <server>:6000
  * logs every message from the servers (displays, tally, intensity ...)
  * after --duration seconds it stops answering; the servers drop the panel ~3 s later

usage (on firemac):
  python3 vpanel_test.py --local-ip 192.168.21.240 --servers 192.168.21.2 192.168.21.3 --name VTEST1 --duration 60
"""
import argparse
import json
import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cpl  # noqa: E402

PID_NAMES = {cpl.PID_STRING: "STRING", cpl.PID_TALLY: "TALLY", cpl.PID_BACKLIGHT: "BACKLIGHT",
             cpl.PID_LAMP_INTENSITY: "LAMP_INT", cpl.PID_DISPLAY_INTENSITY: "DISP_INT",
             cpl.PID_BLINK_RATE: "BLINK", cpl.PID_RENAME: "RENAME", cpl.PID_SERVER_VERSION: "SRV_VER",
             cpl.PID_SIGNON_ERROR: "SIGNON_ERR"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local-ip", required=True)
    ap.add_argument("--servers", nargs="+", required=True)
    ap.add_argument("--name", required=True, help="panel name, 1..8 chars, must not be an existing panel")
    ap.add_argument("--port", type=int, default=cpl.SERVER_PORT, help="local UDP port (real panel uses 6000)")
    ap.add_argument("--server-port", type=int, default=cpl.SERVER_PORT)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--log", default=None, help="JSON-lines log file (default vpanel_<name>_<time>.jsonl)")
    a = ap.parse_args()

    log_path = a.log or f"vpanel_{a.name}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    logf = open(log_path, "w")
    t0 = time.monotonic()

    def log(kind, **kw):
        rec = {"t": round(time.monotonic() - t0, 3), "kind": kind, **kw}
        logf.write(json.dumps(rec, ensure_ascii=False) + "\n")
        logf.flush()
        return rec

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((a.local_ip, a.port))
    sock.settimeout(0.05)
    servers = [(s, a.server_port) for s in a.servers]
    signon = cpl.signon(a.name)
    online = cpl.send_event(cpl.EV_ONLINE)

    polls = {s: 0 for s in a.servers}
    displays, lamps = {}, {}
    print(f"[vpanel] {a.name} on {a.local_ip}:{a.port} -> {a.servers}  log={log_path}")

    pending_signon = [(0.0, srv) for srv in servers] + [(0.1, srv) for srv in servers]
    end = a.duration
    while True:
        now = time.monotonic() - t0
        for item in [p for p in pending_signon if p[0] <= now]:
            sock.sendto(signon, item[1])
            log("tx_signon", to=item[1][0])
            print(f"{now:7.3f} TX sign-on -> {item[1][0]}")
            pending_signon.remove(item)
        if now >= end + 5:
            break
        try:
            data, (src, sport) = sock.recvfrom(4096)
        except socket.timeout:
            continue
        except KeyboardInterrupt:
            print("[vpanel] interrupted (Ctrl+C) — stopping; servers drop the panel ~2 s later")
            break
        now = time.monotonic() - t0
        try:
            msgs = list(cpl.parse(data))
        except ValueError as ex:
            log("rx_bad", src=src, sport=sport, err=str(ex), hex=data.hex())
            continue
        for tok, rid, body in msgs:
            m = cpl.decode_server_msg(tok, body)
            if m["kind"] == "event" and m["id"] == cpl.EV_POLL:
                polls[src] = polls.get(src, 0) + 1
                if now < end:
                    sock.sendto(online, (src, a.server_port))
                if polls[src] in (1, 10) or polls[src] % 100 == 0:
                    print(f"{now:7.3f} poll #{polls[src]} from {src}" + ("" if now < end else " (not answered)"))
                continue
            rec = {k: (v.hex() if isinstance(v, bytes) else v) for k, v in m.items()}
            rec.pop("lamps", None)
            rec["msg"] = rec.pop("kind")
            log("rx", src=src, sport=sport, rid=rid, **rec)
            if m["kind"] == "set" and m["pid"] == cpl.PID_STRING:
                displays[m["device"]] = m["text"]
                print(f"{now:7.3f} {src} D{m['device']:<2} = {m['text']!r}")
            elif m["kind"] == "set" and m["pid"] == cpl.PID_TALLY:
                lamps = {k: v for k, v in m["lamps"].items() if v}
                log("tally", src=src, lamps=lamps)
                print(f"{now:7.3f} {src} TALLY {lamps}")
            elif m["kind"] == "set":
                name = PID_NAMES.get(m["pid"], hex(m["pid"]))
                print(f"{now:7.3f} {src} SET {name} dev={m['device']} {m.get('text', m.get('value', m['raw'].hex()))!r}")
            else:
                print(f"{now:7.3f} {src} {rec}")

    log("summary", polls=polls, displays=displays, lamps=lamps)
    print(f"[vpanel] done. polls={polls}")
    print(f"[vpanel] final displays: {dict(sorted(displays.items()))}")


if __name__ == "__main__":
    main()
