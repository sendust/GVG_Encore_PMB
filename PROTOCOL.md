# Encore CPL 패널 프로토콜 정리 (1단계: 정적 분석)

대상: Grass Valley Encore V1.8.1 컨트롤러 이미지 `encore` (VxWorks i386, 심볼 포함)
작성: 2026-12-14 · 상태: **정적 분석만 완료, 실제 장비 패킷으로 검증 전**
상세 근거(함수명·주소, 확인/추정 구분): `notes/10-inbound.md`, `notes/20-outbound.md`, `notes/30-pmb-and-config.md`
코덱 + 오프라인 자가 테스트: `cpl.py` (`python3 cpl.py`)

## 1. 전송 계층
- UDP. 패널 서버 수신 포트 **6000** — 근거: `CapCPLProxy_Actor::transition2_SetCPLRcvr` e37058~e3707e,
  `CCommAddress(0x1770=6000, "0.0.0.0")` → `setReceiveAddress`. (Routing Products Protocols Manual 에는 CPL/6000 언급 없음; 그 문서의 이더넷은 RCL/Native TCP 12345)
- 서버의 응답 포트(`getPortNumberToSend` e36a50): 패널 송신 포트 P 가 6003~6260 이면 **P+1**, 그 외에는 **6000**.
  → **실장비 확인 (2026-12-14, firemac tcpdump): 패널이 6003 에서 보내도 서버는 항상 패널 IP 의 포트 6000 으로 보냄**
    (서버 송신 포트는 메시지마다 바뀌는 임의 포트). 위 규칙은 실제로는 적용되지 않음 (바이트 순서 문제로 추정).
  → 한 IP 에 패널 한 대. 가상 패널 여러 대는 패널마다 IP 를 따로 주고 모두 포트 6000 사용.
- `kFrameCPLanPort` = 5000 은 매트릭스 프레임용 CPL 포트로 보임 (패널과 무관, 추정).
- 서버는 패널을 (IP, 포트)로 찾음 → sign-on 이후 모든 이벤트는 같은 IP:P 에서 보내야 함.
- 이중화: 마스터 192.168.0.100, 미러 192.168.0.101 (PSMode, 추정). PBlock/RBlock=Enable → **마스터에 붙어야** 표시·Take 가 동작.

## 2. CPL 헤더 (12바이트, big-endian)
| off | 크기 | 필드 |
|---|---|---|
| 0 | u16 | version = 2 |
| 2 | u16 | token |
| 4 | u16 | returnId (0 = 응답 불필요) |
| 6 | u16 | payload 길이 |
| 8 | u32 | checksum = 앞 u16 4개의 합 |

한 datagram 에 여러 메시지가 이어질 수 있음. 서버는 패널로부터 token 5 / 0x10 / 0x11 만 처리.

| token | 이름 | 방향 |
|---|---|---|
| 0x05 | SendEvent: `u16 eventId, u16 0, u32 device` | 양방향 |
| 0x06 | Set: `u16 paramId, u16 0, u32 device, value` (타입 필드 없음) | 서버→패널 |
| 0x10 | Issue (파라미터 article 묶음) | 패널→서버 (sign-on) |
| 0x11 | ReturnCode: `i32 result` | 양방향 (서버는 수신값 무시) |

## 3. 패널 → 서버
**Sign-on** — Issue, payload 88바이트
```
Issue:   u16 rqstID, u16 serialNbr, u16 serviceID=3, u16 articleCount=1
Article: u16 PID=0x2011, u16 0, u32 instance, u16 size=0x44, u16 type=0x14
SSignOnInfo(68): u32 panelType (0x0028 = PMB 하드웨어), char name[64] (NUL 종료, 8자 이하)
```
- 0x8000 비트(소프트 패널)를 켜면 라이선스 검사 → **켜지 않음**. 0x0028 은 라이선스 매니저를 거치지 않음.
- 거부 사유: 알 수 없는 타입 / 이름 중복(대소문자 무시) / 이름 길이 초과 / OUI 편집 중 / 128대 초과.
  거부 시 서버가 Set 0x1F47(에러 문자열) 송신. 성공 시엔 별도 응답 없이 표시·램프 갱신과 poll 이 시작됨.
- 이름은 패널 설정 파일 키(`Panels/RPMB/<name>.cfg`). 기존 이름(예: `PMB_TEMP`)이면 그 설정을 사용, 새 이름이면 기본 템플릿 (추정).

**이벤트** — SendEvent
| eventId | 의미 | device |
|---|---|---|
| 0x002C | online (poll 응답) | 0 |
| 0x044D / 0x044E | 버튼 down / up | 버튼 위치(1~48) |
| 0x0450 | 노브 | signed int32 delta |

## 4. 서버 → 패널
| 종류 | ID | device | 값 |
|---|---|---|---|
| Poll (SendEvent) | 0x0492 | 0 | 없음 → **0x002C 로 응답** |
| 문자 표시 (Set) | 0x200B | 디스플레이 번호 | 문자열 + 0x00 0x00 (이미 배치된 텍스트) |
| Tally (Set) | 0x200D | 128 | 64바이트: 램프당 4bit (byte j 하위=램프 2j+1, 상위=2j+2), 0x00 바이트는 0x88 로 대체 |
| 램프/백라이트/디스플레이 밝기 (Set) | 0x204E / 0x204D / 0x204F | 디스플레이 번호 | u16 |
| 깜빡임 속도 (Set) | 0x2051 | 디스플레이 번호 | u16 |
| IP 표시 (SendEvent) | 0x0462 | 0 | 없음 |
| 패널 이름 변경 (Set) | 0x1211 | 0 | 문자열 |
| 서버 버전 (Set) | 0x1F46 | 0 | 문자열 (소프트 패널에만) |
| sign-on 에러 (Set) | 0x1F47 | 1 | 문자열 |

- Poll: 패널마다 약 333ms. **응답 9회 연속 누락(약 3초) 시 조용히 drop.** 버튼 이벤트는 카운터를 리셋하지 않음.
- Tally 4bit (일부 추정): bit0 high, bit1 low, bit2 blink, bit3 반대 위상 blink. 레벨 비트가 없으면 소등.

## 5. PMB 패널 모델
- 버튼 48 위치. 1 Dest/ID, 2 Level, 3 Src, 4 Dest Page, 5 Level Page, 6 Src Page, 8 Salvo Page, 9 Chop, 10 CE/Clear, 11 Shift, 13 Prev, 14 Next, 17~32 키패드(16), 33~48 버스 8개의 Prot/Hold·Take/Load 쌍.
- 버스 b(0~7): Prot = 33+2k, Take = 34+2k, k = 0,2,4,6,1,3,5,7 (열 방향 배치).
  상태 디스플레이 3,7,11,15,5,9,13,17 · Destination 디스플레이 4,8,…,18.
- Take: Src 모드 → 소스 선택(Preset) → 해당 버스 Take/Load → 서버가 라우터 Take 요청 → 문자·Tally 로 결과 표시.
- 현장 PMB 패널 이름: PMB_1~7, PMB_777, PMB_TEMP, ING.1-26, N.ING126, N.MULTIV (버스별 Destination 은 notes/30 참고).

## 6. 미확인 사항 — 패킷 캡처로 검증할 것
1. 실제 패널이 0x002C 를 poll 마다 보내는지, 자체 주기로 보내는지.
2. Sign-on 직후 실제 메시지 순서 (문자·Tally 초기 전송, 밝기 설정 등).
3. Tally 4bit 의미 (색상/밝기/깜빡임), 디스플레이 1·2 의 용도와 폭(8자 추정).
4. 이름 최대 길이: 분석 결과가 8자와 9자로 엇갈림 → **8자 이하 사용**.
5. 실제 패널의 송신 포트와 서버 응답 포트(P+1) 관계.
6. 미러 서버에도 동시에 sign-on 하는지 (실제 패널의 이중화 동작).

### 캡처 방법 (NIC 연결 후)
```
sudo tcpdump -i <encore-nic> -s0 -w pmb.pcap 'udp and (portrange 6000-6261)'
```
실제 PMB 패널 한 대의 전원 투입(sign-on) → 버튼 몇 개 → Take 1회 → 전원 차단(drop) 순서로 캡처하면 위 미확인 항목 대부분을 확인할 수 있음.
`cpl.parse()` 로 그대로 디코딩 가능.

## 6-1. 실제 캡처 검증 결과 (2026-12-14, VideoTP 포트 미러링, 284초)
캡처: `/home/sendust/encore/encore_passive_new.pcap` · 해석: `tools/cpl_pcap.py` · 타임라인: 패널 재부팅(49~60초) 후 조작.

**확인됨**
- 패널 서버 2대: **192.168.21.2 (마스터)**, **192.168.21.3 (미러)**. CF 덤프의 192.168.0.100/101 은 옛 설정.
- 패널 192.168.21.154 / MAC 00:b0:09:01:79:81, 이름 `VideoTP`, 타입 0x0028, 포트 6000 고정.
- 패널은 **모든 메시지를 두 서버에 각각** 보냄 (sign-on, 버튼, poll 응답). sign-on 은 서버마다 약 100ms 간격 2회.
- 두 서버 모두 poll (서버당 평균 ~355ms, 서버 송신 포트는 매번 바뀌는 임시 포트). 패널은 poll 마다 즉시(~1ms) ONLINE 응답을 **서버 IP:6000** 으로 보냄.
- 문자열·Tally·밝기는 **마스터(.2)만** 보냄 (PBlock). 미러는 poll 만.
- sign-on 직후 순서: Tally(전부 소등) → "NoConfig"/"No Router" 문자열 → 2번째 sign-on 후 밝기 4종(Disp 5, Lamp 3, Backlight 3, Blink 10) → "UPDATING" → 전체 디스플레이/램프 갱신. 별도의 sign-on 응답 메시지는 없음.
- 문자열: 디스플레이 폭 **8자**. 8자를 꽉 채운 문자열은 NUL 없이 뒤에 쓰레기 바이트가 붙어 옴 → 앞 8자만 사용.
- 디스플레이 배치: D1 = Preset/키패드 입력, D2 = 레벨(`ALLLVL`) 또는 `KEYLOCAL`. 버스 b 의 (소스, Destination) =
  (3,4) (7,8) (11,12) (15,16) (5,6) (9,10) (13,14) (17,18). VideoTP 는 6개 버스 사용: DST-202, 203, 204, 205, 206, 207.
- Take 버튼: 버스0 = 34, 버스2 = 42 → 정적 분석 공식 (Take = 34+2k, k = 0,2,4,6,1,3,5,7) 과 일치. Take 직후 해당 버스 소스 디스플레이가 바뀜 (예: btn 34 → D3='SRC-3').
- 키패드 17~32 (4×4): `1 2 3 _ / 4 5 6 _ / 7 8 9 _ / _ 0 _ _`. 대기 상태의 첫 키는 prefix(`SRC-`) 선택, 이후 키는 숫자.
  예) 17 → 'SRC-', 17 → 'SRC-1', 27 → 'SRC-19' → btn 42 → DST-204 에 SRC-19 Take.
- btn 10 (CE/Clear): 한 번 = 입력 지움, 두 번 = Preset 해제. btn 3 (Src): 버스 디스플레이에 'SrcArea='/'DstArea=' → 1초 후 영역 번호 표시, 다른 키 누르면 복귀.
- 램프: 대부분 기능키/키패드는 3, 선택·활성 상태는 1 (Src 모드 시 lamp 3=1, 키패드 입력 중 lamp 10=1, Preset 있을 때 사용 중인 버스 Take 램프 34,36,38,40,42,46=1). 실제 색/밝기 의미는 육안 확인 필요.

**참고**: firemac enp12s0 (00:3e:e1:ce:43:07) 가 DHCP 요청을 반복 중 — 이 망에는 DHCP 서버가 없음. 고정 IP 필요.
같은 망에서 사용 중으로 보이는 IP: .2 .3 .127 .128 .131 .153 .154 (+ 서버가 ARP 하는 .41 .51 .65 .98 .109 .121 .142), 게이트웨이 후보 .1.

## 7. 분석 도구 (`tools/`)
`dis.py` (심볼 단위 역어셈블), `str.py` (VA 문자열), `rtg.py` (RoseRT 필드 테이블), `pmb/pmbcfg.py` (RPMB .cfg 파서).
스크립트 안의 경로는 세션 임시 폴더 기준이므로, 재사용 시 `ctl/encore` 위치에 맞게 수정 필요.

## 6-2. 가상 패널 sign-on 시험 (2026-12-14, firemac 192.168.21.240, 이름 VTEST1)
캡처: `/home/sendust/encore/vtest1.pcap` · 해석: `captures/vtest1.decoded.txt`
- **sign-on 성공** (타입 0x0028, 서버 2대에 각 2회). 거부 없음. 서버 응답 순서는 실제 패널 재부팅 때와 동일.
- 새 이름 → 기본 설정: 버스 8개 = DST-1..DST-8, 각 버스에 실제 라우터 소스 표시 (tally 수신 확인). Bus0 Prot 램프(33)=1 → DST-1 보호 상태로 추정.
- poll 응답 정상 (서버당 ~0.35s). 서버는 **15초마다 전체 디스플레이 재전송**.
- 응답 중단 후 **~2.1s (poll 6회)** 에 두 서버 모두 poll 중단 = drop (정적 분석 추정 ~3s 보다 짧음).
- sign-on 후 ~19s 에 응답이 멈춘 것은 사용자가 Ctrl+C 로 중단했기 때문 (프로그램·네트워크 이상 없음). enp12s0 임시 IP 는 시험 동안 유지됨.

## 6-3. 가상 패널 Destination 로드 + Take 시험 (2026-12-14, VTEST1, `vpanel.py`)
캡처: `captures/take1.pcap` (+ `take1.log`, `vpanel_VTEST1_20261214_052040.jsonl`, `take1.decoded.txt`)
- **Destination 로드 성공**: Dest/ID(1) → Next/Prev 로 Preset(D1) 을 목표 이름까지 → 버스 Take/Load. 버스 0..5 = DST-202..207 (VideoTP 와 동일). DST-1→DST-202 스크롤 ~14초, 나머지는 1~2 스텝.
- **Take 성공 (실제 라우터)**: Src(3) → Preset=SRC-5 → 버스0 Take(34) → DST-202 = SRC-5 (D3 로 확인, t=30.95s). 이전 소스는 **SRC-3**.
- Dest 모드에서는 버스 소스 디스플레이가 비고 D2='^_DEST_^'. Src 모드 진입 시 소스가 다시 표시되고 D2='ALLLVL'/'KEYLOCAL'.
  → 원래 소스는 Src 모드 진입 **후** 읽어야 함 (첫 시험에서 빈칸으로 읽어 복원 단계가 안전하게 중단됨; `vpanel.py` 수정 완료).
- 복원 완료 (take2.log): 수정된 vpanel.py 로 재접속 → 버스 재구성 → `--take 0 SRC-3` → DST-202 = SRC-3 확인.
- 패널 버스 구성(로드한 Destination)은 **재접속 시 유지되지 않음**: 다시 sign-on 하면 VTEST1 은 기본 DST-1..8 로 돌아옴 → 백엔드가 접속할 때마다 버스를 다시 로드해야 함 (또는 OUI 에서 패널 설정 저장).

## 6-4. 백엔드 실장비 시험 (2026-12-14, firemac backend/server.py)
- VTEST1 이 192.168.21.240:6000 으로 sign-on 했고, 소스 스캔 256개와 웹 UI Take 3회가 모두 OK (2.6~5 s).
- **Area 표시 모드**: Src 모드에서 Src(3)를 다시 누르면 (Preset 이 비어 있어도) 모든 버스 디스플레이가 바뀜.
  먼저 `SrcArea=` / `DstArea=` 라벨이 나오고, 약 1 s 뒤 Area 값이 나옴 (VideoTP 캡처에서는 `1`, 웹 UI 에서는 `256 SUB` 이 보임).
  Src 를 한 번 더 누르면 원래 표시로 돌아옴 (encore_passive_new 106.133 / 106.483, 111.133 …).
  이전 백엔드는 "Preset 이 비어 있으면 Src 를 누른다"는 규칙 때문에 Clear 직후 이 모드로 들어갔음.
  → 수정: Src 는 Src 모드가 아닐 때만 누름. Area 모드를 감지하면 Src 를 한 번 눌러 빠져나옴.
    버스 소스 값은 스캔한 소스 이름일 때만 반영함.
- Protect: 버스 Prot/Hold (33+2k) 버튼으로 토글 (RE: setRouterLockProtectRequest). 내 protect 는 램프가 깜빡이고, 다른 패널의 protect 는 계속 켜져 있음.
  실측 (2026-12-14): 내 protect 의 Prot 램프 = 7 (깜빡임), 다른 패널의 protect = 1. 다른 패널(VideoTP)은 이 protect 를 해제할 수 없었음.
- **키패드 세트는 패널 설정마다 다름**: VTEST1 (자기 .cfg 가 없어 Default.tpl 사용) 에서 17번 키 → `VTR`.
  Default.tpl 의 KeypadSet1 = `Default` (prefix VTR,PDR,NET,…). PMB_x / VideoTP 계열은 `SBS` (prefix `SRC-`).
  → 가상 패널도 Encore 에 패널 설정 (KeypadSet1 = SBS) 을 만들어 주면 키패드로 바로 입력할 수 있음.
  백엔드는 prefix 가 다르게 나오면 그 패널의 키패드 입력을 끄고 스크롤로 동작함.
- 서버는 BTN_DOWN 을 받으면 바로 반응함 (약 7 ms 뒤 디스플레이 전송). 그래서 스크롤 스텝은 짧게 누르고 (10 ms), Preset 표시가 바뀌는 것을 기다리게 함.

## 6-5. Dest Page (VideoTP 캡처 destpage_20261214_082921.pcap, 2026-12-14)
- Dest Page(4) 를 누르면:
  - D1 = 현재 페이지 이름, D2 = 페이지 세트 이름 (`VideoTP`). Dest Page 램프(4) = 1.
  - 버스 DST 디스플레이에 그 페이지의 DST 가 나옴. 빈 버스는 `No Route`. 소스(상태) 디스플레이는 모두 공백.
- Next(14) / Prev(13) 는 페이지를 바로 바꿈 (약 30 ms 뒤 전체 표시). 페이지를 바꾸는 즉시 그 페이지가 버스에 로드됨.
- Src(3) 를 누르면 페이지 모드를 빠져나옴. 버스에는 마지막 페이지의 DST 가 남고, 상태 디스플레이에 현재 소스가 나옴 (빈 버스는 공백).
- VideoTP 페이지 세트 `VideoTP` 는 2 페이지:
  - `VideoTP` = DST-202..207
  - `IGST` = DST-221..225 (SRC-54, 55, 56, 3, 3)
- 캡처 중에 실제 Take 도 있었음: IGST 페이지 bus 3 (DST-224) SRC-3 → SRC-5 → SRC-3 (원래대로 복원됨).
