# Encore Virtual PMB Panel Backend

이 백엔드는 GVG Encore 의 PMB 패널 여러 대를 소프트웨어로 만들고, 각 패널을 웹 UI(http route)로 조작하게 해 줍니다.
Python 3 표준 라이브러리만 사용합니다. 설치할 패키지는 없습니다.

```
backend/
  server.py          웹 서버 + 패널 관리 (실행 파일)
  panel.py           가상 PMB 패널 (CPL/UDP, asyncio)
  config.py          설정 파일, 비밀번호 해시, 세션
  cpl.py             CPL 프로토콜 codec (../cpl.py 복사본)
  static/            index.html, user.html, admin.html, style.css
  tools/encoresim.py Encore 서버 시뮬레이터 (실장비 없이 시험)
  config.example.json
  encore-vpanel.service  systemd unit 예시
```

## 실행

```bash
cp config.example.json config.json      # 처음 한 번
python3 server.py --config config.json  # --debug 로 상세 로그
```

- 사용자 페이지: `http://<서버>:8080/<route>` (예: `/VideoTP2`). route 별 비밀번호를 입력해야 들어갈 수 있습니다.
- 관리자 페이지: `http://<서버>:8080/admin`. **처음 로그인할 때 입력한 비밀번호(6자 이상)가 관리자 비밀번호로 저장됩니다.**
- 패널 목록 페이지: `http://<서버>:8080/`

## 설정 파일

모든 설정은 `config.json` 에 있습니다. 관리자 페이지에서 바꾼 내용도 이 파일에 저장됩니다.

| 키 | 설명 |
|---|---|
| `http.host/port` | 웹 서버 주소 |
| `encore.primary/backup` | Encore 패널 서버 (주 192.168.21.2, 예비 192.168.21.3) |
| `local_ip` | Encore 망 쪽 백엔드 IP (firemac enp12s0 = 192.168.21.240) |
| `panels[]` | route, name(Encore 패널 이름, 8자), port(UDP), dsts(최대 8), password(해시) |
| `aliases` | `{"SRC-1": "Color Bar"}` 소스 별칭 |
| `keypad` | 키패드로 소스를 바로 입력할지 여부. 실장비 검증 전이라 기본값은 `false` (스크롤 방식) |
| `sources_file`, `dests_file` | 관리자 "목록 스캔" 결과 (`sources.json`, `dests.json`) |
| `log_dir` | 로그 폴더 |

### 패널마다 IP 한 개 (포트 6000)
Encore 서버는 패널이 어느 포트에서 보내든 **항상 포트 6000** 으로 응답합니다 (실장비 tcpdump 로 확인).
그래서 IP 하나에 패널 한 대만 둘 수 있습니다. 패널을 추가할 때마다 Encore 망 NIC 에 IP 를 하나씩 더해야 합니다.
```bash
sudo ip addr add 192.168.21.241/24 dev enp12s0     # 두 번째 패널용
```
관리자 페이지에서 새 패널을 만들면 아직 쓰지 않은 다음 IP 가 자동으로 채워집니다.
그 IP 가 NIC 에 없으면 패널 상태가 error 로 표시되고, 위 명령이 로그에 나옵니다. 5초마다 다시 시도하므로 IP 를 추가하면 바로 접속합니다.

## 로그 (`log_dir`)

- `takes.jsonl`: 사용자가 한 Take 전부를 기록합니다 (시간, client IP, route, 패널, src/alias, dst, 이전 소스, 결과). 관리자 페이지에서 볼 수 있습니다.
- `takes.log`: 같은 내용을 사람이 읽기 쉬운 한 줄 형식으로 기록합니다 (매일 rotate, 365일 보관).
- `backend.log`: 서버, 패널, 접속, 로그인 실패 로그 (매일 rotate, 60일 보관).

## 동작 방식 요약

1. 서버가 시작되면 패널마다 sign-on 합니다 (2회, 주/예비 모두). 이어서 poll 에 응답합니다.
2. sign-on 하고 나면 `dsts` 를 bus 0..7 에 Dest 모드로 로드합니다. 재접속하면 기본 구성으로 돌아가기 때문에 매번 다시 로드합니다.
3. Take 순서: Src 모드 → 소스 선택 (키패드, 실패하면 Next/Prev 스크롤) → 버스 Take 램프 확인 → Take → 버스 소스 디스플레이로 확인 → Clear.
   - Take 램프가 꺼져 있으면 (Protect 등) Take 하지 않고 실패로 기록합니다.
4. 5초 동안 poll 이 없으면 다시 sign-on 합니다.
5. 한 패널의 조작은 한 번에 하나씩 처리합니다 (lock). 서로 다른 패널은 동시에 동작합니다.

## Protect / Area 모드
- 사용자 카드의 Protect 버튼은 그 버스의 Prot/Hold 버튼을 누릅니다. 상태는 Prot 램프로 판단합니다: 꺼짐 = 없음, 이 패널이 건 것 = "이 패널", 그 밖 = "다른 패널".
  다른 패널이 건 protect 는 해제 버튼과 Take 를 막습니다. protect/unprotect 도 Take 로그에 같이 기록합니다.
- PMB 는 Src 모드에서 Src 를 다시 누르면 Area 표시 모드(`SrcArea=` → Area 값, 예: `256 SUB`)가 됩니다.
  백엔드는 이 모드로 들어가지 않게 동작하고, 들어가 있으면 Src 를 한 번 눌러 빠져나옵니다. 그동안의 표시는 소스로 반영하지 않습니다.

## Alias (Source / Destination) export / import
관리자 페이지의 Alias 섹션에서 Source 와 Destination 을 골라 편집합니다. 사용자 화면에서는 DST 카드에 DST alias 가 표시됩니다.
- Export CSV: `type,name,alias` 형식이고, type 은 `src` 또는 `dst` 입니다. 두 종류가 모두 들어 있습니다. Excel 에서 열리도록 UTF-8 BOM 을 붙입니다.
- Export JSON: `{"src": {...}, "dst": {...}}` 형식입니다.
- Import 는 위 두 형식과 예전 형식(`source,alias` CSV, `{"SRC-1": "..."}` JSON)을 모두 받습니다. 예전 형식은 이름으로 src/dst 를 구분합니다.
  - 스캔한 목록과 패널에 지정한 DST 에 없는 이름은 건너뜁니다.
  - alias 가 빈 칸이면 그 이름의 alias 를 지웁니다.

## Protect 자동 해제
웹 UI 에서 건 protect 는 `protect_timeout_hours`(기본 12, 0 이면 자동 해제 안 함) 뒤에 자동으로 해제됩니다.
- 해제 예정 시각은 `state.json` 에 저장되므로 서버를 재시작해도 유지됩니다.
- 사용자 카드에 "자동 해제 MM/DD HH:MM" 이 표시됩니다.
- 자동 해제도 take 로그에 `client=timeout ... AUTO-UNPROTECT` 로 기록됩니다.
- 패널이 오프라인이면 다시 접속한 뒤 해제합니다. 그 사이에 이미 해제됐으면 기록만 지웁니다.

## 시뮬레이터로 시험

```bash
python3 tools/encoresim.py 127.0.0.12 600 m &   # 주 (디스플레이 전송)
python3 tools/encoresim.py 127.0.0.13 600 &     # 예비 (poll 만)
# config: encore.primary=127.0.0.12, backup=127.0.0.13, local_ip=127.0.0.1
```
시뮬레이터에서는 SRC-1..288, DST-1..250 을 씁니다. DST-205 는 다른 패널이 Protect 한 상태이고, Src 를 두 번 누르면 Area 모드가 됩니다.

## systemd

`encore-vpanel.service` 를 `/etc/systemd/system/` 에 복사합니다. User 와 경로를 맞춘 다음 다음 명령을 실행합니다:
```bash
sudo systemctl daemon-reload && sudo systemctl enable --now encore-vpanel
```

## 8개를 넘는 Destination (버스 밖 DST)
- 패널당 최대 `max_dsts_per_panel`(기본 32)개. 처음 8개를 시작할 때 버스 0..7에 올림.
- 버스에 없는 DST를 Take/Protect 하면, 지정 DST가 없는 버스 또는 가장 오래 쓰지 않은 버스에 Dest 모드로 올린 뒤 처리 (약 1.2~1.5초 추가).
- 버스 밖 DST 카드는 흐리게, "버스 밖 · 확인 HH:MM:SS"(마지막으로 소스를 읽은 시각) 표시.
- 한가할 때(마지막 조작 후 20초 이상) `offbus_refresh_sec`(기본 300초)보다 오래된 버스 밖 DST를 3초 간격으로 하나씩 버스에 올려 현재 소스를 다시 읽음. 0 이면 끔.
