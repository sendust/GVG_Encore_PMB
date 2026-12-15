#!/usr/bin/env python3
"""Virtual Encore PMB panel with button control (step 3: load destinations + take).

Signs on like a real PMB, keeps itself online, mirrors the displays/lamps the server sends,
and drives the panel by pressing buttons while watching the Preset display (D1).

Interactive:
  python3 vpanel.py --local-ip 192.168.21.240 --servers 192.168.21.2 192.168.21.3 --name VTEST1
  commands:  show | press <loc> | dest <NAME> | load <bus> <NAME> | take <bus> <SRC> | clear | quit

Scripted (VideoTP layout, then take on bus 0 and restore):
  python3 vpanel.py ... --setup-videotp --take-test 0 SRC-5
"""
import argparse
import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cpl  # noqa: E402

# PMB layout (static analysis, confirmed by capture of VideoTP)
BTN_DEST, BTN_LEVEL, BTN_SRC = 1, 2, 3
BTN_CLEAR, BTN_PREV, BTN_NEXT = 10, 13, 14
_K = [0, 2, 4, 6, 1, 3, 5, 7]                      # bus -> column-wise index
BUS_TAKE = [34 + 2 * k for k in _K]                # bus b Take/Load button
BUS_PROT = [33 + 2 * k for k in _K]                # bus b Prot/Hold button
BUS_SRC_DISP = [3, 7, 11, 15, 5, 9, 13, 17]        # bus b source status display
BUS_DST_DISP = [d + 1 for d in BUS_SRC_DISP]       # bus b destination display
PRESET_DISP = 1
VIDEOTP_DESTS = ["DST-202", "DST-203", "DST-204", "DST-205", "DST-206", "DST-207"]  # buses 0..5


def norm(s):
    return s.strip().upper()


class VPanel:
    def __init__(self, local_ip, servers, name, port=6000, server_port=6000, log_path=None, verbose=False):
        self.servers = list(servers)
        self.server_port = server_port
        self.name = name
        self.verbose = verbose
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((local_ip, port))
        self.sock.settimeout(0.05)
        self.displays, self.lamps = {}, {}
        self.polls = {s: 0 for s in self.servers}
        self.errors = []
        self.cond = threading.Condition()
        self.seq = 0                       # bumps on every display/lamp update
        self.running = True
        self.answer_polls = True
        self.t0 = time.monotonic()
        self.logf = open(log_path or f"vpanel_{name}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl", "w")
        self.rx = threading.Thread(target=self._rx_loop, daemon=True)

    # ---------- infrastructure
    def log(self, kind, **kw):
        rec = {"t": round(time.monotonic() - self.t0, 3), "kind": kind, **kw}
        self.logf.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.logf.flush()

    def send_all(self, data):
        for s in self.servers:
            self.sock.sendto(data, (s, self.server_port))

    def start(self):
        self.rx.start()
        sig = cpl.signon(self.name)
        for _ in range(2):                 # real panel: twice, ~100 ms apart, to every server
            self.send_all(sig)
            self.log("tx_signon")
            time.sleep(0.1)
        if not self.wait_for(lambda: norm(self.displays.get(BUS_DST_DISP[0], "")) not in ("",), 5.0):
            raise RuntimeError(f"no panel data after sign-on; errors={self.errors}")
        time.sleep(0.3)                    # let the initial burst finish

    def stop(self):
        self.answer_polls = False
        self.running = False
        self.rx.join(timeout=1)
        self.log("summary", polls=self.polls, displays=self.displays)

    def _rx_loop(self):
        online = cpl.send_event(cpl.EV_ONLINE)
        while self.running:
            try:
                data, (src, _sport) = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError as ex:
                self.errors.append(str(ex))
                continue
            try:
                msgs = list(cpl.parse(data))
            except ValueError as ex:
                self.log("rx_bad", src=src, err=str(ex), hex=data.hex())
                continue
            for tok, _rid, body in msgs:
                m = cpl.decode_server_msg(tok, body)
                if m["kind"] == "event" and m["id"] == cpl.EV_POLL:
                    self.polls[src] = self.polls.get(src, 0) + 1
                    if self.answer_polls:
                        self.sock.sendto(online, (src, self.server_port))
                    continue
                if m["kind"] == "set" and m["pid"] == cpl.PID_STRING:
                    with self.cond:
                        self.displays[m["device"]] = m["text"]
                        self.seq += 1
                        self.cond.notify_all()
                    self.log("disp", src=src, d=m["device"], text=m["text"])
                    if self.verbose:
                        print(f"   D{m['device']} = {m['text']!r}")
                elif m["kind"] == "set" and m["pid"] == cpl.PID_TALLY:
                    with self.cond:
                        self.lamps = {k: v for k, v in m["lamps"].items() if v}
                        self.seq += 1
                        self.cond.notify_all()
                    self.log("tally", src=src, lamps=self.lamps)
                elif m["kind"] == "set" and m["pid"] == cpl.PID_SIGNON_ERROR:
                    self.errors.append(m.get("text"))
                    self.log("signon_error", src=src, text=m.get("text"))
                    print(f"!! sign-on error from {src}: {m.get('text')!r}")
                else:
                    rec = {k: (v.hex() if isinstance(v, bytes) else v) for k, v in m.items()}
                    rec["msg"] = rec.pop("kind")
                    self.log("rx", src=src, **rec)

    def wait_for(self, pred, timeout):
        end = time.monotonic() + timeout
        with self.cond:
            while not pred():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
        return True

    def settle(self, quiet=0.15, timeout=2.0):
        """wait until no display/lamp update for `quiet` seconds"""
        end = time.monotonic() + timeout
        last = self.seq
        while time.monotonic() < end:
            time.sleep(quiet)
            if self.seq == last:
                return
            last = self.seq

    # ---------- panel actions
    def press(self, loc, hold=0.12):
        self.log("press", loc=loc)
        self.send_all(cpl.send_event(cpl.EV_BUTTON_DOWN, loc))
        time.sleep(hold)
        self.send_all(cpl.send_event(cpl.EV_BUTTON_UP, loc))
        self.settle()

    def preset(self):
        return norm(self.displays.get(PRESET_DISP, ""))

    def _step(self, btn):
        """one scroll press: return as soon as the Preset display changes"""
        before = self.seq
        self.send_all(cpl.send_event(cpl.EV_BUTTON_DOWN, btn))
        time.sleep(0.05)
        self.send_all(cpl.send_event(cpl.EV_BUTTON_UP, btn))
        self.wait_for(lambda: self.seq != before, 1.0)
        time.sleep(0.02)

    @staticmethod
    def _num(name):
        tail = name.rsplit("-", 1)[-1]
        return int(tail) if tail.isdigit() else None

    def select(self, mode_btn, target, max_steps=600):
        """enter Dest/Src mode and scroll the Preset display (D1) to `target` with Next/Prev."""
        target = norm(target)
        if self.lamps.get(mode_btn, 0) != 1 or not self.preset():   # not already in this mode
            self.press(mode_btn)
        if self.preset() == target:
            return True
        cur_n, tgt_n = self._num(self.preset()), self._num(target)
        first = BTN_PREV if (cur_n is not None and tgt_n is not None and tgt_n < cur_n) else BTN_NEXT
        for direction in (first, BTN_PREV if first == BTN_NEXT else BTN_NEXT):
            seen = set()
            for _ in range(max_steps):
                self._step(direction)
                cur = self.preset()
                if cur == target:
                    self.settle()
                    return True
                if cur in seen:            # wrapped around
                    break
                seen.add(cur)
        return False

    def load(self, bus, dst):
        if self.displays.get(BUS_DST_DISP[bus], "").strip().upper() == norm(dst):
            print(f"bus {bus}: {dst} already loaded")
            return True
        if not self.select(BTN_DEST, dst):
            print(f"!! destination {dst} not found by scrolling")
            return False
        self.press(BUS_TAKE[bus])
        ok = self.wait_for(lambda: norm(self.displays.get(BUS_DST_DISP[bus], "")) == norm(dst), 2.0)
        print(f"bus {bus}: load {dst} -> {'OK' if ok else 'FAILED'} (D{BUS_DST_DISP[bus]}={self.displays.get(BUS_DST_DISP[bus])!r})")
        return ok

    def take(self, bus, src, confirm=True):
        """Take `src` on `bus`. Returns (ok, source_before_take).
        Source status displays are blank in Dest mode, so the current source is read
        only after entering Src mode."""
        if not norm(src):
            print("!! empty source name - refusing")
            return False, None
        dst = self.displays.get(BUS_DST_DISP[bus], "?").strip()
        if not self.select(BTN_SRC, src):
            print(f"!! source {src} not found by scrolling")
            return False, None
        cur = self.displays.get(BUS_SRC_DISP[bus], "").strip()
        if not cur:
            print(f"!! cannot read current source of bus {bus} - refusing")
            return False, None
        if confirm:
            ans = input(f"TAKE {src} -> {dst} (now {cur}) on bus {bus}? [y/N] ")
            if ans.strip().lower() != "y":
                print("skipped")
                return False, cur
        if self.lamps.get(BUS_TAKE[bus], 0) == 0:
            print(f"!! Take lamp {BUS_TAKE[bus]} is off - not pressing")
            return False, cur
        self.log("take", bus=bus, dst=dst, src=src, before=cur)
        self.press(BUS_TAKE[bus])
        ok = self.wait_for(lambda: norm(self.displays.get(BUS_SRC_DISP[bus], "")) == norm(src), 3.0)
        print(f"bus {bus}: TAKE {src} -> {dst} (was {cur}) : {'OK' if ok else 'NOT CONFIRMED'} "
              f"(D{BUS_SRC_DISP[bus]}={self.displays.get(BUS_SRC_DISP[bus])!r})")
        return ok, cur

    def clear(self):
        self.press(BTN_CLEAR)
        self.press(BTN_CLEAR)

    def show(self):
        print(f"  preset D1={self.displays.get(1, '')!r}  D2={self.displays.get(2, '')!r}")
        for b in range(8):
            print(f"  bus {b}: {self.displays.get(BUS_DST_DISP[b], ''):8} <- {self.displays.get(BUS_SRC_DISP[b], ''):8}"
                  f"  take-lamp({BUS_TAKE[b]})={self.lamps.get(BUS_TAKE[b], 0)} prot-lamp({BUS_PROT[b]})={self.lamps.get(BUS_PROT[b], 0)}")
        print(f"  polls={self.polls}")


def repl(p):
    print("commands: show | press <loc> | dest <NAME> | src <NAME> | load <bus> <NAME> | take <bus> <SRC> | clear | quit")
    while True:
        try:
            line = input("vpanel> ").split()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        c, a = line[0].lower(), line[1:]
        try:
            if c == "show":
                p.show()
            elif c == "press":
                p.press(int(a[0]))
                p.show()
            elif c == "dest":
                print("found" if p.select(BTN_DEST, a[0]) else "not found")
            elif c == "src":
                print("found" if p.select(BTN_SRC, a[0]) else "not found")
            elif c == "load":
                p.load(int(a[0]), a[1])
            elif c == "take":
                p.take(int(a[0]), a[1])
            elif c == "clear":
                p.clear()
            elif c in ("quit", "exit", "q"):
                return
            else:
                print("?")
        except (IndexError, ValueError) as ex:
            print(f"bad command: {ex}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local-ip", required=True)
    ap.add_argument("--servers", nargs="+", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--port", type=int, default=6000)
    ap.add_argument("--setup-videotp", action="store_true", help="load DST-202..207 onto buses 0..5")
    ap.add_argument("--take-test", nargs=2, metavar=("BUS", "SRC"),
                    help="take SRC on BUS, verify, then take the original source back")
    ap.add_argument("--take", nargs=2, metavar=("BUS", "SRC"), help="single take, no restore")
    ap.add_argument("--yes", action="store_true", help="do not ask before each take")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    p = VPanel(a.local_ip, a.servers, a.name, port=a.port, verbose=a.verbose)
    print(f"[vpanel] {a.name} signing on from {a.local_ip}:{a.port} to {a.servers}")
    try:
        p.start()
        p.show()
        if a.setup_videotp:
            for bus, dst in enumerate(VIDEOTP_DESTS):
                p.load(bus, dst)
            p.clear()
            p.show()
        if a.take_test:
            bus, src = int(a.take_test[0]), a.take_test[1]
            ok, original = p.take(bus, src, confirm=not a.yes)
            if ok and original and norm(original) != norm(src):
                time.sleep(2)
                print(f"restoring original source {original!r}")
                p.take(bus, original, confirm=not a.yes)
            p.clear()
            p.show()
        if a.take:
            p.take(int(a.take[0]), a.take[1], confirm=not a.yes)
            p.clear()
            p.show()
        if not (a.setup_videotp or a.take_test or a.take):
            repl(p)
    except KeyboardInterrupt:
        print("\n[vpanel] interrupted")
    finally:
        p.stop()
        print(f"[vpanel] stopped. polls={p.polls}  (servers drop the panel ~2 s after the last answer)")


if __name__ == "__main__":
    main()
