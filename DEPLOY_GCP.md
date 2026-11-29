# Google Cloud(GCP) 무료 VM에 디스코드 봇 올리기

GCP의 **평생 무료(Always Free) e2-micro VM**에 이 봇을 올려 24시간 돌리는 가이드입니다.
블로그(minimin2.tistory.com/171)는 VM 만드는 것까지만 다루므로, 그 다음(봇 설치·ffmpeg·24시간 실행)을 여기서 이어서 합니다.

> ⚠️ **무료 조건 2가지 (꼭 지키기)**
> 1. **리전**: `us-west1`(오리건) / `us-central1`(아이오와) / `us-east1`(사우스캐롤라이나) **중 하나**
> 2. **머신 유형**: **`e2-micro`** (그 위 등급은 과금됨)
> 이 둘을 안 맞추면 무료가 아닙니다.

---

## 1. VM 인스턴스 만들기 (GCP 콘솔)

1. 콘솔에서 **Compute Engine** 검색 → 처음이면 **"Compute Engine API 사용 설정"** 클릭.
2. **인스턴스 만들기(Create Instance)**
   - **이름**: 아무거나 (예: `discord-bot`)
   - **리전(Region)**: 위 셋 중 하나 (예: `us-west1`). 영역(zone)은 아무거나.
   - **머신 구성**: 시리즈 `E2` → 머신 유형 **`e2-micro`**
   - **부팅 디스크**: **변경** 클릭 → 운영체제 **Ubuntu**, 버전 **Ubuntu 22.04 LTS**, 디스크 **표준(Standard) 30GB 이하**
   - **방화벽**: 봇은 바깥에서 들어오는 연결이 없으므로 **HTTP/HTTPS 체크 안 해도 됨**.
3. **만들기** 클릭.

---

## 2. 브라우저 SSH로 접속

인스턴스 목록에서 만든 VM 오른쪽의 **SSH** 버튼 클릭 → 브라우저 터미널이 열립니다.
(키 파일 설정이 필요 없어서 가장 편해요.)

> 아래 명령은 모두 이 브라우저 SSH 창에서 실행합니다.

---

## 3. 스왑 추가 (1GB 램 보완, 최초 1회)

e2-micro는 램이 1GB라, 설치 중 메모리 부족으로 멈추지 않게 스왑을 만들어 둡니다.

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
# 재부팅 후에도 유지되게 등록
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h   # Swap 2.0Gi 로 보이면 OK
```

---

## 4. 시스템 패키지 설치

```bash
sudo apt update && sudo apt upgrade -y
# 음성용 ffmpeg, opus + 파이썬 도구 + git
sudo apt install -y ffmpeg libopus0 python3 python3-venv python3-pip git
ffmpeg -version      # 버전 뜨면 OK
```

- `ffmpeg`: 음성 재생 인코딩 (`FFmpegPCMAudio`)
- `libopus0`: 디스코드 음성 송출 코덱 (`discord.opus` 로드)

---

## 5. 코드 올리기 (비공개 레포: https://github.com/Kimshieka/discord_bot)

레포가 **비공개**라 인증이 필요합니다. 서버에 `gh`(GitHub CLI)를 깔고 로그인한 뒤 받는 게 제일 쉬워요.
> `.gitignore`에 `.env`가 있어 토큰은 깃에 안 올라갑니다. .env는 서버에서 따로 만듭니다(6단계).

```bash
# ① 서버에 gh 설치
sudo apt install -y gh

# ② 로그인 (브라우저 인증) — 내 PC에서 했던 것과 같은 방식
gh auth login --git-protocol https --web
#   → 터미널에 뜨는 8자리 코드 복사 → 내 노트북 브라우저에서 github.com/login/device 에 붙여넣고 승인

# ③ 코드 받기
cd ~
gh repo clone Kimshieka/discord_bot discord_bot
cd discord_bot
```

> `sudo apt install gh` 가 "패키지를 찾을 수 없음"이면, GitHub 공식 저장소 추가가 필요합니다:
> https://github.com/cli/cli/blob/trunk/docs/install_linux.md 의 "Debian, Ubuntu Linux" 명령을 먼저 실행하세요.

### (대안) 깃 없이 파일 업로드
브라우저 SSH 창 우측 상단의 **⚙️(톱니) → 파일 업로드**로 프로젝트 파일들을 올린 뒤 `~/discord_bot`에 모아두세요. (윈도우에서 만든 `.venv`는 올리지 말 것 — 서버에서 새로 만듭니다.) 단, 이 방법은 나중에 업데이트할 때마다 다시 올려야 해서 번거롭습니다.

---

## 6. .env 만들기 (서버에서 직접)

```bash
cd ~/discord_bot
nano .env
```
아래를 붙여넣고 값 채우기:
```
DISCORD_TOKEN=디스코드_봇_토큰
GEMINI_API_KEY=제미나이_키
FISH_API_KEY=fish_audio_키
```
저장: `Ctrl+O` → `Enter` → `Ctrl+X`

---

## 7. 가상환경 + 의존성 설치

```bash
cd ~/discord_bot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## 8. 손으로 한번 실행 (테스트)

```bash
python main.py
```
`... 로그인 완료` 와 `[진단] opus 로드됨: True / FFmpeg: ffmpeg` 가 보이면 성공.
디스코드에서 `!자동읽기`, `!목소리`, `!바보` 테스트 후 `Ctrl+C`로 종료.

> `opus 로드됨: False` → `sudo apt install -y libopus0`

---

## 9. systemd로 24시간 자동 실행

GCP는 로그인 사용자 이름이 `ubuntu`가 아니라 **내 구글 계정 기반 이름**이에요.
그래서 아래처럼 **현재 사용자/경로를 자동으로 넣어** 서비스 파일을 만듭니다. (그대로 복붙)

```bash
APP_DIR=$HOME/discord_bot
sudo tee /etc/systemd/system/discord-bot.service > /dev/null <<EOF
[Unit]
Description=Discord TTS Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable discord-bot    # 부팅 시 자동 시작
sudo systemctl start discord-bot     # 지금 시작
sudo systemctl status discord-bot    # 상태 확인 (q로 나옴)
```

> 레포에 들어있는 `discord-bot.service` 파일은 Oracle용(User=ubuntu)이라 GCP에선 **위 명령으로 새로 만드는 쪽**을 쓰세요.

---

## 10. 로그 / 관리

```bash
journalctl -u discord-bot -f         # 실시간 로그 (Ctrl+C로 종료)
sudo systemctl restart discord-bot   # 재시작
sudo systemctl stop discord-bot      # 정지
```

---

## 11. 코드 업데이트할 때

```bash
cd ~/discord_bot
git pull                             # (방법 A였다면)
source .venv/bin/activate
pip install -r requirements.txt      # 의존성 바뀌었을 때만
sudo systemctl restart discord-bot
```

---

### 참고
- **리전이 미국**이라 한국에서 봇 반응이 아주 약간 느릴 수 있지만, 디스코드 음성은 자체 서버로 라우팅돼서 **음성 품질에는 거의 영향 없습니다.**
- 지정 채널·사용자별 목소리 설정은 메모리에만 있어 **봇 재시작 시 초기화**됩니다. (영구 저장 원하면 따로 요청)
- VM을 **끄지 말고 계속 실행** 상태로 두세요. (끄면 봇도 꺼짐. 켜두는 건 무료)
