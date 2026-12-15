# 30 — PMB panel model, panel types, site configuration, soft-panel licensing

Legend: **[C]** = confirmed from code/data (evidence given), **[I]** = inferred (reasoning given).
Helper scripts written for this note (all in `scratchpad/tools30/`):
`pmbcfg.py` (RPMB .cfg/.tpl parser), `rdb.py` (route_db array dumper), `fields.py` (RoseRT `$rtg_*_fields` dumper),
`swmap.py` (switch-table → handler mapper). Decoded example: `tools30/PMB_1.decoded.txt`.
psAppTar was extracted to `scratchpad/psapp_x/psApp/` (new dir; originals untouched).

---------------------------------------------------------------------------------------------------
## 1. Panel type IDs (CPL sign-on panel type)

### 1.1 Type code → name → server capsule  [C]
Source: `CapPanelContainer_Actor::transition16_SignOnT` @0x172790. It calls
`getMaskedPanelType(CPanelIdentifier)`, subtracts 2, bounds-checks `<= 0xe5`, then jump table @0x172c70.
Each case does `CPanelDeviceTable::setPanelType(dev, <code>)` then `Frame::incarnate(<RTActorClass>)`.
Names cross-checked with `CWrapper::PanelTypeCodeToString(EPanelTypeCodes)` @0xa9afc0 (jump table @0xa9aff0).

| code | hex  | name (PanelTypeCodeToString) | capsule incarnated | psApp dir |
|-----:|------|------|------|------|
| 2   | 0x02 | UCP  | CapUCPControlPanel  (SMS7000 UCP) | UCP |
| 3   | 0x03 | MB8  | CapMB8ControlPanel  | MB8 |
| 4   | 0x04 | P32  | CapP32ControlPanel  | P32 |
| 9   | 0x09 | CLN  | CapCLNControlPanel  | CLN |
| 10  | 0x0a | EDP  | CapEDPControlPanel  | EDP |
| 16  | 0x10 | PXS  | CapPXSControlPanel  | PXS |
| 17  | 0x11 | PXD  | CapPXDControlPanel  | PXD |
| 18  | 0x12 | PXYE | CapPXYEControlPanel | PXYE |
| 19  | 0x13 | P48  | CapP48ControlPanel  | P48 |
| 32  | 0x20 | RXY  (Encore XY)  | CapRXYControlPanel  | RXY |
| **40** | **0x28** | **RPMB (Encore PMB)** | **CapRPMBControlPanel** (RTActorClass @0x4a9088; case @0x173310) | **RPMB** |
| 44  | 0x2c | RBPS (Encore BPS) | CapRBPSControlPanel | RBPS |
| 49  | 0x31 | R48B (Encore 48B) | CapR48BControlPanel | R48B |
| 54  | 0x36 | RUCP (Encore UCP) | CapRUCPControlPanel | RUCP |
| 55  | 0x37 | RCLN | CapRCLNControlPanel | (none in this DB; ECLN dir exists) |
| 129 | 0x81 | COS  | CapCOSControlPanel  | COS |
| 130 | 0x82 | MCO  | CapMCOControlPanel  | MCO |
| 132 | 0x84 | SVR  | CapSVRControlPanel  | SVR |
| 136 | 0x88 | SCP  | CapSCPControlPanel  | SCP |
| 137 | 0x89 | MB4  | CapMB4ControlPanel  | MB4 |
| 175 | 0xaf | JEP  | CapJEPControlPanel  | JEP |
| 230 | 0xe6 | KSD  | CapKSDControlPanel  | KSD |
| 231 | 0xe7 | KMD  | CapKMDControlPanel  | KMD |

Any other code → default case @0x1738b0 logs `"CapPanelContiner::SignOnT : Unknown panel type "` (str @0x1726e0)
(manual sign-on error `UNKN_PNL`).

### 1.2 Panel type word encoding / soft-panel bit  [C]
* `CapCPLProxy_Actor::getPanelType(Us)` @0xe36860: `if ((t & 0xff00) == 0x8000) t &= 0x00ff;` → returns low byte for soft panels, full word otherwise.
* `CapCPLProxy_Actor::getPanelTypeIsKnown(Us)` @0xe366d0: same masking, then accepts exactly
  {2,3,4,9,10,0x10..0x13,0x20,0x28,0x2c,0x31,0x36,0x37,0x81,0x82,0x84,0x88,0x89,0xaf,0xe6,0xe7} — identical set to the table above.
* `CPanelIdentifier::getPanelTypesIsASoftPanel()` @0xfc93e0: `((type@+0x10) & 0xff00) == 0x8000`.
* `getAbsolutePanelType(SSignOnInfo)` @0xe36830: just returns the u16 type field of SSignOnInfo (no transformation).
* `CPanelDevice::getMaskedPanelType` @0x72ef30 = type & 0xff.
**⇒ Hardware PMB signs on with panel type 0x0028; a "soft PMB" would be 0x8028.**

### 1.3 NetConfig class-ids (gvg/NetConfig/EncorePanels.xml)  [C]
These are **NetConfig device class ids for firmware download, not the CPL panel type**:
PMB = 1146961312 (0x445d3da0, 10BaseT, `cpclient_APP.bin`) / 1683832224 (0x645d3da0, 100BaseT, `cpclientE66_APP.bin`);
BPS 1146961012 / 1683831924; XY 1146961212 / 1683832124; 48B 1146961112 / 1683832024; KSD 1196872713 / 1733743625;
KMD 1196872813 / 1733743725; ENC-UCP-XY 1834742624; ENC-CLNT 1834742524; JEP100 1683855626 / 341678346.
Relevant only if the virtual panel also wants to answer NetConfig discovery (not needed for CPL sign-on) [I].

---------------------------------------------------------------------------------------------------
## 2. PMB panel model (CapRPMBControlPanel_Actor, base CapRControlPanelBase_Actor)

### 2.1 Button map: 48 locations  [C]
* `CapRPMBControlPanel_Actor` ctor @0x4a90ed: `m_usMAXBUTTONS (= +0xfac) = 0x30` (48).
* `CRPMBBufferHandler::readConfig` @0x8901e0: `[ebp-0x6c] = 0x30`, loops location 1..48.
* `CConfigurationTemplateRPMB::setPMBButtonConfiguration` @0xf05bb0 builds defaults with `CButton::setButtonLocation(1..)`.
* Button events: `CapCPLProxy_Actor::processButtonEvent(CSendEvent)` @0xe35020 does
  `CPanelActionMessage::setLocationId(CSendEvent::getDevice())` and sends `ButtonDown` if EID==0x44d, `ButtonUp` if EID==0x44e.
  **The "device" number in the CPL SendEvent is used directly as the button location (1..48).** [C]
  (`CapRControlPanelBase_Actor::m_SoftPanelButtonOffset` @0x228944 = 0x40; no code references found → unused for hardware PMB [I].)

Button location → function (default PMB config; type codes named by
`CWrapper::AssignmentTypeCodeToString(ECommonButtonTypes)` @0xaa8270; bus layout by
`CapRPMBControlPanel_Actor::initDisplayAndButtonNumberingPMB` @0x4ab670):

| loc | type | function (default) | physical (manual Fig.13/14) |
|---:|---:|---|---|
| 1 | 82 | Destination / Identification ("Dest ID") | left group row1 col1 |
| 2 | 23 | Level Mode ("Level") | row1 col2 |
| 3 | 43 | Source Mode ("Src") | row1 col3 |
| 4 | 18 | Destination Page Mode ("Dest Page") | row2 col1 |
| 5 | 24 | Level Page Mode ("Level Page") | row2 col2 |
| 6 | 44 | Source Page Mode ("Src Page") | row2 col3 |
| 7 | 0  | Not Assigned | row3 col1 [I] |
| 8 | 39 | Salvo Page Mode ("Salvo Page") | row3 col2 |
| 9 | 16 | Chop | row3 col3 |
| 10 | 81 | CE / Clear | row4 col1 |
| 11 | 41 | Shift ("Shift A") | row4 col2 |
| 12 | 0  | Not Assigned | row4 col3 [I] |
| 13 | 32 | Previous | Prev (under left group) |
| 14 | 27 | Next | Next |
| 15,16 | 911633 | **no hardware button** (911633 = PnlText "BtnLocBd: hardware defined button number does not exist") | — |
| 17..32 | 89, index 0..15 | Keypad Set key 0..15 (16-key keypad) | centre keypad |
| 33..48 | 90 / 87 pairs | Prot/Hold and Take/Load per bus (below) | right side |

1..14 + 17..32 = the "30 user-defined programmable buttons" of the manual. Types 87 and 90 are not in the
assignment-name table: they are the fixed bus buttons — 90 = Protect/Hold, 87 = Take/Load [C: matches
initDisplayAndButtonNumberingPMB setting Protect_Hold=33/Take_Load=34 for bus 0 and cfg locations 33=type 90, 34=type 87].
Other assignable type codes: 0 Not Assigned, 16 Chop, 17 Clear, 18 Dst Page Mode, 19 Dst Select, 22 ID, 23 Level Mode,
24 Level Page Mode, 25 Level Select, 27 Next, 28 Next Dst, 30 Next Src, 31 PnlLock, 32 Previous, 33 Prev Dst, 35 Prev Src,
36 Protect, 38 Salvo Mode, 39 Salvo Page Mode, 40 Salvo Select, 41 Shift, 43 Source Mode, 44 Source Page Mode,
45 Source Select, 47 Store, 48 Take, 49 Tally Level, 50 Undo Take, 51 AreaMode, 52 AutoTly, 53 Lock-Protect, 54 Keypad Local
Source, 55 Keypad Filter, 56 Panel Enable, 62 Take All, 66 Preset Source, 67 Next Area, 68 Previous Area, 80 All Level-Config,
81 CE/Clear, 82 Destination/ID, 83 Level-Prev, 84 Level-Next, 86 Source/ID, 88 Tally Level-ID, 89 Keypad Set, 91 Display Alias
Names, 93 Destination Mode, 94 PreVu, 95 Level/Inverse, 100 Keypad Anywhere, 101 Keypad2, 102 Menu, 103 Up, 104 Down,
105 CFG, 106 No Change, 107 Park, 108 Src Cat Select, 110 Src Cat Mode, 111 Destination Ganging Opt 2; audio 2..9. [C]

### 2.2 Eight destination buses, displays and bus buttons  [C]
`initDisplayAndButtonNumberingPMB` @0x4ab670 (per bus: setStatusDisplayNumber, setDestinationDisplayNumber,
setProtect_HoldButtonNumber, setTake_LoadButtonNumber; and setButtonIndex/Bus = bus):

| bus (0-based) | manual label | Status display # | Destination display # | Prot/Hold btn | Take/Load btn |
|---:|---|---:|---:|---:|---:|
| 0 | Status/Destination 1 | 3  | 4  | 33 | 34 |
| 1 | 2 | 7  | 8  | 37 | 38 |
| 2 | 3 | 11 | 12 | 41 | 42 |
| 3 | 4 | 15 | 16 | 45 | 46 |
| 4 | 5 | 5  | 6  | 35 | 36 |
| 5 | 6 | 9  | 10 | 39 | 40 |
| 6 | 7 | 13 | 14 | 43 | 44 |
| 7 | 8 | 17 | 18 | 47 | 48 |

(The hardware numbering runs column-wise: top-row bus k then bottom-row bus k+4.)
Display numbers 1 and 2 are therefore left for the Preset and Level displays (actor fields
`m_panelStringMessage_Preset` +0xfb0 and `m_panelStringMessage_Level` +0xf6c) [I – numbers not directly seen].
Display width: 8 characters (manual: "three 8-character readouts" for Status/Preset/Level on BPS/XY-class panels; panel/salvo
names limited to 8 chars) [I for PMB]. Display strings are sent with `PanelAppsProtocol::sigStringMessage(CPanelStringMessage)`
(fields: m_strTextMessage, m_nMessageIndex, m_nMessageType(EPanelMessageTypes), **m_nMessageField = display number**,
m_specialCharacterField, m_nMessageArea, m_bDisplayAliasName — `_19CPanelStringMessage$rtg_..._fields` @0xfcc280) [C fields; I that Field=display #].
Lamps: `PanelAppsProtocol::sigTallyLampMap(CTallyMap)` (13 call sites in RPMB), intensity/blink via sigSetLampIntensity,
sigSetDisplayIntensity, sigSetBackLightingIntensity, sigSetLampBlinkRateMessage [C].

### 2.3 Operating model (manual ch.3 "PMB Panel" + code)  [C manual / C code names]
* Modes (states in RPMB actor: enter9_LevelModeS, enter10_DstModeS, enter11_LvlPageModeS, enter12_SvoPgModeS,
  enter13_DstPgModeS, enter14_SourceModeS, enter16_SalvoModeS, enter17_ChopModeS, enter18_SrcCategoryModeS; plus
  Wait_ForRouterOnline / Wait_ForConfig).
* **Load a destination to a bus**: press Dest/ID (loc 1) → Dest mode; choose destination into Preset display with Prev/Next (13/14)
  or keypad prefix+suffix (17..32, CE/Clear 10); press the bus's Take/Load (e.g. loc 34 for bus 0) → destination loaded into that bus.
  Or Dest Page (loc 4) pages 8 destinations onto the 8 buses (page sets, see §3).
* **Take**: press Src (loc 3) → Source mode; select source into Preset (Prev/Next or keypad: on this site keypad set "SBS" =
  prefix "SRC" + digit suffixes → e.g. SRC 1 2 = SRC12); press the bus's Take/Load → server calls
  `CapRControlPanelBase_Actor::setRouterTakeRequest(CIndexSource, CIndexDest, Bitset_32 levels, ...)` @0x22ad80
  (callers in RPMB: transition399_False, 473/475_False, scroll-take 465/466, knob 481/482, setUndoLastTake) [C callers].
  Status display of that bus then shows the new source name (router change → DstChgStatusT / RouterChangeT transitions →
  setStatusDisplay → sigStringMessage) [C names / I flow].
* **Breakaway**: Level Page (loc 5) → the 8 status displays show the levels of the preset destination; toggle Take/Load to select
  levels, then Src mode + Take. Breakaway shown with `*`.
* **Level tally**: Level (loc 2) + Prev/Next chooses which level each bus reports; ALLLVL = default tally level (cfg field 24).
* **Protect**: bus Prot/Hold (e.g. loc 33) toggles protect (`setRouterLockProtectRequest`, transitions ProtectT/UnProtectT,
  SLockT/HLockT/SoftUnlockT/HardUnlockT/ForceUnlockT). Own protect = blinking lamp, others' = steady.
* **Salvo**: Salvo Page (loc 8) → salvos shown on the 8 status displays; Take/Load fires it (`setRouterSalvoRequest`).
* Dest/ID pressed again when lit → panel ID sequence (IP, name, area, dest, level…).
* Lamp/state refresh helpers: setTallyTakeLoadButtons, setTallyProtectHoldButtons, setTallyKeypadButtons, setTallySrcMode,
  setTallyDstMode, … refreshButtonLamps/refreshDisplays [C names].
* The RPMB actor also contains initDisplayAndButtonNumberingEDP/MB4/MB8 (@0x4e1170/0x4e1bf0/0x4e36c0) — the same code models
  the SMS EDP/MB8/MB4 multibus layouts [C names].

---------------------------------------------------------------------------------------------------
## 3. Site configuration on this controller

### 3.1 How panels are defined  [C structure / I lookup rule]
* The panel server DB lives in `ctl/psAppTar` (tar of `psApp/`; `ctl/psApp/` on flash is empty — the server extracts the
  tar at boot: strings "extractPSDB psAppTar does not exist!", "C:/psApp folder does not exist").
* **There is no panel→IP table.** A panel is identified by its **name** (≤ 8 chars, manual sign-on error `PNL_NAME`) and
  type: `CapPanelContainerBase_Actor::getPanelHandle` @0x193530 → `CPanelDeviceTable::findName(name)`; if not present,
  `storePanelInfo` creates an entry. Duplicate names → `DUP_NAME`; >128 panels → `MAX_PNLS` [C manual strings; C findName/storePanelInfo].
* Per-panel config = `psApp/Panels/<TYPE>/<PanelName>.cfg` (TYPE dir = PanelTypeCodeToString name, e.g. RPMB). `*.tpl` = templates.
  Loaded by `CapPanelConfigDatabaseContainer::getPanelConfigRPMB` @0x7c9fe0 → `CRPMBBufferHandler::readConfig` @0x8901e0.
  A panel whose name has no .cfg gets "the default configuration defined for each panel type" (install manual §2, GSC
  panels) — i.e. `Default.tpl` [I].
* Existing PMB configs on this site (Panels/RPMB): PMB_1 … PMB_7, PMB_777, PMB_TEMP, ING.1-26, N.ING126, N.MULTIV.
  Other types: R48B (42 files: DANJANG1/2, RSW1_1…, TX.CNTRL, V_MAN, …), RBPS (DANJANG0, OFCE_TX, RSW1_2, RSW2_2, RSW3_2), RXY (XY_1).
  **A virtual panel signing on as type 0x28 with name e.g. "PMB_TEMP" or "PMB_1" would pick up that existing config** [I];
  using an existing name while the real panel is online → DUP_NAME.

### 3.2 RPMB .cfg format (comma separated, one line)  [C — field order from readConfig switch @0x890420, 76 cases]
Parser: `tools30/pmbcfg.py`. Fields (1-based, 649 tokens total):
1 BackLighting, 2 ChopLocked, 3 DstChangeLocked, 4 DstModeTimeIn on, 5 HoldPreset, 6 IDType3Lock, 7 LevelChangeLock,
8 MonitorControl, 9 MultipleProtect, 10 MonitorOnly, 11 ProtectLocked, 12 HoldBreakaway, 13 SalvoLocked, 14 SelfProtect,
15 SrcModeTimeIn on, 16 UndoLocked, 17 EnablePassword, 18 DisplayAliasNames, 19 DisplayErrorCodes, 20 BacklightBrightness,
21 LowTallyBrightness, **22 = 48 × (type,index,area)**, 23 DefaultDestinationPageName, 24 DefaultTallyLevel bitset,
25 DstModeTimeIn s, 26 DisplayBrightness, 27 DisplayMessages (1/10 s), 28 DefaultDstArea, 29 SrcModeTimeIn s,
30 KeypadSet1, 31 KeypadSet2, 32 LevelExclSet, 33 SalvoExclSet, 34 DstExclSet, 35 AreaExclSet, 36 DstPageSet,
37 SalvoPageSet, 38 SrcPageSet, 39 AutoTally, 40 SoftLock, 41 HardLock, 42 Protect, 43 ForceUnlock, 44 LockProtectOverride,
45..52 DstMonitor[0..7], 53 KeypadLocalSource, 54 KeypadAreas bitset, 55 AlphaSortRCENames, 56 KeypadSearchFilter,
57 FlashingLED, 58 ShiftLatching, 59 KeypadIsDstMode, 60 QCDestination, 61 ButtonBlinkRate, 62 LevelPresetLatching,
63 PresetSwap, 64 PanelGroupName, **65 = 48 × (bus,prefix,suffix)**, **66 = 48 × secondary (type,index,area,prefix,suffix,bus)**,
67 SrcCategorySet, 68 DefaultSrcCategory, 69 DisplayLastSalvo, 70 StoreOperatorChanges, 71..76 Display DstAreaName/DstName/
SrcAreaName/SrcName/TallyLevelName/TielinePath.
Note: in **PMB_1, PMB_4, PMB_5, PMB_6, ING.1-26, N.ING126 the Protect function is off and HardLock is on** (fields 41/42);
the templates/others have Protect on.

### 3.3 System sets (psApp/System)  [C data; I meaning of some columns]
* Keypad: `.kpd` = `ver,PrefixSet,SuffixSet,`; `.pft` = `ver,16 prefix keycaps`; `.sft` = `ver,16 suffix keycaps`.
  SBS.kpd = `1,SRC-,Default,` → prefixes {SRC} + Default.sft digits {1,2,3,,4,5,6,,7,8,9,,,0,,} (keypad layout 4×4: 1 2 3 _ / 4 5 6 _ / 7 8 9 _ / _ 0 _ _).
  Default.kpd = Default.pft {VTR,PDR,NET,REM,CG,ENG,VCR,CAM,EDIT,BLACK,AUX,BARS,FS,STU,CART,test}; Default2 = PDR1..9,VTR1..7 / A..P.
* Dest page set `.dps` = `ver, pageName, n, pageName, n, …`; dest page `.dpg` = `ver, 8 × (dstIndex, area, flag)` (dstIndex 1-based into RT_DSTS, 0 = empty).
  e.g. PMB1P.dpg = 32 OTB1.MUX, 51 VCR.5, 33 OTB2.MUX, 53 VCR.7, 19 OTB1M1, 22 OTB1M2, 20 OTB2M1, 23 OTB2M2.
* Site PMB panels → destination pages (resolved via RT_DSTS):
  - PMB_1: PMB1P (above), PMB1-2P (OTB1M1 OTB1M2 OTB2M1 OTB2M2 VCR.4-7)
  - PMB_2 / PMB_3: ING.1..ING.24 in 3 pages; PMB_4: COM.MUX1-7, TRACER/ST-ONAIR/…, TX-3..TX-7, TIE.TX1/2, FS-6 (+RACK.MON on each page)
  - PMB_5: LSM1-1..4, LSM2-1..4 / TRACER; PMB_6: LSM3-1..6, LSM4-1..6 (+LSM.MON); PMB_7: VCR.10..32, EDIUS, FCP, SEND.1..10 (7 pages)
  - PMB_TEMP (and ALL_PMBt.tpl): ALL_1P..ALL_8P = dsts 19..89 = nearly all named destinations; N.MULTIV: VIP multiviewers; ING.1-26 / N.ING126: ING subsets.
* Source side: SrcPgSt/Default (Default1..4 = sources 1..32), SrcCat AllSrcs, exclusion sets all "Default" (DstExcl Default.dxl = "165,").
* Others/SvoIndex.csv: salvos 1toAll, 2toAll, Diag32, Diag32i.

### 3.4 Router database (ctl/route_db)  [C]
Text "CBNP"-style files: `;Name{ :Field … }`, arrays list `:Field` names then one `[len]=string` or `=int` per field per row.
* RT_SRCS `;Inputs[256]` fields Ref, Ident, HWClass, Flags, Levels(bitmask), TLMonSrc. Sources are generic **SRC1..SRC224**
  (1..128 Levels=1 → "MAIN 128"; 129..224 Levels=2 → "BACKUP 96"; 225..256 empty).
* RT_DSTS `;Outputs[256]` fields Ref(name shown on panel), Ident, HWClass, Flags, Rule, Levels, PrimaryLevel.
  1..128 on level 1, 129..224 on level 2. Named: 1-6 LSM3-x, 13-18 LSM4-x, 19-24 OTBnMn, 25-31 COM.MUX1-7, 32-34 OTBn.MUX,
  35 TRACER, 36 ST-ONAIR, 37 ST-PGM, 38-40 STDBACK1-3, 41 DANJANG, 42 SP.ENG, 43 SP.PROD, 44 MORNING, 45/46 ANA1/2, 47 OFCE.WALL,
  48 VID.DESK, 49 RACK.MON, 50-55 VCR.4-9, 56 AUD.DESK, 57 IS.PROJEC, 58 LSM.MON, 59-62 TX-3..6, 63-65 RSW-1..3, 66-68 VCR#1-3,
  69-72 LSM1-x, 73-76 LSM2-x, 77-80 VIP4.3-x, 81-84 VIP8.4-x, 85/86 S.CONV.1/2, 87 STUD.CAM, 95/96 TIE.TX1/2, 99 FS-6, 100 TX-7,
  103-127 ING.1-25, 129-138 SEND.1-10, 139-161,173 VCR.10-32, 162/163 EDIUS.1/2, 164-168 FCP.1-5, 169 TEST, 170 PAM13G, 172 SCAN.SUB;
  rest DSTnnn. (Some Refs are 9 chars, e.g. IS.PROJEC, OFCE.WALL — longer than an 8-char display [I truncation].)
* RTE_LVLS / LVLS32: 32 levels, level 1 "MAIN 128" type 9, level 2 "BACKUP 96" type 9, others unused.
* R4_CFG: ConfigName "2013_SBS TS1", StartMode "Sync Router", FnMode "Slave Router", FnParam 192.168.0.100, Area 1 "Default area",
  tcode PAL. R4_MODE online=1. gvgMtrx0 contains matrix interface IP 192.168.1.6 [C string; I meaning].
* D_NAME1 / U_NAME1: binary, effectively empty (no alias name tables in use).
* Salvos (`ctl/Salvos/*`, `;FiledSalvo`): Connects[32] rows Type, Dst, Src, Value, Dst_Lvl, Src_Lvl with Dst/Src =
  (area<<16)|(index-1) (e.g. 65536 = area 1 index 1), Dst_Lvl=7 bitmask; From=192.168.0.101, App "!App_App_RClient".
* ctl/PnlText.csv: `code,shortText,description` error table 911200..911779 (911600 = OK/0xde8f0, 911700 = NO_LICNS/0xde954,
  911633 BtnLocBd, 911628 NoConfig, 911639 PROTECT, …).

### 3.5 Panel-server / redundancy settings  [C text; I field meaning]
* `ctl/PSMode` = `192.168.0.101,192.168.0.100,0,2014 SOCHI_CP,0,-1,1,`.
  Parsed by `CConfigDataBufferHandler::readPSModeContents` @0x83b050 in call order setMirrorIP, setMasterIP, setMode(sscanf),
  setDBName, setOffline(sscanf), then two more longs. ⇒ Mirror CPS 192.168.0.101, **Master CPS 192.168.0.100**,
  mode 0, PS DB name "2014 SOCHI_CP", offline 0, extra -1, 1 [I: mapping by call order].
  Both SCBs are panel servers; send CPL to UDP 6000 of the active (master) one.
* `ctl/CPStime` = 20110106040427 (PS DB timestamp used for master/mirror sync).
* `ctl/ENCONFIG.ini [CPS]`: PBlock=Enable (subordinate CPS does not update panel displays), RBlock=Enable (subordinate CPS
  does not perform router operations), NPBlock=Disable, FDelay=0 (default 6 frames route delay). ⇒ A virtual panel signed on
  only to the subordinate server would get no display updates and its Takes would be blocked [I from ini comments].

---------------------------------------------------------------------------------------------------
## 4. Soft-panel licensing

### 4.1 Where the license is checked  [C]
Only in `CapPanelContainer_Actor::transition16_SignOnT` @0x172790, and **only if `getPanelTypesIsASoftPanel()` is true
(type high byte == 0x80)** (test @0x1728b7/0x1728c3):
```
if (soft) {
   n = getNumberOfSoftPanels();            // @0x11b9a0 = (sysGetFeatureMask() & 0x1fe) >> 1   (hardware feature mask)
   setLicenseValue(n);                     // CLicenseManager::setLicenseValue (ignored if n>0x80 && n<0)
   if (incrementLicenseCount() != 911600)  // CLicenseManager::incrementCount @0xfc56c0: if count < value → ++count, 911600 else 911700
      { sendSignonFailureMessagetoPanel(id, 911700 /*NO_LICNS*/); deletePanel(); log "License Manager denied panel …" ; return; }
   setPanelTypeIsASoftPanel(dev, true);
} else
   setPanelTypeIsASoftPanel(dev, false);   // @0x172c00 – no license logic at all
```
Removal (`transition21_removePanelT`) decrements only for soft panels (uses CPanelDeviceTable::getPanelTypeIsASoftPanel).

### 4.2 Other license-related objects  [C]
* `CSoftPanelMessage` fields: m_lNumberOfSoftPanelsConnected, m_lNumberOfSoftPanelsAllowed, m_strCPServerVersion,
  m_strErrorMessage — built in `CapPanelContainer::transition107_RcvCPServerVersionT` and forwarded by
  `CapCPLProxy_Actor::transition29_RcvServerVersionT` (informational message to the soft panel).
* `CSoftPanelLicenseData` is constructed in `CapCPLMessageAgent_Actor::processParamServiceArticle` @0xe61300 for param IDs
  0x1f44 (→ sigSoftPanelLicensesAssignedRequest) and 0x1f45 (→ sigSoftPanelLicensesUsedRequest); same function:
  0x1f46 = kPIDServerSoftwareVersion (CVersionData), 0x1f47 = kPIDSignOnError (CSignOnErrorData), 0x2011 = SignOn (CSignonData),
  0x206d/0x206e/0x2070 other.
* Manual: `NO_LICNS – None or insufficient licenses (Soft Panel only)`.

### 4.3 Consequence for a virtual PMB  [C for the check; I for the rest]
A virtual panel that signs on with panel type **0x0028** (hardware RPMB) never touches the License Manager — no license is
required and the feature mask is irrelevant. Remaining blockers are the ordinary sign-on checks: known type, unique name
(≤8 chars, not currently online, not being edited in OUI → OUI_EDIT), panel count ≤128, duplicate IP/port checks in
CapCPLProxy (getIPAddressIsDuplicate / getNameIsDuplicate), and redundancy (talk to the master CPS; PBlock/RBlock).
Signing on as 0x8028 would require `(featureMask & 0x1fe) >> 1` ≥ number of soft panels — unknown on this unit.
