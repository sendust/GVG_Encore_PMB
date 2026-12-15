"""Asyncio virtual Encore PMB panel.

One VirtualPanel = one Encore panel sign-on (unique name) on its own UDP port.
Behaviour verified against the live system on 2026-12-14 (see ../PROTOCOL.md 6-1..6-3).
"""
import asyncio
import collections
import logging
import time

import cpl

log = logging.getLogger("panel")

# PMB layout
BTN_DEST, BTN_SRC, BTN_CLEAR, BTN_PREV, BTN_NEXT = 1, 3, 10, 13, 14
_K = [0, 2, 4, 6, 1, 3, 5, 7]
BUS_TAKE = [34 + 2 * k for k in _K]
BUS_PROT = [33 + 2 * k for k in _K]     # Prot/Hold: toggles protect (own = blinking lamp, others' = steady)
BUS_SRC_DISP = [3, 7, 11, 15, 5, 9, 13, 17]
BUS_DST_DISP = [d + 1 for d in BUS_SRC_DISP]
PRESET = 1
MODE_DISP = 2
DEST_MODE_TEXT = "^_DEST_^"
# Pressing Src while already in Src mode puts the panel in Area display mode (live capture 2026-12-14):
# every bus shows "SrcArea=" / "DstArea=", then the area values (e.g. "256 SUB"), until Src is pressed again.
AREA_LABELS = ("SRCAREA=", "DSTAREA=")

POLL_TIMEOUT = 5.0          # no poll from any server for this long -> sign on again
HOLD = 0.08                 # button hold time (real panel: 50..150 ms)
STEP_HOLD = 0.01            # hold for fast Next/Prev/CE steps


def norm(s):
    return (s or "").strip().upper()


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, panel):
        self.panel = panel

    def datagram_received(self, data, addr):
        self.panel._on_datagram(data, addr)

    def error_received(self, exc):
        log.warning("%s: UDP error %s", self.panel.name, exc)


class VirtualPanel:
    def __init__(self, pcfg, gcfg, emit):
        """pcfg: panel dict from config; gcfg: global config dict; emit(panel, kind, data): event sink"""
        self.cfg = pcfg
        self.g = gcfg
        self.emit = emit
        self.name = pcfg["name"]
        self.route = pcfg["route"]
        enc = gcfg["encore"]
        self.servers = [s for s in (enc.get("primary"), enc.get("backup")) if s]
        self.server_port = int(enc.get("port", 6000))
        self.local_ip = pcfg.get("local_ip") or gcfg["local_ip"]
        self.port = int(pcfg["port"])
        self.transports = []
        self.displays = {}
        self.lamps = {}
        self.last_poll = {s: 0.0 for s in self.servers}
        self.cond = asyncio.Condition()
        self.seq = 0
        self.lock = asyncio.Lock()          # one panel operation at a time
        self.state = "stopped"              # stopped | signing-on | loading | ready | offline | error
        self.state_detail = ""
        self.src_by_dst = {}                # last known source per destination
        self.prev_by_dst = {}               # source before the last successful take from this backend
        self.prot_until = {}                # dst -> epoch: web-UI protect is released automatically then
        self.signon_error = ""
        self.task = None
        self.logbuf = collections.deque(maxlen=300)
        self._loop = None
        self.scan = {"running": False}       # progress of an admin list scan
        self.keypad_ok = True                # False once the panel's keypad set turns out not to be ours
        self.order = {"src": [], "dst": []}  # scanned name lists, used to pick the shorter scroll direction
        self.area_mode = False
        self.bus_map = {}                    # dst -> bus, last seen while not in Area mode
        self.seen_at = {}                    # dst -> epoch when its source was last read from a bus display
        self.bus_used = [0.0] * 8            # monotonic time a bus was last loaded/used (LRU for off-bus dsts)
        self.last_op = 0.0                   # monotonic time of the last user operation
        self._last_refresh = 0.0
        self.prot_by_dst = {}                # dst -> raw Prot/Hold lamp value (0 = not protected)
        self.my_protect = set()              # destinations protected by this panel
        # Prot lamp value of our own protect (blinking). Live 2026-12-14: own = 7, other panel's = 1.
        self.own_prot_lamps = set(gcfg.get("own_protect_lamps", [7]))

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        self._loop = asyncio.get_running_loop()
        self.task = asyncio.ensure_future(self._supervise())

    async def _bind(self):
        ports = [self.port] if self.port == self.server_port else [self.port, self.port + 1]
        try:
            for p in ports:
                tr, _ = await self._loop.create_datagram_endpoint(
                    lambda: _Proto(self), local_addr=(self.local_ip, p))
                self.transports.append(tr)
        except OSError:
            self._close()
            raise
        self.event("info", f"UDP {self.local_ip}:{'/'.join(map(str, ports))} -> {self.servers}")

    def _close(self):
        for tr in self.transports:
            tr.close()
        self.transports = []

    async def stop(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        self._close()
        await asyncio.sleep(0.05)            # let the loop release the UDP ports
        self._set_state("stopped")

    def event(self, level, text, **extra):
        rec = {"t": time.time(), "level": level, "text": text, **extra}
        self.logbuf.append(rec)
        log.log(logging.WARNING if level in ("warn", "error") else logging.INFO, "[%s] %s", self.route, text)
        self.emit(self, "log", rec)

    def _set_state(self, st, detail=""):
        if (st, detail) != (self.state, self.state_detail):
            self.state, self.state_detail = st, detail
            self.emit(self, "state", self.snapshot())

    # ------------------------------------------------------------------ UDP
    def _send_all(self, data):
        if not self.transports:
            return
        for s in self.servers:
            self.transports[0].sendto(data, (s, self.server_port))

    def _on_datagram(self, data, addr):
        src = addr[0]
        try:
            msgs = list(cpl.parse(data))
        except ValueError:
            return
        changed = False
        for tok, _rid, body in msgs:
            m = cpl.decode_server_msg(tok, body)
            if m["kind"] == "event" and m["id"] == cpl.EV_POLL:
                self.last_poll[src] = time.monotonic()
                self.transports[0].sendto(cpl.send_event(cpl.EV_ONLINE), (src, self.server_port))
                continue
            if m["kind"] != "set":
                continue
            if m["pid"] == cpl.PID_STRING:
                self.displays[m["device"]] = m["text"]
                changed = True
            elif m["pid"] == cpl.PID_TALLY:
                self.lamps = {k: v for k, v in m["lamps"].items() if v}
                changed = True
            elif m["pid"] == cpl.PID_SIGNON_ERROR:
                self.signon_error = m.get("text", "")
                self.event("error", f"sign-on refused by {src}: {self.signon_error}")
        if changed:
            self.seq += 1
            self._update_bus_state()
            asyncio.ensure_future(self._notify())

    async def _notify(self):
        async with self.cond:
            self.cond.notify_all()

    def _update_bus_state(self):
        bus_txt = [norm(self.displays.get(BUS_SRC_DISP[b])) for b in range(8)] + \
                  [norm(self.displays.get(BUS_DST_DISP[b])) for b in range(8)]
        if any(t in AREA_LABELS for t in bus_txt):
            self.area_mode = True
        elif self.area_mode and any(norm(d) in bus_txt for d in self.cfg.get("dsts", [])):
            self.area_mode = False
        changed = False
        prot = {}
        assigned = {norm(d) for d in self.cfg.get("dsts", [])}
        for b in range(8):
            dst = norm(self.displays.get(BUS_DST_DISP[b]))
            if dst in assigned and not self.area_mode:
                prot[dst] = self.lamps.get(BUS_PROT[b], 0)
                for d in [d for d, bb in self.bus_map.items() if bb == b and d != dst]:
                    del self.bus_map[d]
                self.bus_map[dst] = b
        if prot != {k: v for k, v in self.prot_by_dst.items() if k in prot}:
            self.prot_by_dst.update(prot)
            changed = True
        if not self.area_mode and self.displays.get(MODE_DISP, "").strip() != DEST_MODE_TEXT:
            srcs = set(self.order.get("src") or [])
            for b in range(8):
                dst = norm(self.displays.get(BUS_DST_DISP[b]))
                src = norm(self.displays.get(BUS_SRC_DISP[b]))
                if not dst or not src or "=" in src:
                    continue
                if srcs and src not in srcs:             # not a source name (area value, message ...)
                    if src != getattr(self, "_last_odd", None):
                        self._last_odd = src
                        log.info("[%s] bus %d display %r is not a source name - ignored", self.route, b, src)
                    continue
                self.seen_at[dst] = time.time()
                if self.src_by_dst.get(dst) != src:
                    self.src_by_dst[dst] = src
                    changed = True
        if changed:
            self.emit(self, "state", self.snapshot())

    async def wait_for(self, pred, timeout):
        end = time.monotonic() + timeout
        async with self.cond:
            while not pred():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                try:
                    await asyncio.wait_for(self.cond.wait(), left)
                except asyncio.TimeoutError:
                    return pred()
        return True

    async def settle(self, quiet=0.15, timeout=2.0):
        end = time.monotonic() + timeout
        last = self.seq
        while time.monotonic() < end:
            await asyncio.sleep(quiet)
            if self.seq == last:
                return
            last = self.seq

    def online(self):
        now = time.monotonic()
        return {s: (now - t) < 2.5 for s, t in self.last_poll.items()}

    # ------------------------------------------------------------------ supervision
    async def _supervise(self):
        while True:
            try:
                if not self.transports:
                    try:
                        await self._bind()
                    except OSError as ex:
                        hint = (f" - add it: sudo ip addr add {self.local_ip}/24 dev <Encore NIC>"
                                if ex.errno == 99 else "")
                        self.event("error", f"cannot open UDP {self.local_ip}:{self.port}: {ex}{hint}")
                        self._set_state("error", f"UDP {self.port}: {ex.strerror}")
                        await asyncio.sleep(5.0)
                        continue
                await self._signon_and_prepare()
                while True:
                    await asyncio.sleep(1.0)
                    if time.monotonic() - max(self.last_poll.values() or [0]) > POLL_TIMEOUT:
                        self.event("warn", "no poll from Encore servers - signing on again")
                        self._set_state("offline", "no poll")
                        break
                    self.emit(self, "status", self.status())
                    age = float(self.g.get("offbus_refresh_sec", 300))
                    if (age > 0 and len(self.cfg.get("dsts", [])) > 8
                            and time.monotonic() - self.last_op > 20 and time.monotonic() - self._last_refresh > 3):
                        self._last_refresh = time.monotonic()
                        await self.refresh_offbus(age)
            except asyncio.CancelledError:
                raise
            except RuntimeError as ex:              # expected (no answer etc.): no traceback
                self.event("warn", f"sign-on failed: {ex} - retrying")
                self._set_state("offline", str(ex))
            except Exception as ex:                 # keep the panel alive whatever happens
                log.exception("panel %s", self.route)
                self.event("error", f"panel error: {ex}")
                self._set_state("error", str(ex))
            await asyncio.sleep(3.0)

    async def _signon_and_prepare(self):
        self._set_state("signing-on")
        self.signon_error = ""
        self.displays.clear()
        sig = cpl.signon(self.name)
        start_seq = self.seq
        for _ in range(2):
            self._send_all(sig)
            await asyncio.sleep(0.1)
        ok = await self.wait_for(lambda: self.seq != start_seq and norm(self.displays.get(BUS_DST_DISP[0])), 5.0)
        if not ok:
            raise RuntimeError(self.signon_error or "no answer to sign-on")
        await self.settle(0.3, 3.0)
        self.event("info", f"signed on as {self.name}")
        if self.cfg.get("load_buses", True) and self.cfg.get("dsts"):
            self._set_state("loading", "loading destinations onto buses")
            async with self.lock:
                for b, dst in enumerate(self.cfg["dsts"][:8]):
                    if not await self._load(b, dst):
                        self.event("warn", f"bus {b}: could not load {dst}")
                    self.bus_used[b] = time.monotonic()
                await self._clear()
                await self._enter_src_mode()
        self._set_state("ready")

    # ------------------------------------------------------------------ button primitives
    async def press(self, loc, hold=HOLD, settle=True):
        self._send_all(cpl.send_event(cpl.EV_BUTTON_DOWN, loc))
        await asyncio.sleep(hold)
        self._send_all(cpl.send_event(cpl.EV_BUTTON_UP, loc))
        if settle:
            await self.settle()

    async def _step(self, loc):
        """One Next/Prev/CE press. The server acts on button-down (capture: display ~7 ms later), so the hold is
        short; wait for the Preset display itself, not just any update (a tally update would let us run ahead)."""
        before = self.preset()
        await self.press(loc, hold=STEP_HOLD, settle=False)
        await self.wait_for(lambda: self.preset() != before, 1.0)

    def preset(self):
        return norm(self.displays.get(PRESET))

    async def _clear(self, max_presses=10):
        """CE/Clear deletes one keypad character at a time (live: SRC-31 -> SRC-3 -> empty), so press until empty."""
        for _ in range(max_presses):
            if not self.preset():
                break
            await self._step(BTN_CLEAR)
        await self.settle(0.1, 1.0)

    async def _leave_area_mode(self):
        if self.area_mode:
            self.event("info", "panel is in Area display mode - pressing Src to leave it")
            await self.press(BTN_SRC)
            await self.wait_for(lambda: not self.area_mode, 2.0)

    async def _enter_src_mode(self):
        # never press Src while already in Src mode: that toggles Area display mode
        await self._leave_area_mode()
        if self.lamps.get(BTN_SRC) != 1 or self.displays.get(MODE_DISP, "").strip() == DEST_MODE_TEXT:
            await self.press(BTN_SRC)

    @staticmethod
    def _num(name):
        tail = name.rsplit("-", 1)[-1]
        return int(tail) if tail.isdigit() else None

    async def _scroll_to(self, target, kind, max_steps=2000):
        if self.preset() == target:
            return True
        names = self.order.get(kind) or []
        if not self.preset() and target in names:
            await self._step(BTN_NEXT)            # empty preset: one step shows a name, then pick the short way
            if self.preset() == target:
                await self.settle()
                return True
        if self.preset() in names and target in names:
            fwd = (names.index(target) - names.index(self.preset())) % len(names)
            first = BTN_NEXT if fwd <= len(names) - fwd else BTN_PREV
        else:
            cur_n, tgt_n = self._num(self.preset()), self._num(target)
            first = BTN_PREV if (cur_n is not None and tgt_n is not None and tgt_n < cur_n) else BTN_NEXT
        for direction in (first, BTN_NEXT if first == BTN_PREV else BTN_PREV):
            seen = set()
            for _ in range(max_steps):
                await self._step(direction)
                cur = self.preset()
                if cur == target:
                    await self.settle()
                    return True
                if cur in seen:
                    break
                seen.add(cur)
        return False

    async def _keypad_to(self, target):
        kp = self.g.get("keypad") or {}
        prefix = norm(kp.get("prefix"))
        if not kp.get("enabled") or not self.keypad_ok or not prefix or not target.startswith(prefix):
            return False
        suffix = target[len(prefix):]
        digits = kp.get("digits", {})
        if not suffix or any(c not in digits for c in suffix):
            return False
        await self._clear()
        await self._enter_src_mode()
        trace = []

        async def key(loc, expect):
            before = self.preset()
            t0 = time.monotonic()
            await self.press(loc, hold=0.05, settle=False)
            # wait for the Preset display itself (a tally update alone does not mean the key was handled)
            await self.wait_for(lambda: self.preset() != before, 1.0)
            if self.preset() != expect:
                await self.settle(0.1, 1.0)
            trace.append(f"{loc}:{self.preset() or '_'}({(time.monotonic() - t0) * 1000:.0f}ms)")
            return self.preset() == expect

        ok = await key(int(kp["prefix_key"]), prefix)
        if not ok and self.preset() and not self.preset().startswith(prefix[:1]):
            # e.g. "VTR": the panel uses another keypad set (Encore Default.tpl = Default, VideoTP = SBS)
            self.keypad_ok = False
            self.event("warn", f"keypad prefix key gives {self.preset()!r}, not {prefix!r}: this panel's Encore "
                               f"config uses another keypad set - keypad disabled for {self.name}, using scroll")
            await self._clear()
            return False
        if ok:
            await asyncio.sleep(0.15)             # let the panel server leave the prefix stage
            typed = prefix
            for c in suffix:
                typed += c
                if not await key(int(digits[c]), typed):
                    ok = False
                    break
        ok = ok and self.preset() == target
        if not ok:
            self.event("warn", f"keypad entry of {target} failed: {' '.join(trace)} - falling back to scroll")
        return ok

    async def _select_source(self, target):
        await self._enter_src_mode()
        if self.preset() == target:
            return True
        if await self._keypad_to(target):
            return True
        await self._clear()                   # leave any half-typed keypad entry
        await self._enter_src_mode()
        return await self._scroll_to(target, "src")

    async def _load(self, bus, dst):
        dst = norm(dst)
        if norm(self.displays.get(BUS_DST_DISP[bus])) == dst:
            return True
        await self._leave_area_mode()
        if self.lamps.get(BTN_DEST) != 1 or self.displays.get(MODE_DISP, "").strip() != DEST_MODE_TEXT:
            await self.press(BTN_DEST)
        if not await self._scroll_to(dst, "dst"):
            return False
        await self.press(BUS_TAKE[bus])
        return await self.wait_for(lambda: norm(self.displays.get(BUS_DST_DISP[bus])) == dst, 2.0)

    def _pick_bus(self):
        """Bus to reuse for an off-bus destination: one that holds no assigned dst, else least recently used."""
        assigned = {norm(d) for d in self.cfg.get("dsts", [])}
        free = [b for b in range(8) if norm(self.displays.get(BUS_DST_DISP[b])) not in assigned]
        pool = free or list(range(8))
        return min(pool, key=lambda b: self.bus_used[b])

    async def _ensure_bus(self, dst):
        """Return the bus holding dst, loading it onto a bus first if needed (None if it cannot be loaded)."""
        bus = self.bus_of(dst)
        if bus is not None:
            self.bus_used[bus] = time.monotonic()
            return bus
        bus = self._pick_bus()
        old = norm(self.displays.get(BUS_DST_DISP[bus])) or "-"
        t0 = time.monotonic()
        ok = await self._load(bus, dst)
        if not ok:
            await self._clear()
            await self._enter_src_mode()
            self.event("error", f"could not load {dst} onto bus {bus}")
            return None
        self.bus_used[bus] = time.monotonic()
        await self._clear()
        await self._enter_src_mode()                      # status displays show sources only in Src mode
        await self.wait_for(lambda: bool(norm(self.displays.get(BUS_SRC_DISP[bus]))), 2.0)
        self._update_bus_state()
        self.event("info", f"{dst} loaded onto bus {bus} (was {old}) in {time.monotonic() - t0:.1f}s")
        return bus

    async def refresh_offbus(self, max_age):
        """While idle, load the stalest off-bus destination onto a bus to read its current source."""
        if self.state != "ready" or self.lock.locked() or self.scan.get("running"):
            return
        now = time.time()
        stale = [norm(d) for d in self.cfg.get("dsts", [])
                 if self.bus_of(d) is None and now - self.seen_at.get(norm(d), 0) > max_age]
        if not stale:
            return
        dst = min(stale, key=lambda d: self.seen_at.get(d, 0))
        async with self.lock:
            if await self._ensure_bus(dst) is not None:
                self.emit(self, "state", self.snapshot())

    # ------------------------------------------------------------------ public operations
    def bus_of(self, dst):
        dst = norm(dst)
        for b in range(8):
            if norm(self.displays.get(BUS_DST_DISP[b])) == dst:
                return b
        return self.bus_map.get(dst) if self.area_mode else None

    async def take(self, dst, src):
        """Take src -> dst. Returns dict(ok, before, after, error)."""
        dst, src = norm(dst), norm(src)
        if dst not in [norm(d) for d in self.cfg.get("dsts", [])]:
            return {"ok": False, "error": "destination not assigned to this panel"}
        if self.state != "ready":
            return {"ok": False, "error": f"panel not ready ({self.state})"}
        async with self.lock:
            self.last_op = time.monotonic()
            await self._leave_area_mode()
            bus = await self._ensure_bus(dst)
            if bus is None:
                return {"ok": False, "error": f"could not load {dst} onto a panel bus"}
            if not await self._select_source(src):
                await self._clear()
                return {"ok": False, "error": f"source {src} not found on panel"}
            before = norm(self.displays.get(BUS_SRC_DISP[bus]))
            if self.lamps.get(BUS_TAKE[bus], 0) == 0:
                await self._clear()
                return {"ok": False, "error": "take button not active (destination protected?)", "before": before}
            await self.press(BUS_TAKE[bus])
            ok = await self.wait_for(lambda: norm(self.displays.get(BUS_SRC_DISP[bus])) == src, 3.0)
            after = norm(self.displays.get(BUS_SRC_DISP[bus]))
            if ok and before and before != after:
                self.prev_by_dst[dst] = before
            await self._clear()
            await self._enter_src_mode()
            self._update_bus_state()
            self.emit(self, "state", self.snapshot())
            return {"ok": ok, "before": before, "after": after,
                    "error": "" if ok else "router did not confirm the take"}

    def protect_state(self, dst):
        lamp = self.prot_by_dst.get(norm(dst), 0)
        if not lamp:
            return "none"
        if norm(dst) in self.my_protect or lamp in self.own_prot_lamps:
            return "mine"
        return "other"

    async def protect(self, dst, on):
        """Toggle the bus Prot/Hold button so that dst ends up protected (on) or not."""
        dst = norm(dst)
        if dst not in [norm(d) for d in self.cfg.get("dsts", [])]:
            return {"ok": False, "error": "destination not assigned to this panel"}
        if self.state != "ready":
            return {"ok": False, "error": f"panel not ready ({self.state})"}
        async with self.lock:
            self.last_op = time.monotonic()
            await self._leave_area_mode()
            bus = await self._ensure_bus(dst)
            if bus is None:
                return {"ok": False, "error": f"could not load {dst} onto a panel bus"}
            before = self.protect_state(dst)
            if (before != "none") == on:
                return {"ok": True, "state": before, "note": "already " + ("protected" if on else "unprotected")}
            if not on and before == "other":
                return {"ok": False, "state": before, "error": "protected by another panel"}
            lamp0 = self.lamps.get(BUS_PROT[bus], 0)
            if on:
                self.my_protect.add(dst)          # before the press: the lamp update must already show "mine"
            await self.press(BUS_PROT[bus])
            await self.wait_for(lambda: self.lamps.get(BUS_PROT[bus], 0) != lamp0, 2.0)
            lamp1 = self.lamps.get(BUS_PROT[bus], 0)
            if on and lamp1 and lamp1 != 1:
                self.own_prot_lamps.add(lamp1)
            if not lamp1:
                self.my_protect.discard(dst)
            self.event("info", f"{dst} Prot lamp {lamp0} -> {lamp1}")
            self._update_bus_state()
            self.emit(self, "state", self.snapshot())
            ok = bool(lamp1) == on
            return {"ok": ok, "state": self.protect_state(dst), "lamp": lamp1,
                    "error": "" if ok else "protect lamp did not change (Protect disabled in panel config?)"}

    async def enumerate(self, mode):
        """Scroll through the whole source ('src') or destination ('dst') list."""
        if self.state != "ready":
            raise RuntimeError(f"panel not ready ({self.state})")
        async with self.lock:
            await self._clear()
            if mode == "src":
                await self._enter_src_mode()
            else:
                await self._leave_area_mode()
                if self.displays.get(MODE_DISP, "").strip() != DEST_MODE_TEXT:
                    await self.press(BTN_DEST)
            names, seen = [], set()
            cur = self.preset()
            t0 = time.monotonic()
            slow = 0                                  # steps where the Preset display did not change within 1 s
            self.scan = {"kind": mode, "count": 0, "elapsed": 0.0, "slow": 0, "cancel": False, "running": True,
                         "complete": False}
            try:
                for _ in range(5000):
                    if cur and cur not in seen:
                        names.append(cur)
                        seen.add(cur)
                        if len(names) % 50 == 0:
                            self.event("info", f"scan {mode}: {len(names)} names, {time.monotonic() - t0:.0f}s, "
                                               f"slow steps {slow}, last {cur}")
                    elif cur in seen:
                        self.scan["complete"] = True      # wrapped around to a name already seen: full list
                        break
                    if self.scan["cancel"]:
                        self.event("warn", f"scan {mode} cancelled by admin after {len(names)} names")
                        break
                    if slow >= 10 and slow * 2 > len(names) + 10:
                        self.event("error", f"scan {mode} stopped: Next does not change the Preset display "
                                            f"({slow} slow steps, preset {cur!r}, mode {self.displays.get(MODE_DISP, '')!r})")
                        break
                    before = cur
                    ts = time.monotonic()
                    await self._step(BTN_NEXT)
                    cur = self.preset()
                    if cur == before or time.monotonic() - ts > 0.9:
                        slow += 1
                    self.scan.update(count=len(names), elapsed=time.monotonic() - t0, slow=slow)
            finally:
                self.scan["running"] = False
            self.event("info", f"scan {mode} finished: {len(names)} names in {time.monotonic() - t0:.1f}s "
                               f"(slow steps {slow})")
            await self._clear()
            await self._enter_src_mode()
        return names

    # ------------------------------------------------------------------ views
    def status(self):
        return {"route": self.route, "state": self.state, "detail": self.state_detail,
                "servers": {s: v for s, v in self.online().items()}}

    def snapshot(self):
        buses = []
        for d in self.cfg.get("dsts", []):
            nd = norm(d)
            buses.append({"dst": nd, "src": self.src_by_dst.get(nd, ""), "bus": self.bus_of(nd),
                          "protect": self.protect_state(nd), "prot_lamp": self.prot_by_dst.get(nd, 0),
                          "prev": self.prev_by_dst.get(nd, ""),
                          "prot_until": self.prot_until.get(nd) if self.protect_state(nd) == "mine" else None,
                          "seen": self.seen_at.get(nd)})
        return {"route": self.route, "name": self.name, "state": self.state, "detail": self.state_detail,
                "buses": buses, "servers": self.online()}
