#!/usr/bin/env python3
"""Decode Encore CPL traffic from a pcap file (classic libpcap format, Ethernet / Linux SLL).

usage: python3 cpl_pcap.py capture.pcap [--all]
  --all   also list non-CPL packets (ARP, other UDP) in a one-line summary
No third-party packages needed.
"""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cpl  # noqa: E402

EV_NAMES = {cpl.EV_ONLINE: "ONLINE", cpl.EV_BUTTON_DOWN: "BTN_DOWN", cpl.EV_BUTTON_UP: "BTN_UP",
            cpl.EV_KNOB: "KNOB", cpl.EV_SHOW_IP: "SHOW_IP", cpl.EV_POLL: "POLL"}
PID_NAMES = {cpl.PID_SIGNON: "SIGNON", cpl.PID_STRING: "STRING", cpl.PID_TALLY: "TALLY",
             cpl.PID_BACKLIGHT: "BACKLIGHT", cpl.PID_LAMP_INTENSITY: "LAMP_INT",
             cpl.PID_DISPLAY_INTENSITY: "DISP_INT", cpl.PID_BLINK_RATE: "BLINK",
             cpl.PID_RENAME: "RENAME", cpl.PID_SERVER_VERSION: "SRV_VER", cpl.PID_SIGNON_ERROR: "SIGNON_ERR"}
TOK_NAMES = {5: "EVENT", 6: "SET", 8: "SUBSCRIBE", 0x10: "ISSUE", 0x11: "RETCODE"}


def packets(path):
    with open(path, "rb") as f:
        gh = f.read(24)
        magic = gh[:4]
        if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
            e = "<"
        elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
            e = ">"
        else:
            sys.exit("not a classic pcap file (pcapng? convert: tcpdump -r in.pcapng -w out.pcap)")
        nano = magic in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
        linktype = struct.unpack(e + "I", gh[20:24])[0]
        while True:
            ph = f.read(16)
            if len(ph) < 16:
                return
            ts, tf, incl, _ = struct.unpack(e + "IIII", ph)
            yield ts + tf / (1e9 if nano else 1e6), linktype, f.read(incl)


def l3(linktype, frame):
    """return (ethertype, payload, src_mac, dst_mac)"""
    if linktype == 1:  # Ethernet
        dst, src, et = frame[0:6], frame[6:12], struct.unpack(">H", frame[12:14])[0]
        off = 14
        while et == 0x8100:  # VLAN
            et = struct.unpack(">H", frame[off + 2:off + 4])[0]
            off += 4
        return et, frame[off:], src, dst
    if linktype == 113:  # Linux cooked
        return struct.unpack(">H", frame[14:16])[0], frame[16:], frame[6:12], b""
    return None, b"", b"", b""


def ip4(b):
    return ".".join(str(x) for x in b)


def describe(tok, body):
    try:
        if tok == 0x10:
            rq, sn, svc, n = struct.unpack_from(">HHHH", body)
            out = [f"ISSUE svc={svc} n={n}"]
            off = 8
            for _ in range(n):
                pid, _, inst, size, typ = struct.unpack_from(">HHIHH", body, off)
                val = body[off + 12: off + 12 + size]
                s = f"  pid={pid:#06x}({PID_NAMES.get(pid, '?')}) inst={inst} type={typ} size={size}"
                if pid == cpl.PID_SIGNON:
                    ptype = struct.unpack_from(">I", val)[0]
                    name = val[4:].split(b"\0", 1)[0].decode("latin1")
                    s += f" panelType={ptype:#06x} name={name!r}"
                else:
                    s += f" val={val.hex()}"
                out.append(s)
                off += 12 + size
            return "\n".join(out)
        m = cpl.decode_server_msg(tok, body)
        if m["kind"] == "event":
            return f"EVENT {m['id']:#06x}({EV_NAMES.get(m['id'], '?')}) dev={m['device']}" + (
                f" data={m['data'].hex()}" if m["data"] else "")
        if m["kind"] == "set":
            s = f"SET {m['pid']:#06x}({PID_NAMES.get(m['pid'], '?')}) dev={m['device']}"
            if "text" in m:
                return s + f" text={m['text']!r}"
            if "lamps" in m:
                on = {k: v for k, v in m["lamps"].items() if v}
                return s + f" lamps(non-zero)={on}"
            return s + f" raw={m['raw'].hex()}"
        if m["kind"] == "return_code":
            return f"RETCODE result={m['result']}"
    except (struct.error, IndexError) as ex:
        return f"{TOK_NAMES.get(tok, tok)} <decode error {ex}> {body.hex()}"
    return f"token={tok} {body.hex()}"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    show_all = "--all" in sys.argv
    t0 = None
    for ts, lt, frame in packets(sys.argv[1]):
        t0 = t0 if t0 is not None else ts
        rel = f"{ts - t0:9.3f}"
        et, p, smac, dmac = l3(lt, frame)
        if et == 0x0806 and show_all and len(p) >= 28:
            op = struct.unpack(">H", p[6:8])[0]
            print(f"{rel} ARP {'who-has ' + ip4(p[24:28]) + ' tell ' + ip4(p[14:18]) if op == 1 else ip4(p[14:18]) + ' is-at ' + p[8:14].hex(':')}")
            continue
        if et != 0x0800 or len(p) < 20 or p[9] != 17:
            if show_all and et is not None:
                print(f"{rel} ethertype={et:#06x} len={len(frame)}")
            continue
        ihl = (p[0] & 0x0F) * 4
        src, dst = ip4(p[12:16]), ip4(p[16:20])
        sp, dp, ulen = struct.unpack(">HHH", p[ihl:ihl + 6])
        data = p[ihl + 8: ihl + ulen]
        head = f"{rel} {src}:{sp} -> {dst}:{dp}"
        try:
            msgs = list(cpl.parse(data))
        except ValueError:
            msgs = []
        if not msgs:
            if show_all:
                print(f"{head} UDP len={len(data)} (not CPL)")
            continue
        for tok, rid, body in msgs:
            print(f"{head} rid={rid} " + describe(tok, body).replace("\n", "\n" + " " * 12))


if __name__ == "__main__":
    main()
