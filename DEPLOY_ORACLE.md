# Oracle Cloud 무료 VM에 디스코드 봇 올리기

평생 무료(Always Free) ARM VM에 이 봇을 올려 24시간 돌리는 가이드입니다.
음성(TTS)을 쓰기 때문에 `ffmpeg` + `libopus` 설치가 핵심입니다.

---

## 1. Oracle Cloud VM 만들기

1. https://www.oracle.com/kr/cloud/free/ 에서 계정 생성 (가입 시 카드 인증이 필요하지만, Always Free 자원은 과금되지 않음).
2. 콘솔 → **Compute → Instances → Create Instance**
   - **Image**: Canonical **Ubuntu 22.04** (또는 24.04)
   - **Shape**: **Ampere (ARM)** → `VM.Standard.A1.Flex` (무료 한도: OCPU 4개 / 24GB 중 일부). 봇엔 **1 OCPU / 6GB면 충분**.
   - **SSH 키**: "Generate a key pair for me"로 개인키(.key)를 **반드시 다운로드**해 두세요.
3. 생성 후 인스턴스의 **Public IP**를 적어둡니다.

> 포트 개방은 필요 없습니다. 디스코드 봇은 바깥에서 들어오는 연결(인바운드)이 없고, 봇이 디스코드로 **나가는(아웃바운드)** 연결만 쓰기 때문에 기본 설정으로 동작합니다.

---

## 2. SSH 접속

다운로드한 키로 접속합니다. (Windows PowerShell 기준)

```powershell
# 키 파일 권한 정리(최초 1회) — 너무 열려 있으면 접속 거부됨
icacls "C:\경로\ssh-key.key" /inheritance:r /grant:r "$($env:USERNAME):(R)"

ssh -i "C:\경로\ssh-key.key" ubuntu@<공인IP>
```

---

## 3. 시스템 패키지 설치 (서버에서)

```bash
sudo apt update && sudo apt upgrade -y
# 음성에 필요한 ffmpeg, opus + 파이썬 도구 + git
sudo apt install -y ffmpeg libopus0 python3 python3-venv python3-pip git
```

- `ffmpeg`: 음성 재생 인코딩 (코드의 `FFmpegPCMAudio`)
- `libopus0`: 디스코드 음성 송출 코덱 (코드의 `discord.opus` 로드)

설치 확인:
```bash
ffmpeg -version      # 버전이 뜨면 OK
python3 --version    # 3.10 이상이면 OK
```

---

## 4. 코드 올리기

### 방법 A) GitHub를 쓴다면 (권장)
> `.gitignore`에 `.env`가 있으므로 토큰은 깃에 올라가지 않습니다. 서버에서 .env는 따로 만듭니다(5단계).

```bash
cd ~
git clone https://github.com/<본인계정>/<레포>.git discord_bot
cd discord_bot
```

### 방법 B) 내 PC에서 직접 전송 (깃 없이)
내 PC(PowerShell)에서:
```powershell
# .env, __pycache__, .venv 는 빼고 올리는 걸 권장하지만, 간단히 통째로 보내려면:
scp -i "C:\경로\ssh-key.key" -r "C:\Users\shieka\Desktop\vscode 파이썬개발\discord_bot" ubuntu@<공인IP>:/home/ubuntu/discord_bot
```
(단, 윈도우의 `.venv`는 서버에서 못 쓰므로 서버에서 새로 만듭니다. 올렸다면 `rm -rf ~/discord_bot/.venv` 후 6단계 진행.)

---

## 5. .env 만들기 (서버에서 직접)

토큰은 서버에 직접 입력합니다. (깃/스크린샷으로 노출되지 않게 주의)

```bash
cd ~/discord_bot
nano .env
```

아래 내용을 붙여넣고 값 채우기:
```
DISCORD_TOKEN=여기에_디스코드_봇_토큰
GEMINI_API_KEY=여기에_제미나이_키
FISH_API_KEY=여기에_fish_audio_키
```
저장: `Ctrl+O` → `Enter` → `Ctrl+X`

---

## 6. 가상환경 만들고 의존성 설치

```bash
cd ~/discord_bot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## 7. 손으로 한번 실행해 보기 (테스트)

```bash
# (.venv 활성화된 상태에서)
python main.py
```
`... 로그인 완료` 와 `[진단] opus 로드됨: True / FFmpeg: ffmpeg` 가 보이면 성공입니다.
디스코드에서 `!자동읽기`, `!목소리`, `!바보` 를 테스트해 보세요.
확인 후 `Ctrl+C` 로 종료합니다.

> `opus 로드됨: False`가 뜨면 `libopus0`가 안 깔린 것 → `sudo apt install -y libopus0`

---

## 8. systemd로 24시간 자동 실행

재부팅/크래시에도 자동으로 다시 뜨게 등록합니다.

```bash
# 레포에 포함된 서비스 파일을 시스템에 복사
sudo cp ~/discord_bot/discord-bot.service /etc/systemd/system/discord-bot.service

# (User/경로가 ubuntu가 아니면 먼저 편집: sudo nano /etc/systemd/system/discord-bot.service)

sudo systemctl daemon-reload
sudo systemctl enable discord-bot     # 부팅 시 자동 시작
sudo systemctl start discord-bot      # 지금 시작
sudo systemctl status discord-bot     # 상태 확인 (q로 빠져나옴)
```

---

## 9. 로그 보기 / 관리

```bash
journalctl -u discord-bot -f          # 실시간 로그 (Ctrl+C로 종료)
sudo systemctl restart discord-bot    # 재시작
sudo systemctl stop discord-bot       # 정지
```

---

## 10. 코드 업데이트할 때

```bash
cd ~/discord_bot
git pull                              # (방법 A였다면)
source .venv/bin/activate
pip install -r requirements.txt       # 의존성 바뀌었을 때만
sudo systemctl restart discord-bot
```

---

### 참고
- 메모리 상태(지정 채널, 사용자별 목소리 설정)는 **코드에 변수로만** 저장돼 봇을 재시작하면 초기화됩니다. 재시작 뒤엔 `!자동읽기`를 다시 쳐야 해요. (영구 저장이 필요하면 따로 요청하세요.)
- ARM(aarch64)에서도 위 패키지들은 모두 정상 설치됩니다.
