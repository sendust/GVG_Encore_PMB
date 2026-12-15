# 10 — Panel -> Server (inbound) CPL messages, sign-on, events, poll

Scope: what a (virtual) panel must transmit to the Encore panel server, plus generic CPL message
formats. All multi-byte fields are BIG-ENDIAN on the wire unless stated. Addresses are VAs in ctl/encore.
[C] = confirmed from disassembly, [I] = inferred.

## 0. Receive path on the server (who handles what)

- UDP socket agent `CapCPLMessageAgentUDP_Actor` owns one `CCPLParser` (+0x74). In its Initial transition
  (`transition2_Initial__27CapCPLMessageAgentUDP_Actor` e5b940) it registers its `CCPLRTSendEventHandler`
  (+0x114) for token 5 and (placeholder) 0x10. [C]
- Each `CapCPLProxy_Actor` (transition2_SetCPLRcvr e36fa0, calls at e3703e/e37050) builds a `CCPLRTClient`,
  a `CCPLReturnCodeHandler` and a `CCPLIssueHandler` and sends `sigSetHandler` to the message agent
  (`setHandler__17CapCPLProxy_Actor` e33900 -> agent `transition3_setHandlerT` -> `registerMsgHandler`)
  for tokens 0x11 and 0x10, overriding the placeholder. [C]
- So on the panel port the server handles ONLY tokens **5 (SendEvent), 0x10 (Issue), 0x11 (ReturnCode)**.
  Token 6 (Set) and 8 (Subscribe) are not registered there -> a panel must NOT need to send them; they are
  server->panel (Set) or used by other CPL clients. [C for registration list; I that nothing else registers]
- Parser `cplParseMsg__10CCPLParserPcsUlRl` (13846e0): header version must be 2, checksum must match,
  token 1..31; tokens 1-19, 21, 31 go to `handler[token]` (parser+0xc+4*token); 20, 22-30 rejected. For
  tokens 1..17 the handler gets the header ReturnId as its 3rd arg, for 18/19/21/31 it gets 0. [C]
- `cplProcessPacket` (1384020): loops over concatenated messages; if token != 0x11 and ReturnId != 0 it
  sends a ReturnCode message with the handler's return value (sendReturnCode). Use ReturnId = 0 to
  suppress acks. [C]

## 1. Generic message formats

Header (12 bytes, already known): u16 version=2 | u16 token | u16 returnId | u16 dataLength | u32 checksum
(sum of the four u16).

### Token 0x11 ReturnCode  [C] (`cplReturnCode__10CCPLParserUslPci` 13843a0)
| off | size | field |
|---|---|---|
| 0 | 12 | header: ver 2, token 0x11, returnId = ReturnId of the message being answered, dataLength = 4 |
| 12 | 4 | i32 BE return value (0 = OK, 0xFFFFFFFF = -1 error; handler u16 result is sign-extended) |
Server side: `CCPLReturnCodeHandler::processMsg` (13850c0) -> `CCPLRTClient::processReturnCode` (e5d0d0)
which is an empty function -> return codes from a panel are ignored. A panel never has to ack. [C]

### Token 5 SendEvent (CCPLEventData)  [C]
streamDataIn 136abc0 / streamDataOut 136ad10:
| off(payload) | size | field |
|---|---|---|
| 0 | 2 | u16 eventId (EID) |
| 2 | 2 | u16 reserved, written as 0, ignored on read |
| 4 | 4 | u32 deviceId (CDeviceID) |
| 8 | n | optional extra data, n = dataLength-8: n==2 -> u16 BE, n==4 -> u32 BE, else raw |
dataLength = 8 (+n). The server handler `CCPLRTSendEventHandler::processMsg` (e657c0) only takes
`getEid` and `getDevice` and builds `CSendEvent(CCommAddress(src ip:port of datagram), eid, device, 0)`;
**extra data is discarded**, so everything must be in eid + deviceId. Returns 0 (or -1 if no callback). [C]
It is routed via `CapCPLMessageAgent::processSendEvent` (e60c50) -> `getCPLMessageAgentInstance(ip)` ->
`sigSendEvent` -> CapCPLProxy `transition3_RcvSendEvent` -> `processReceivedSendEvent`. [C]
getCPLMessageAgentInstance (e61fb0): IP text starting with "0.0.1." -> GSC agent, else UDP agent. [C]

### Token 0x10 Issue (CCPLIssueMsg) — used for sign-on  [C]
streamDataIn 136c4b0: payload = u16 rqstID, u16 serialNbr, u16 serviceID, u16 articleCount, then articles.
`CCPLIssueHandler::processMsg` (136bee0): only serviceID == 3 (param service) is processed; then
`CCPLClient::processParamServiceArt` (1369b90) loops articleCount times starting at msg+0x14:
each article is parsed (`CCPLParamServiceArticle::streamDataIn` 1380ed0), its PID is looked up in the global
param map 0x1af4840 (`CParamObjMap::getParam`; every CParam registers itself there in `__6CParam` 136f2a0)
and `enjoyParamArticle` (vtable +0x78) is called. Return value 0, or 0xFFFF if any enjoy failed. [C]
Caveat [C]: if a PID is not found the article pointer is NOT advanced (bug) -> put the sign-on article
alone or first.

Param article (12-byte header + value):
| off | size | field |
|---|---|---|
| 0 | 2 | u16 PID |
| 2 | 2 | u16 0 (skipped on read) |
| 4 | 4 | u32 instance/deviceId |
| 8 | 2 | u16 dataSize (value bytes) |
| 10 | 2 | u16 dataType (0 i16,1 i32,2 u16,3 u32,5 float,6 i64,7/19 raw,20 struct) |
| 12 | dataSize | value |
dataType 20 (struct, SSignOnInfo): reader memcpy's dataSize bytes raw, then re-reads the first 4 bytes as
a BE u32 into the first field (1381180..1381246). Writer `setArticle(..SSignOnInfo)` (1381cc0) sets
dataSize=0x44, dataType=0x14. [C]

### Token 6 Set (CCPLSetData) — server->panel only on this port  [C]
streamDataIn 13882b0 / streamDataOut 1388370:
| off | size | field |
|---|---|---|
| 0 | 2 | u16 PID |
| 2 | 2 | u16 flags = SetCmdType (getFlags/getSetCmdType read +0x28) |
| 4 | 4 | u32 deviceId |
| 8 | n | value, n = dataLength-8 |
SetCmdType dispatch in `CCPLClient::processSet` (13699c0, jump table 1369a70 -> CParam vtable):
0 setAbs, 1 setRel, 2 setDetent, 4 & 10 setToFactoryDefault, 8 setToggle, others ignored. [C]
Value encoding on write by valueType: 0/2 -> u16 BE, 1/3 -> u32 BE, 7 -> raw bytes, 19 -> string
(strncpy, NUL written after the counted length), any other type (incl. 20 SSignOnInfo, 5 float) writes
no value bytes. [C] (=> `sendCPLSet(SSignOnInfo)` cannot carry sign-on; sign-on is via Issue.)
Server->panel examples: SignOnError = Set PID 0x1f47 (string), device 1 [I: arg order], ServerSoftwareVersion
= Set PID 0x1f46 device 0 (transition29 e3b53d, transition30/31 e3b832/e3ba71). [C for PIDs]

### Token 8 Subscribe (CCPLSubscribeMsg) — not handled on panel port  [C layout, I semantics]
streamDataIn 138c1e0 / streamDataOut 138c320, 28-byte service header then service data:
| off | size | field |
|---|---|---|
| 0 | 16 | sockaddr_in of requester (setRqstAddr), raw |
| 16 | 2 | u16 (+0x2c) |
| 18 | 2 | u16 (+0x2e) |
| 20 | 2 | u16 serviceID (eCplServiceIDType; 3 = param service) |
| 22 | 2 | u16 (+0x34) |
| 24 | 2 | u16 (+0x36) (count) |
| 26 | 2 | 0 pad |
| 28 | .. | service 3: CCPLParamServiceRqst entries, 6 bytes each: u16 PID, u32 deviceId (139a980) |

### Token list (whole image)
Only these token constants are written by message constructors: 5 (CCPLEventData 136a295..), 6 (CCPLSetData
1385b4f..), 8 (CCPLSubscribeMsg 138b8c1..), 0x10 (CCPLIssueMsg 136c3a0), 0x11 (ReturnCode 13843c8). Handler
registrations elsewhere: CMatrixInterface (1327f20) registers 0x11, 5, 0x10; CFrameCountServer::init registers 5.
No users of other values found. [C]

### CDeviceID (u32)  [C] (encode* 138cfd0, 138d730, encodeType 138cf70)
top byte = EncodingType (0xc0..0xe1), low 24 bits per type:
- encode(type, v): type<<24 | (v & 0xffffff)
- 0xc0 / 0xe0: f1&0xff | (f2&0x3ff)<<8 | (f3&0x3f)<<18
- 0xe1: f1&0xff | (f2&0xfff)<<8 | (f3&0xf)<<20
- 0xc1: f1&0x3f | (f2&0x3f)<<6 | (f3&0x3f)<<12 | (f4&0x3f)<<18
- 0xd0: f1&0xfff | (f2&0xfff)<<12
- other types: 0
Panel events do NOT use this encoding: the proxy passes the raw u32 as "locationId" (see §3). [C]

## 2. Sign-on

### Message  [C]
UDP datagram to server port 6000 from the panel's port (6003..6260 recommended: replies then go to
srcPort+1, else to 6000):
```
hdr : 00 02 | 00 10 | RR RR | 00 58 | checksum(u32)       ; token 0x10 Issue, dataLength = 8+12+68 = 88
issue: u16 rqstID | u16 serialNbr | 00 03 (serviceID=3) | 00 01 (articleCount)
article: 20 11 (PID 0x2011) | 00 00 | u32 instance (any, e.g. 0) | 00 44 (size 68) | 00 14 (type 20)
value (SSignOnInfo, 68 bytes):
  +0  u32 BE panelType      (low byte = type code, bit 0x8000 = soft panel)
  +4  char name[64]          NUL-terminated ASCII panel name (<= 8 chars), rest zero
```
rqstID/serialNbr: not checked on this path [I]; ReturnId 0 = no ReturnCode back, nonzero = ReturnCode
(value 0 when the PID was handled).
Evidence: PID 0x2011 = `CRTParamSignon` (CParamString(0x2011), ctor e65dc0, created in
`__24CapCPLMessageAgent_Actor` e607d6 with callback e61300); `enjoyParamArticle` (e65d40) calls the callback
`CapCPLMessageAgent::processParamServiceArticle` (e61300) which switches on PID: 0x2011 (e61c90) ->
`getVal(SSignOnInfo)` (raw 0x44 bytes from article+12) -> `CSignonData` -> `sigSignon` to the agent chosen by
source IP -> `CapCPLProxy transition4_rcvPanelSignOn` (e37260). Other PIDs there (GSC/inbound from another
server, not needed by a panel): 0x1f44 kPIDLicensesAssigned, 0x1f45 kPIDLicensesUsed, 0x1f46
kPIDServerSoftwareVersion, 0x1f47 kPIDSignOnError, 0x206d/0x206e/0x2070 "Network parameter" (printed only).
SSignOnInfo = {u32 type; char name[64]}: size 0x44 (setArticle 1381cc0), type read from +0
(`getAbsolutePanelType` e36830 returns low u16 of +0), name = `basic_string(info+4)` (e37541, e376f2),
test harness fills type 0x31 at +0 and strcpy's the name at +4 (e53a4f/e53ade). No other field is read. [C]

CSignonData (server internal): +4 SSignOnInfo(0x44), +0x48 u32 source IP (net order), +0x4c u16 source port
(net order) (e61cd7..e61d10, rtg field "m_usPanelPortNumber" @0x4c). [C]

### Server checks in `transition4_rcvPanelSignOn` (e37260)  [C]
1. Reply port: src port (host) in 0x1773..0x1874 (6003..6260) -> port+1, else 6000.
2. Type normalisation (low byte, keeping 0x8000 flag if high byte==0x80): 0x8d-0x94 and 0x32 -> 0x31;
   5, 6, 8 -> 9.
3. `getPanelTypeIsKnown` (e366d0, masks to low byte if high byte==0x80): known = 2,3,4, 9,0xa,
   0x10-0x13, 0x20, 0x28, 0x2c, 0x31, 0x36, 0x37, 0x81, 0x82, 0x84, 0x88, 0x89, 0xaf, 0xe6, 0xe7.
   Unknown -> failure code 0xde99c.
   Type -> panel app (CapPanelContainer `transition16_SignOnT` 172790, jump table 172c70):
   0x02 UCP, 0x03 MB8, 0x04 P32, 0x09 CLN, 0x0a EDP, 0x10 PXS, 0x11 PXD, 0x12 PXYE, 0x13 P48, 0x20 RXY,
   0x28 **RPMB**, 0x2c RBPS, 0x31 R48B, 0x36 RUCP, 0x37 RCLN, 0x81 COS, 0x82 MCO, 0x84 SVR, 0x88 SCP,
   0x89 MB4, 0xaf JEP, 0xe6 KSD, 0xe7 KMD.
   Flag 0x8000 (`getPanelTypesIsASoftPanel` fc93e0) = soft panel (license-checked) -> do NOT set it for a
   hardware-panel emulation.
4. `lookupPanelIndex(ip, replyPort)` (e33d60): if an entry exists for this ip+port:
   instance != -1 -> `SigRefreshPanelDisplay` (re-sign-on just refreshes the display); instance == -1 ->
   ignored (sign-on in progress).
5. `getNameIsDuplicate` (e36950, stricmp over table) -> failure 0xde99a.
6. name length: rejected if length > 9 (e375f4, `cmp eax,9; jbe ok`) -> 0xde99d; container message says
   "exceeds more then 8 characters" -> use <= 8.
7. `getNewPanelInstanceIndex(ip, type, name, replyPort)` (e33e90): table of CCPLAddressData (0x34 bytes,
   max 128 entries) -> -1 => failure 0xde99b. Otherwise `CPanelIdentifier(type,name,handle)` ->
   `SigSignOn` to the panel container, `[proxy+0x140]++` and `setPollInterval(count)`.
   `getIPAddressIsDuplicate` (e368c0) is never called (no call sites). [C]
CCPLAddressData entry: +0 IP, +0xc active flag, +0x1c poll-miss counter, +0x20 panel instance index
(-1 until app OK), +0x24 type, +0x2c reply port. [C offsets, I names]

### Server reply
- ReturnCode (token 0x11, value 0) only if the Issue had ReturnId != 0. [C]
- Failure: code -> `sendSignonFailureInfoToPanels` (e36af0) -> container -> `SetSignonFailureInfoT`
  (e3b9d0) sends **Set PID 0x1f47 (kPIDSignOnError) string** with the display text. [C]
- Success: no dedicated CPL "accepted" message from the proxy (`transition9_recvSigPanelAppOK` e38b10 only
  bookkeeping); the panel app then drives the panel (lamps/strings/tally — see outbound notes), plus Set
  PID 0x1f46 server software version (transition29 e3b3a0). [C for proxy, I for what panel app sends first]

## 3. Button / knob / online events (token 5)

`processReceivedSendEvent` (e33a10) switch on EID: [C]
| EID | name | handler |
|---|---|---|
| 0x002c (44) | kEIDOnlineApp | processOnLineApp: poll-miss counter reset |
| 0x044d (1101) | button down | processButtonEvent -> PanelBus ButtonDown |
| 0x044e (1102) | button up | processButtonEvent -> ButtonUp |
| 0x044f (1103) | - | processButtonEvent -> "Unknown button event" error |
| 0x0450 (1104) | knob | processKnobEvent -> SigKnobRotate |
| 0x045a,0x045b,0x047e-0x0480 | - | silently ignored |
| other | - | logged "PanelServer: Unknown EID=%d, Device=%d ..." |
All three handlers find the panel by (source IP, getPortNumberToSend(source port)) in the address table;
unknown sender -> ignored with a log. So events must come from the same IP:port that signed on. [C]
- Button (e35020): `CPanelActionMessage.setLocationId(deviceId)` (whole u32), instance index from table.
  RPMB app: `ButtonDownT` -> `getButtonByLocation(u16)` (4cfa20 -> CConfigBaseClass::getButtonByLocation),
  i.e. deviceId = button location number from the panel config. [C path, I that only low 16 bits matter]
  Wire: SendEvent eid 0x044d/0x044e, reserved 0, deviceId = location, dataLength 8.
- Knob (e35a10): same, deviceId -> locationId -> RPMB `startKnobRotation*Timer` -> `setKnobRotationIndex`
  (4d5c50); `getKnobRotationIsNext` = (int32)value > 0, `getKnobRotationOffset` = |value| (4d5cb0).
  => deviceId = signed int32 knob delta (two's complement; + = next/clockwise, - = previous). [C for RPMB]
- Online (e34870): sets entry+0x1c = 0. deviceId unused. [C]

## 4. Poll / keep-alive

- Server poll = SendEvent token 5, EID **0x0492 (1170)**, deviceId 0, ReturnId 0, to the panel's reply port
  (`sendPoll` e34270, `sendEventMessage` e34600: needs-ack flag = (ReturnID != 0) = false). [C]
- `transition6_PollT` (e37c90): each tick polls ONE active table entry (round robin). If entry+0x1c > 8 the
  panel is dropped (`dropPanel`), else poll is sent and the counter incremented. [C]
- Tick period: `setPollInterval(n)` (e35890): n = signed-on panel count ([proxy+0x140]); period =
  (1e9/n)/3 ns (n==0 -> 1 s). Each panel is therefore polled ~3x per second, and dropped after 9
  consecutive unanswered polls (~3 s). [C arithmetic; I effective timing]
- Panel answer: **SendEvent EID 0x002c (kEIDOnlineApp)**, deviceId 0, from the signed-on ip:port; any
  ReturnId 0. This is the only thing that resets the miss counter. Simplest: answer every 0x0492 with one
  0x002c, and optionally also send 0x002c periodically (e.g. every 300 ms). [C reset; I that the real
  panel answers per poll]
- `transition21_PollDropT` (e3afe0) drops every active panel one per tick (used when the server goes
  offline / test harness), not a per-panel timeout. [C behaviour, I trigger]

## 5. Minimal virtual-panel sequence
1. Send everything from one fixed source port P in 6003..6260 and receive on P+1 (server sends to
   srcPort+1; with P outside that range it sends to port 6000 instead). The panel table key is
   (ip, getPortNumberToSend(srcPort)), so all messages must use the same P. [C rule; I socket layout]
2. Send Issue/PID 0x2011 SSignOnInfo{type=0x00000028 (RPMB), name="VPNL1"} to server:6000.
3. Answer each EID 0x0492 with EID 0x002c.
4. Buttons: EID 0x044d then 0x044e with deviceId = location; knob: EID 0x0450 with deviceId = delta.
