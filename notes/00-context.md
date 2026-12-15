# Encore CPL reverse-engineering — shared context

Goal: emulate a Grass Valley Encore Ethernet control panel (PMB type) so a backend "virtual panel"
can sign on to an Encore System Controller (panel server) over UDP and do router Takes.

## Material (all under /tmp/claude-1000/s/901010076893/scratchpad)
- ctl/encore            : VxWorks i386 ELF, Encore V1.8.1 controller image, NOT stripped (gcc 2.9x C++ mangling, Rational Rose RealTime capsules "Cap*_Actor", transitions "transitionN_Name", "chainN_").
- enc.nm                : `nm` of ctl/encore (addr type name)
- enc.asm               : full `objdump -d -M intel` of ctl/encore (10M lines; grep it, don't read whole)
- enc.str               : `strings` output
- dis.py  <sym> [...]   : `python3 dis.py <exact mangled symbol>` disassembles one function (prints candidates if not exact)
- str.py  <hexVA> [...] : `python3 str.py 1384006` prints the C string at a VA. Also importable: `from str import rd` (rd(va,n)->bytes)
- ctl/                  : controller CF file system (route_db, psApp panel configs, PnlText.csv, ENCONFIG.ini ...)
- gvg/ , rb/            : Windows maintenance software (NetConfig, OUI WinCui, Panel Client firmware cpclient_APP.bin = panel side, partly compressed)
- x/*.txt               : pdftotext of Encore manuals (control panel user manual, install manual)
Run scripts with cwd = scratchpad (cd there first; shell cwd resets each call).

## Already established
- Transport: UDP. Server (panel server) CPL port 6000 (0x1770). getPortNumberToSend(port): if panel's port (host order) in 6003..6260 reply to port+1 else 6000.
- CPL header 12 bytes, big-endian: u16 m_usVersion (=2, CPL2_VERSION), u16 m_usMsgToken (1..31), u16 m_usReturnId, u16 dataLength (payload bytes), u32 checksum = sum of the four u16.
  Several messages may be concatenated in one datagram (cplProcessPacket loops). If ReturnId!=0 and token!=0x11 the receiver sends a return-code msg.
- Tokens seen: 5 = SendEvent (CCPLEventData), 6 = Set (CCPLSetData), 8 = Subscribe (CCPLSubscribeMsg), 0x10 = Issue (CCPLIssueMsg), 0x11 = ReturnCode.
  CapCPLProxy (server side panel proxy) registers handlers: 0x11 -> CCPLReturnCodeHandler, 0x10 -> CCPLIssueHandler.
- Issue (0x10) payload: u16 rqstID, u16 serialNbr, u16 serviceID (3 = param service), u16 articleCount, then articles.
  Param article: u16 paramId, u16 0, u32 instance/deviceId, u16 dataSize, u16 dataType, value.
  dataType: 0 int16, 1 int32, 2 uint16, 3 uint32, 5 float, 6 int64, 7/19 raw bytes (memcpy), 20 struct (first field u32 BE, likely SSignOnInfo).
- CCPLClient has processSendEvent / processSet / processSubscriptionRqst / processParamServiceArt; sendCPLSet/SendEvent/Subscribe/Issue variants.
- CapCPLProxy_Actor (server) transitions: rcvPanelSignOn(CSignonData), RcvSendEvent(CSendEvent) -> processButtonEvent/processKnobEvent/processOnLineApp,
  PollT/sendPoll, PollDropT, TallyMessage(CPanelTallyMapMessage, convertTallyMap), StringMessage(CPanelStringMessage), SetLamp/BackLight/DisplayIntensity,
  SetLampBlinkRate, DisplayIPAddress, RenamePanel, RcvServerVersion(CSoftPanelMessage), Send/SetSignonFailureInfo. Helpers getAbsolutePanelType(SSignOnInfo),
  getPanelType(Us), lookupPanelIndex(ip,port), getIPAddressIsDuplicate, getNameIsDuplicate.
- CapCPLMessageAgentUDP_Actor = UDP socket agent. RoseRT "$rtg_*_fields" symbols describe struct fields (may give field names/types).

## Rules
- Write findings to notes/<your-file>.md: concrete byte layouts, constants, param IDs, sequences, with the function/address as evidence.
  Mark anything inferred vs. confirmed. No guessing presented as fact.
