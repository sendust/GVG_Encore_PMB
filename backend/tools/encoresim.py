#!/usr/bin/env python3
"""Encore panel-server simulator for testing the backend without the real system.

  python3 tools/encoresim.py 127.0.0.2 600 m      # master (sends displays)
  python3 tools/encoresim.py 127.0.0.3 600        # mirror (polls only)

Several panels (distinguished by IP:port) share one crosspoint table.
Replies always go to port 6000 (as captured on the live system), so one IP per panel.
Keypad (17..32) follows the backend's assumed model: first key = prefix "SRC-", then digits.
"""
import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cpl  # noqa: E402

ip, dur = sys.argv[1], float(sys.argv[2])
master = len(sys.argv) > 3
DST = [f"DST-{i}" for i in range(1, 251)]
SRC = [f"SRC-{i}" for i in range(1, 289)]
K = [0, 2, 4, 6, 1, 3, 5, 7]
TAKE = [34 + 2 * k for k in K]
SD = [3, 7, 11, 15, 5, 9, 13, 17]
KEY = {17: "1", 18: "2", 19: "3", 21: "4", 22: "5", 23: "6", 25: "7", 26: "8", 27: "9", 30: "0"}
PROTECT = {"DST-205": "OTHERPNL"}      # dst -> owner panel name
PROT = [33 + 2 * k for k in K]
xpt = {d: SRC[(i * 7) % len(SRC)] for i, d in enumerate(DST)}
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind((ip, 6000))
s.settimeout(0.05)
panels = {}
takes = []


def reply_addr(src, port):
    return (src, 6000)          # live system (2026-12-14): replies always go to port 6000


class P:
    def __init__(self, addr, name):
        self.addr, self.name = addr, name
        self.mode, self.idx, self.entry = "s", None, None
        self.bus = DST[:8]
        self.last = 0
        self.area = 0          # 0 off, 1 labels, 2 values

    def setstr(self, d, t):
        b = t.ljust(8).encode()[:8]
        s.sendto(cpl.build(6, struct.pack(">HHI", cpl.PID_STRING, 0, d) + b + (b"" if len(t) >= 8 else b"\0\0")), self.addr)

    def lst(self):
        return DST if self.mode == "d" else SRC

    def preset(self):
        if self.entry is not None:
            return self.entry
        return self.lst()[self.idx] if self.idx is not None else " "

    def refresh(self):
        self.setstr(1, self.preset())
        self.setstr(2, "^_DEST_^" if self.mode == "d" else "ALLLVL")
        for b in range(8):
            if self.area:
                self.setstr(SD[b], "SrcArea=" if self.area == 1 else "256 SUB")
                self.setstr(SD[b] + 1, "DstArea=" if self.area == 1 else "1")
                continue
            self.setstr(SD[b] + 1, self.bus[b])
            self.setstr(SD[b], " " if self.mode == "d" else xpt[self.bus[b]])
        lamps = [0] * 129
        for i in (2, 4, 5, 8, 11, 13, 14):
            lamps[i] = 3
        lamps[1 if self.mode == "d" else 3] = 1
        if self.idx is not None and (self.entry is None or self.entry in SRC):
            for b in range(8):
                if not (self.mode == "s" and PROTECT.get(self.bus[b], self.name) != self.name):
                    lamps[TAKE[b]] = 1
        for b in range(8):
            owner = PROTECT.get(self.bus[b])
            lamps[PROT[b]] = 0 if owner is None else (7 if owner == self.name else 1)
        v = bytes(((lamps[2 * j + 1] | (lamps[2 * j + 2] << 4)) or 0x88) for j in range(64)) + b"\0"
        s.sendto(cpl.build(6, struct.pack(">HHI", cpl.PID_TALLY, 0, 128) + v), self.addr)

    def button(self, loc):
        if self.area and loc != 3:
            self.area = 0                      # any other key leaves Area mode
        if loc == 1:
            if self.mode != "d":
                self.mode, self.idx, self.entry = "d", None, None
        elif loc == 3:
            if self.mode == "s":               # Src in Src mode toggles Area display (live capture)
                self.area = 0 if self.area else 1
                if self.area:
                    self.refresh()
                    time.sleep(0.3)
                    self.area = 2
            else:
                self.mode, self.idx, self.entry = "s", None, None
        elif loc in PROT:
            d = self.bus[PROT.index(loc)]
            owner = PROTECT.get(d)
            if owner is None:
                PROTECT[d] = self.name
            elif owner == self.name:
                del PROTECT[d]
            for o in panels.values():
                if o is not self and master:
                    o.refresh()
        elif loc in (13, 14):
            self.entry = None if self.entry is None or self.entry in SRC else self.entry
            if self.idx is None:
                self.idx = 0
            else:
                self.idx = (self.idx + (1 if loc == 14 else -1)) % len(self.lst())
        elif loc == 10:                        # CE: delete one keypad character (live behaviour)
            if self.entry is not None and self.entry not in ("SRC-",):
                self.entry = self.entry[:-1] or None
                if self.entry is None:
                    self.idx = None
                elif self.entry in SRC:
                    self.idx = SRC.index(self.entry)
            else:
                self.idx, self.entry = None, None
        elif loc in KEY:
            if self.entry is None and (self.idx is None or self.mode == "s"):
                self.entry = os.environ.get("SIM_PREFIX", "SRC-")   # SIM_PREFIX=VTR: Encore Default keypad set
                self.mode = "s"
            elif self.entry is not None:
                self.entry += KEY[loc]
                if self.entry in SRC:
                    self.idx = SRC.index(self.entry)
        elif loc in TAKE and self.idx is not None and (self.entry is None or self.entry in SRC):
            self.entry = None
            b = TAKE.index(loc)
            if self.mode == "d":
                self.bus[b] = DST[self.idx]
            elif PROTECT.get(self.bus[b], self.name) == self.name:
                xpt[self.bus[b]] = SRC[self.idx]
                takes.append((self.name, self.bus[b], SRC[self.idx]))
                for o in panels.values():
                    if o is not self and master:
                        o.refresh()
        if master:
            self.refresh()


t0 = time.time()
while time.time() - t0 < dur:
    now = time.time()
    for p in panels.values():
        if now - p.last > 0.35:
            s.sendto(cpl.send_event(cpl.EV_POLL), p.addr)
            p.last = now
    try:
        d, (src, sp) = s.recvfrom(4096)
    except socket.timeout:
        continue
    for tok, rid, b in cpl.parse(d):
        addr = reply_addr(src, sp)
        if tok == 0x10:
            name = b[-64:].split(b"\0")[0].decode(errors="replace") if len(b) >= 64 else "?"
            if addr not in panels:
                print(ip, "sign-on", name, "from", src, sp, flush=True)
            panels[addr] = P(addr, name)
            if master:
                panels[addr].refresh()
        elif tok == 5 and addr in panels:
            eid, _, loc = struct.unpack_from(">HHI", b)
            if eid == cpl.EV_BUTTON_DOWN and master:
                panels[addr].button(loc)
print(ip, "TAKES", takes, flush=True)
