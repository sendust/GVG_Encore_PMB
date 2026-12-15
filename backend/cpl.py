"""Encore CPL (control panel link) codec — derived from static analysis of Encore V1.8.1.

All multi-byte fields are big-endian. See PROTOCOL.md for evidence and open questions.
Not yet verified against live traffic.
"""
import struct

CPL_VERSION = 2
SERVER_PORT = 6000          # panel server listens here
PANEL_PORT_MIN, PANEL_PORT_MAX = 6003, 6260   # panel source port; server replies to port+1

# message tokens
TOK_SEND_EVENT = 0x05
TOK_SET = 0x06
TOK_SUBSCRIBE = 0x08
TOK_ISSUE = 0x10
TOK_RETURN_CODE = 0x11

# event ids (SendEvent)
EV_ONLINE = 0x002C       # panel -> server, keep-alive / poll answer
EV_BUTTON_DOWN = 0x044D  # panel -> server, device = button location
EV_BUTTON_UP = 0x044E
EV_KNOB = 0x0450         # panel -> server, device = signed int32 delta
EV_SHOW_IP = 0x0462      # server -> panel
EV_POLL = 0x0492         # server -> panel

# param ids
PID_SIGNON = 0x2011          # Issue article, panel -> server (SSignOnInfo, type 0x14)
PID_STRING = 0x200B          # Set, server -> panel, device = display number
PID_TALLY = 0x200D           # Set, server -> panel, device = 128, 64-byte nibble map
PID_BACKLIGHT = 0x204D
PID_LAMP_INTENSITY = 0x204E
PID_DISPLAY_INTENSITY = 0x204F
PID_BLINK_RATE = 0x2051
PID_RENAME = 0x1211
PID_SERVER_VERSION = 0x1F46
PID_SIGNON_ERROR = 0x1F47

PANEL_TYPE_RPMB = 0x0028     # hardware PMB; 0x8000 bit = soft panel (license-checked, avoid)

HDR = struct.Struct(">HHHHI")


def build(token, payload, return_id=0):
    hdr4 = (CPL_VERSION, token, return_id, len(payload))
    return HDR.pack(*hdr4, sum(hdr4)) + payload


def parse(datagram):
    """Yield (token, return_id, payload) for each CPL message in a datagram."""
    off = 0
    while off + HDR.size <= len(datagram):
        ver, tok, rid, ln, ck = HDR.unpack_from(datagram, off)
        if ver != CPL_VERSION or ck != (ver + tok + rid + ln) & 0xFFFFFFFF:
            raise ValueError(f"bad CPL header at {off}: ver={ver} ck={ck:#x}")
        body = datagram[off + HDR.size: off + HDR.size + ln]
        if len(body) < ln:
            raise ValueError("truncated CPL message")
        yield tok, rid, body
        off += HDR.size + ln


def send_event(event_id, device=0):
    return build(TOK_SEND_EVENT, struct.pack(">HHI", event_id, 0, device & 0xFFFFFFFF))


def signon(name, panel_type=PANEL_TYPE_RPMB, instance=0, rqst_id=1, serial=1):
    raw = name.encode("ascii")
    if not 0 < len(raw) <= 8:
        raise ValueError("panel name must be 1..8 ASCII chars")
    info = struct.pack(">I", panel_type) + raw.ljust(64, b"\0")          # SSignOnInfo, 68 bytes
    article = struct.pack(">HHIHH", PID_SIGNON, 0, instance, len(info), 0x14) + info
    issue = struct.pack(">HHHH", rqst_id, serial, 3, 1) + article         # serviceID 3 = param service
    return build(TOK_ISSUE, issue)


def decode_server_msg(token, body):
    """Decode a server->panel message into a dict."""
    if token == TOK_SEND_EVENT:
        eid, _, dev = struct.unpack_from(">HHI", body)
        return {"kind": "event", "id": eid, "device": dev, "data": body[8:]}
    if token == TOK_SET:
        pid, _, dev = struct.unpack_from(">HHI", body)
        val = body[8:]
        msg = {"kind": "set", "pid": pid, "device": dev, "raw": val}
        if pid == PID_STRING:
            # displays are 8 chars; an 8-char text arrives without NUL and with server garbage after it
            msg["text"] = val.split(b"\0", 1)[0][:8].decode("latin1")
        elif pid in (PID_RENAME, PID_SERVER_VERSION, PID_SIGNON_ERROR):
            msg["text"] = val.split(b"\0", 1)[0].decode("latin1")
        elif pid == PID_TALLY:
            msg["lamps"] = decode_tally(val)
        elif len(val) >= 2:
            msg["value"] = struct.unpack_from(">H", val)[0]
        return msg
    if token == TOK_RETURN_CODE:
        return {"kind": "return_code", "result": struct.unpack_from(">i", body)[0]}
    return {"kind": "unknown", "token": token, "raw": body}


def decode_tally(val):
    """64 bytes -> {lamp_no(1..128): 4-bit state}. 0x88 is the stand-in for an all-zero byte."""
    lamps = {}
    for j, b in enumerate(val[:64]):
        if b == 0x88:
            b = 0x00
        lamps[2 * j + 1] = b & 0x0F
        lamps[2 * j + 2] = b >> 4
    return lamps


if __name__ == "__main__":
    # offline self-test
    s = signon("PMB_TEMP")
    assert len(s) == 12 + 88, len(s)
    [(tok, rid, body)] = list(parse(s))
    assert tok == TOK_ISSUE and rid == 0 and len(body) == 88
    poll = send_event(EV_POLL)
    assert decode_server_msg(*list(parse(poll))[0][::2]) == {"kind": "event", "id": EV_POLL, "device": 0, "data": b""}
    two = send_event(EV_BUTTON_DOWN, 34) + send_event(EV_BUTTON_UP, 34)
    assert [decode_server_msg(t, b)["device"] for t, _, b in parse(two)] == [34, 34]
    tally = build(TOK_SET, struct.pack(">HHI", PID_TALLY, 0, 128) + bytes([0x88, 0x21] + [0x88] * 62) + b"\0")
    lamps = decode_server_msg(*list(parse(tally))[0][::2])["lamps"]
    assert lamps[1] == 0 and lamps[3] == 1 and lamps[4] == 2
    print("signon :", s.hex())
    print("poll   :", poll.hex())
    print("online :", send_event(EV_ONLINE).hex())
    print("self-test OK")
