# 20 - Outbound: what the panel server (CapCPLProxy_Actor) sends to a CPL panel

Scope: CapCPLProxy_Actor transitions and the send path. All multi-byte wire fields are **big-endian**.
Legend: [C] = confirmed from disassembly, [I] = inferred.

## 0. Send path and the two payload formats

Two paths:
- **SendEvent (token 5)**: `sendEventMessage(CSendEvent&)` @e34600 calls the virtual function at vtable slot +0x30 of `m_poCCPLClient` (actor+0x48).
  That function is `CCPLClient::sendCPLSendEvent(Us eid, CDeviceID, const sockaddr_in*, short commType, bool needReturn)` @1366260 (vtable `_vt$10CCPLClient` @1369de0). needReturn = (CSendEvent.returnId != 0). [C]
- **Set (token 6)**: `sendSetMessage(CSetParam&)` @e33830 wraps the CSetParam in a `CSendCPLData` and sends it on port ProtocolCPLSend (actor+0x1ec) to
  `CapCPLSender_Actor::transition2_SendCPLMsgT` @e40cc0. That function switches on `CParameter.type` and calls the matching `CCPLClient::sendCPLSet` overload.
  Every call passes `short subField = 0` and `needReturn = (CSetParam.returnId != 0)`. [C]

Internal object layouts [C]:
- `CSendEvent` (ctor @e5ecd0 `(CCommAddress, Us eid, Ul device, Us returnId)`): +0 u16 eid, +4 u32 device, +8 CCommAddress, +0x30 u16 returnId.
- `CSetParam` (ctor @e5f7a0 `(CCommAddress&, Us pid, CParameter&, Ul device, Us returnId)`): +0 u16 pid, +4 u32 device, +8 CCommAddress, +0x30 u16 returnId, +0x34 CParameter, +0x140 vptr. The rtg field record `m_oCParameter` is at +0x34.
- `CParameter`: +0 data[0x100], +0x100 u32 type, +0x104 u16 size, +0x108 vptr. The constructors set:
  `(short)` type 0 size 2; `(long)` type 1 size 4; `(Us)` type 2 size 2; `(Ul)` type 3 size 4;
  `(uchar*,Us n)` type 7 size min(n,256) (memcpy) @e5db90; `(string)` type 7 size min(len+1,256) (strncpy plus NUL) @e5da70.
- Every CPL panel is a `CCPLAddressData` (0x34 bytes) in `vector` at actor+0x58. `PhysicalPanelHandle` is the 1-based index into this vector, with a maximum of 128 entries (check `>0x7f` in getNewPanelInstanceIndex @e34060).
  Entry fields: +0 u32 IP, +4 instance index, +8 sockaddr_in (the destination for all sends), +0x18 pollInProgress, +0x1c pollCounter, +0x20 panelAppInstance (-1 until recvSigPanelAppOK), +0x24 panel type [I], +0x28 string name, +0x2c u16 port. [C except +0x24]

### SendEvent payload (token 5, no data) [C]
`CCPLEventData::streamDataOut` @136ad10; getDataSize = dataLen + 8 @136abb0
```
off size
0   2   eventId (u16 BE)
2   2   0x0000
4   4   device (u32 BE)
8   n   data (n = 0 for every outbound event in this note)
```

### Set payload (token 6) [C]
`CCPLSetData::streamDataOut` @1388370; getDataSize = valueLen + 8 @13882a0
```
off size
0   2   paramId (u16 BE)            (CCPLSetData+0x1c)
2   2   subField (u16 BE) = 0 here  (CCPLSetData+0x28, the 'short' arg)
4   4   device/instance (u32 BE)    (CCPLSetData+0x20)
8   n   value; there is NO data-type field on the wire. Encoding comes from the internal type (+0x2c):
          type 0/2 (s/Us)  -> 2 bytes BE
          type 1/3 (l/Ul)  -> 4 bytes BE
          type 7 (string)  -> strncpy(dst, str, n) with n = string.length()+1
          type 0x13 (raw)  -> strncpy from inline buffer, n bytes
```
Important [C]: type 7 values go through **strncpy**. A 0x00 byte inside a binary value ends the copy, and the rest of the field is zero-filled. The length is still n.

String values sent from CapCPLProxy pass through two length adjustments:
1. `CParameter(string)` gives size = len+1.
2. CapCPLSender builds `string(data, size)` (type-7 branch @e411f0, via vtable +0xd8 → sendCPLSet(...string&...) @1368580 → @13681f0 → `CCPLSetData(Us,Ul,string&,s,conn)` @13871d0). `setVal(string)` @1388620/@13887ae then sets n = length+1.

So a text value of L chars goes on the wire as **L text bytes + 0x00 0x00**, and value length = L+2 (L ≤ 255). [C]

Header for every message in this note: ReturnId request is off, because every CSetParam/CSendEvent built here has returnId = 0. [C] The other agent owns header handling.

## 1. Poll

### 1a. Poll message: sendPoll(sockaddr_in, int) @e34270 [C]
Builds `CSendEvent(addr, eid=0x492, device=0, returnId=0)` and calls sendEventMessage.
Wire: token 5, payload `04 92 00 00 00 00 00 00` (dataLength 8).

### 1b. Scheduling: transition6_PollT @e37c90 [C]
- One timer tick polls **one** table entry. A static iterator (0x1c3dd8c) walks the vector round-robin. Empty slots (sockaddr.s_addr == 0, entry+0xc) are skipped within the same tick.
- For the selected entry:
  - If `pollCounter (+0x1c) > 8`, it calls `dropPanel(entry, idx)` @e34ad0. No message goes to the panel. dropPanel clears the entry, decrements `m_uPanelsOnlineCount` and sends `SigRemovePanel` to the panel application.
  - Otherwise it calls `sendPoll` and increments pollCounter.
- Then it calls `startPollTimer` @e35d80: `informIn(m_tspecServerPoll (actor+0x138))`.

### 1c. Poll interval: setPollInterval(int n) @e35890 [C]
n = `m_uPanelsOnlineCount` (actor+0x140). It is called on sign-on (inc, @e3773a), on dropPanel (dec, @e34d2b) and on DropPanelT (dec, @e3b2eb).
- n == 0: interval = 1 s.
- n > 0: interval = (1e9 / n) / 3 ns, so the tick period is 1/(3n) s.

**Each online panel is therefore polled about every 333 ms, whatever the panel count.** [C, arithmetic]

### 1d. Poll reply and drop timeout [C]
pollCounter is reset to 0 only in `processOnLineApp` @e3495b. That function runs when the server receives **SendEvent eid 0x2c (44)** whose source IP equals entry.IP and whose `getPortNumberToSend(srcPort)` equals entry.port (+0x2c). Dispatch is in processReceivedSendEvent @e33a10:
- eid 0x2c → OnLineApp
- 0x44d..0x44f → button
- 0x450 → knob

Button and knob events do NOT reset the counter. The panel is dropped when the server visits it with counter > 8, i.e. after 9 unanswered polls, **about 3 s**.

What the virtual panel must do: answer each 0x492 with SendEvent 0x2c, or send 0x2c at least every ~1 s. [I: whether the real panel answers per poll or periodically is not visible from the server side]

### 1e. Debug timer: transition21_PollDropT @e3afe0 [C]
Test-harness only: each tick drops one panel (separate iterator 0x1c3dd90). `startDebugPollTimer` @e36200 uses `informEvery(5 s)`. It sends nothing to the panel.

goOnlineT (18) @e3af80 calls startPollTimer. goOfflineT (19) @e3afb0 calls cancelPollTimer. AlreadyOnlineT (25) sets online and calls startPollTimer. OnlineT (24) only sets the flag. **None of these send anything on the wire.** [C]

## 2. Tally / lamps: transition7_TallyMessageT @e38100 + convertTallyMap @e35590

Sources:
- `CPanelTallyMapMessage`: CPanelMessage base, then `tallyMap` at +0x10.
- `CTallyMap.map` is a `Bitset_512`. `size()` returns 0x200 (@10615e0).
- `CTallyMap::setLamp(int lamp, ELampStateCodes s)` @fd1f20: for i=0..3, bit[4*(lamp-1)+i] = (s>>i)&1. **Each lamp is a 4-bit nibble that holds the state code.** Lamps are 1..128 (`PanelAppData::setTallyLamp` range check @6fe9d0).

convertTallyMap [C]:
- numLamps = 512/4 = 128.
- Output byte j (j = 0..63):
  - low nibble = state of lamp 2j+1
  - high nibble = state of lamp 2j+2
  - Equivalently, output byte j holds bitset bits 8j..8j+7, LSB first.

transition7 then [C]:
- It replaces **every 0x00 output byte with 0x88**. Loop @e38260, `mov BYTE PTR [..],0x88`. The reason is the strncpy encoding in section 0.
- It builds `CParameter(buf, 64)` (type 7).
- It builds `CSetParam(addr, pid=0x200d, param, device=128 (=size/4), returnId=0)` and calls sendSetMessage.
- The panel is taken from the vector by PhysicalPanelHandle (index-1).

**Wire** (token 6, dataLength 73 = 0x49):
```
0   u16  0x200d          paramId TALLY_MAP
2   u16  0x0000
4   u32  0x00000080      device = number of lamps (128)
8   64B  lamp nibbles    byte j: lo=lamp(2j+1), hi=lamp(2j+2); any all-zero byte sent as 0x88
72  1B   0x00            strncpy terminator (value len 65)
```

### ELampStateCodes (nibble)
The enum names are not in the image. Values come from the button-tally self-test actors (CapRPMB/R48B/RBS ButtonTallyTestMessages, CapBaseLampTestMessage). Each test-state name is paired with the state value it uses:

| state value | test transition | meaning |
|---|---|---|
| 0 | `off__9CTallyMap` / clearTallyLamp | off [C] |
| 1, 2 | Low_and_HighTallyT @4a54d0 | 1 = high tally, 2 = low tally [I: which is which] |
| 5 = 4\|1 | BlinkHigh_to_OffT | blink high/off [I] |
| 6 = 4\|2 | BlinkLow_to_OffT | blink low/off [I] |
| 7 = 4\|3 | BlinkHigh_to_LowT | blink high/low [I] |
| 0xd, 0xe, 0xf | same three tests, used on alternate lamps together with 5/6/7 | probably bit3 = opposite blink phase [I] |

Bit model [I]: bit0 = HIGH, bit1 = LOW, bit2 = BLINK, bit3 = blink phase.
- A nibble of 8 has no level bit, so it renders as off. This is why the server's 0x88 substitution is safe.
- A virtual panel should treat a nibble with (n & 3) == 0 as off.

Low-tally brightness is configurable ("Low Tally Brightness (1-9)") and is not part of the tally message.

## 3. Strings / displays: transition8_StringMessageT @e38620 [C]

`CPanelStringMessage` layout [C, rtg fields]:
- CPanelMessage base: +0 m_lProxyPortIndex, +4 m_lPanelInstanceIndex, +8 m_lPhysicalPanelHandle
- CPanelDisplayMessage: +0x10 m_nDisplayNumber, +0x14 m_nLocationId
- CPanelStringMessage:
  - +0x18 m_strTextMessage
  - +0x1c m_nMessageIndex
  - +0x20 m_nMessageType (EPanelMessageTypes)
  - +0x24 m_nMessageField
  - +0x28 m_specialCharacterField
  - +0x2c m_nMessageArea
  - +0x30 m_bDisplayAliasName

**Only `getTextMessage` and `getDisplayNumber` are used.** Type, field, area, index and special-char are NOT transmitted by the CPL proxy (only those two getters are called in transition8). For example, `updateKeycapDisplay` @22f5e0 sets displayNumber = button/keycap number and text = keycap text. The text must already be laid out by the panel app.

**Wire** (token 6, dataLength = 8 + L + 2):
```
0  u16  0x200b         paramId DISPLAY_STRING
2  u16  0
4  u32  displayNumber  (CPanelDisplayMessage.m_nDisplayNumber)
8  L+2  text bytes, 0x00, 0x00   (L <= 255)
```

## 4. Other outbound messages

| Trigger (function @addr) | Token | paramId / eventId | device | value |
|---|---|---|---|---|
| SetLampIntensityT (10) @e38e60 | Set 6 | **0x204e** | displayNumber | u16 intensity (CParameter(Us), type 2 → 2 bytes BE) [C] |
| SetBackLightingIntensityT (11) @e392f0 | Set 6 | **0x204d** | displayNumber | u16 intensity [C] |
| SetDisplayIntensityT (12) @e397f0 | Set 6 | **0x204f** | displayNumber | u16 intensity [C] |
| SetLampBlinkRateT (17) @e3abe0 | Set 6 | **0x2051** | displayNumber | u16 m_usLampBlinkRate (CPanelBlinkRateMessage +0x18) [C]; units unknown [I] |
| DisplayIPAddressT (13) @e39c40 | SendEvent 5 | **eid 0x462** | 0 | no data (asks the panel to show its own IP) [C] |
| RenamePanelT (16) @e3a740 | Set 6 | **0x1211** | 0 | string new panel name (L+2 encoding) [C]; also calls SNMP_panelRenamed |
| RcvServerVersionT (29) @e3b3a0 | Set 6 | **0x1f46** | 0 | string CP server software version. Sent to every table entry whose (+0x24 & 0xff00) == 0x8000, i.e. soft panels only [C; "soft panel" meaning I]. It also stores licences allowed/used at actor+0x158/+0x15c. |
| SendSignonFailureInfoT (30) @e3b750 | Set 6 | **0x1f47** | **1** | string (CPanelStringMessage text) [C] |
| SetSignonFailureInfoT (31) @e3b9d0 | Set 6 | **0x1f47** | **1** | string `getSignonFailureDisplayString` from CResponseStringErrorMessage, sent to the sockaddr carried in the error message [C] |

Details for the intensity rows:
- Intensity Set messages: value length 2, dataLength 10.
- displayNumber is the CPanelDisplayMessage base field of the CPanelIntensityMessage (m_usIntensityLevel at +0x18).
- The value range is set by the panel apps (e.g. brightness 1-9). [I]

### Sign-on failure flow [C]
- `sendSignonFailureInfoToPanels(Ul code, Us, Ul, string devName)` @e36af0 sends **nothing on the wire**. It builds a `CRequestUInt32ErrorMessage` (code, sockaddr, device name) and sends `GetPanelErrorMessage` to the panel app.
- The panel app replies with CResponseStringErrorMessage, which triggers transition31 → Set 0x1f47 (device 1, text).
- Codes used in rcvPanelSignOn @e37260:

| code | condition | location |
|---|---|---|
| 0xde99a (911770) | duplicate panel name (getNameIsDuplicate) | @e375ae |
| 0xde99d (911773) | name length > 9 | @e3762c |
| 0xde99b (911771) | no free panel instance (getNewPanelInstanceIndex == -1) | @e377e3 |
| 0xde99c (911772) | panel type unknown (getPanelTypeIsKnown false) | @e37863 |

### Sign-on success [C]
- No CPL reply is sent by CapCPLProxy.
- It stores the entry, calls setPollInterval(++count) and sends `SigSignOn` to the panel app.
- If the panel is already in the table with an app instance, it sends `SigRefreshPanelDisplay` instead.
- The panel then receives tally (0x200d), strings (0x200b), intensities, etc. from the app, plus 0x492 polls.

### No wire traffic [C]
- recvSigPanelAppOK (9) @e38b10: only stores panelAppInstance in entry+0x20.
- goOnline (18) / goOffline (19) / OnlineT (24): only start or stop the poll timer or set the online flag.

## 5. Constant summary
| id | hex | name (ours) | direction | format |
|---|---|---|---|---|
| 44 | 0x002c | EV_ONLINE_APP (poll reply / keep-alive) | panel → server | SendEvent, no data |
| 1122 | 0x0462 | EV_DISPLAY_IP_ADDRESS | server → panel | SendEvent, dev 0 |
| 1170 | 0x0492 | EV_POLL | server → panel | SendEvent, dev 0 |
| 4625 | 0x1211 | P_PANEL_NAME | server → panel | Set string, dev 0 |
| 8006 | 0x1f46 | P_SERVER_VERSION | server → soft panel | Set string, dev 0 |
| 8007 | 0x1f47 | P_SIGNON_FAILURE_TEXT | server → panel | Set string, dev 1 |
| 8203 | 0x200b | P_DISPLAY_STRING | server → panel | Set string, dev = display # |
| 8205 | 0x200d | P_TALLY_MAP | server → panel | Set 64B nibble map + NUL, dev = 128 |
| 8269 | 0x204d | P_BACKLIGHT_INTENSITY | server → panel | Set u16, dev = display # |
| 8270 | 0x204e | P_LAMP_INTENSITY | server → panel | Set u16, dev = display # |
| 8271 | 0x204f | P_DISPLAY_INTENSITY | server → panel | Set u16, dev = display # |
| 8273 | 0x2051 | P_LAMP_BLINK_RATE | server → panel | Set u16, dev = display # |

Inbound button/knob eids (0x44d-0x450) are for reference only; another note owns them.

## 6. Example datagrams (header per 00-context: ver=2, token, returnId=0, len, checksum=sum of 4 u16)
- Poll:
  `00 02 00 05 00 00 00 08 00 00 00 0F | 04 92 00 00 00 00 00 00`
  (checksum = 2+5+0+8 = 0x0F) [C for payload; header checksum rule from 00-context]
- Tally, lamp 1 = high (1), lamp 2 = low (2), all others off:
  `00 02 00 06 00 00 00 49 00 00 00 51 | 20 0D 00 00 00 00 00 80 | 21 88 88 ... 88 (63 x 0x88) | 00`
  (0x51 = 2+6+0x49)
