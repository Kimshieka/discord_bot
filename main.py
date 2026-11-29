import asyncio
import itertools
import os
import random
import re
import tempfile

import discord
import edge_tts
import httpx
from discord.ext import commands
from dotenv import load_dotenv

import ai  # AI(Gemini) 관련 코드는 ai.py 로 분리

load_dotenv()

intents = discord.Intents.default()
intents.message_content = True  # 메시지 내용 읽기

# 음성 인코딩용 opus 로드. 일부 환경에선 자동 로드가 안 돼서 명시적으로 불러옴.
# (로드 안 되면 봇이 음성 채널에서 '말하는 표시'만 뜨고 소리는 안 나감)
if not discord.opus.is_loaded():
    try:
        discord.opus._load_default()
    except Exception as err:
        print(f"[경고] opus 로드 실패: {err} — 음성이 안 들릴 수 있어요")


class MyBot(commands.Bot):
    async def setup_hook(self):
        await self.tree.sync()  # 슬래시 명령어 등록 (시작할 때 한 번만)


bot = MyBot(command_prefix="!", intents=intents)


@bot.event
async def on_ready():
    print(f"{bot.user} 로그인 완료")
    print(f"[진단] opus 로드됨: {discord.opus.is_loaded()}  / FFmpeg: {FFMPEG}")


# !안녕
@bot.command(name="안녕")
async def hello(ctx):
    await ctx.send(f"안녕하세요, {ctx.author.display_name}님!")


# 유저별 '중복' 설정. True=중복 있음(기본), False=중복 없음
dup_mode = {}  # user_id -> bool


def num_to_emoji(n: int) -> str:
    """정수를 디스코드 숫자 이모지로 변환. 예: 12 → 1️⃣2️⃣, -1 → ➖1️⃣"""
    body = "".join(f"{d}️⃣" for d in str(abs(n)))
    return ("➖" + body) if n < 0 else body


# !중복  →  내 주사위의 '중복 있음/없음' 토글
@bot.command(name="중복")
async def toggle_dup(ctx):
    now_on = not dup_mode.get(ctx.author.id, True)  # 현재값을 뒤집음
    dup_mode[ctx.author.id] = now_on
    state = "중복 있음" if now_on else "중복 없음"
    await ctx.send(f"🎲 {ctx.author.display_name}님의 주사위: **{state}**")


# !주사위 D20       →  d20 한 번
# !주사위 3D6       →  d6 세 번 굴려 합산 (각 눈을 이모지로 표시)
# !주사위 10D6 +1   →  각 주사위 눈에 보정값을 더함 (+, - 모두 가능)
@bot.command(name="주사위")
async def dice(ctx, *, text: str = ""):
    match = re.fullmatch(
        r"([0-9]{1,3})?\s*[dD]\s*([0-9]{1,7})\s*([+-]\s*[0-9]{1,7})?",
        text.strip(),
    )
    if not match:
        await ctx.send("이렇게 입력해 주세요: `!주사위 D20`, `!주사위 3D6`, `!주사위 10D6 +1`")
        return

    count = int(match.group(1)) if match.group(1) else 1
    sides = int(match.group(2))
    mod = int(match.group(3).replace(" ", "")) if match.group(3) else 0

    if not 1 <= count <= 100:
        await ctx.send("주사위 개수는 1~100개로 입력해 주세요.")
        return
    if not 1 <= sides <= 1_000_000:
        await ctx.send("주사위 면은 1~1000000 사이로 입력해 주세요.")
        return

    allow_dup = dup_mode.get(ctx.author.id, True)
    if allow_dup:
        rolls = [random.randint(1, sides) for _ in range(count)]
    else:
        if count > sides:
            await ctx.send(
                f"'중복 없음'에서는 개수({count})가 면 수({sides})보다 많을 수 없어요."
            )
            return
        rolls = random.sample(range(1, sides + 1), count)

    # 보정값은 '각 주사위 눈'에 더해짐 (예: 10D6 +1 → 각 눈마다 +1)
    eyes = [r + mod for r in rolls]
    total = sum(eyes)

    # 머리말 예) "10D6 +1 (중복 있음)"
    sign = "+" if mod >= 0 else "-"
    header = f"{count}D{sides}" if count > 1 else f"D{sides}"
    if mod:
        header += f" {sign}{abs(mod)}"
    if count > 1:
        header += " (중복 있음)" if allow_dup else " (중복 없음)"

    # 각 눈을 숫자 이모지로, 주사위끼리는 가운뎃점으로 구분해 가시성 확보
    eyes_str = "  ·  ".join(num_to_emoji(e) for e in eyes)

    embed = discord.Embed(
        title=f"🎲 {header}",
        description=eyes_str,
        color=0x5865F2,
    )
    embed.add_field(name="합계", value=f"**{total}**", inline=False)
    await ctx.send(embed=embed)


# /ping
@bot.tree.command(name="ping", description="응답 속도 확인")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message(f"퐁! {round(bot.latency * 1000)}ms")


# ─────────────────────────────────────────────
#  TTS: 지정한 채팅 채널의 글을 음성 채널에서 읽어줌
# ─────────────────────────────────────────────

tts_text_channel = {}  # guild_id -> 읽어줄 텍스트 채널 id
tts_queue = {}         # guild_id -> 읽을 문장 대기열(Queue)
tts_task = {}          # guild_id -> 재생 루프 task

# FFmpeg 실행 파일. PATH에 없으면 .env에 FFMPEG_PATH=C:\...\ffmpeg.exe 로 지정 가능
FFMPEG = os.getenv("FFMPEG_PATH") or "ffmpeg"

# ── TTS 엔진·목소리 설정 ──
# edge: 무료·온라인 한국어 음성.  fish: fish.audio API(파우스트 등).
DEFAULT_GROUP = "sunhi"
tts_group = {}    # user_id -> VOICE_GROUPS의 key   (사람마다 개별)
tts_speed = {}    # user_id -> "느리게" / "보통" / "빠르게"

# 이 글자 수를 넘는 글은 TTS로 읽지 않고 건너뜀 (너무 긴 글 방지)
TTS_MAX_CHARS = 300

# engine: edge | fish.  fish는 API 키가 있을 때만 선택지에 나타남.
# 아래 '등록 순서'가 !목소리 패널 드롭다운에 보이는 순서입니다.
VOICE_GROUPS = {
    # ── fish.audio (온라인) — .env에 FISH_API_KEY가 있을 때만 선택지에 나타남 ──
    # 지정된 순서: 그레고르→로쟈→싱클레어→이상→이스마엘→히스클리프→돈키호테→홍루→료슈→뫼르소→오티스→파우스트
    "gregor":     {"label": "그레고르",    "engine": "fish", "reference_id": "13d88c8f94c141fe8b675160f4ce4ed9"},
    "rodya":      {"label": "로쟈",        "engine": "fish", "reference_id": "1e8a8c66092141a28019fd14c25146d0"},
    "sinclair":   {"label": "싱클레어",    "engine": "fish", "reference_id": "0aaeda630ce34867ba09062e56685f46"},
    "yisang":     {"label": "이상",        "engine": "fish", "reference_id": "9f4002fb91c1445ab1f693de97959b8b"},
    "ishmael":    {"label": "이스마엘",    "engine": "fish", "reference_id": "3731e589fccf4e1bb8b80b4dc89fe22b"},
    "heathcliff": {"label": "히스클리프",  "engine": "fish", "reference_id": "910a5b9e53ee4f11acfb8d22b8e1785e"},
    "quixote":    {"label": "돈키호테",    "engine": "fish", "reference_id": "77928d4d33d54c5bab0d85c9a1e7dd95"},
    "hongru":     {"label": "홍루",        "engine": "fish", "reference_id": "5fb4da5cc01647b1917748d1ec4babc9"},
    "ryoshu":     {"label": "료1슈",        "engine": "fish", "reference_id": "6aeefd03357447f1b79925efd74e0b3c"},
    "meursault":  {"label": "뫼르소",      "engine": "fish", "reference_id": "76dd7c86a8504ae1823149a19d63e1ba"},
    "otis":       {"label": "오티스",      "engine": "fish", "reference_id": "2db43a73eeed491f9226b3d6aad574e6"},
    "faust_fish": {"label": "파우스트",    "engine": "fish", "reference_id": "5b52ed6f5c824ede943f750f4ffdf256"},
    "vergilius":  {"label": "베르길리우스", "engine": "fish", "reference_id": "779165dadc4d4b9c85d8128ffb28e8a0"},
    # ── 베르길리우스 다음 순서: 리카르도→에이해브→가시춘→뇌횡→발렌치나→뤼엔→소라→칼리스토 ──
    "ricardo":    {"label": "리카르도",    "engine": "fish", "reference_id": "a244c4b223b44015bf042e15eec6cd4e"},
    "ahab":       {"label": "에이해브",    "engine": "fish", "reference_id": "cd8601369c8146e39513d5a3357ca959"},
    "gasichun":   {"label": "가시춘",      "engine": "fish", "reference_id": "21db3916304e49fcb3a68256ddd715f5"},
    "noehoeng":   {"label": "뇌횡",        "engine": "fish", "reference_id": "818a5c76dfe24031ac6ea84d30b7b6bd"},
    "valentina":  {"label": "발렌치나",    "engine": "fish", "reference_id": "18a29dd2db324a279e76285d90408dd9"},
    "lucio" :     {"label": "루치오",      "engine": "fish", "reference_id": "f4bfeb9c809b486e8f3162b26897faee"},
    "ruien":      {"label": "뤼엔",        "engine": "fish", "reference_id": "836154f53e074a55b1bdc0fdab02dd91"},
    "sora":       {"label": "소라",        "engine": "fish", "reference_id": "f35796d8b3f54d09a03be19edb1ed234"},
    "callisto":   {"label": "칼리스토",    "engine": "fish", "reference_id": "08e5faa3e0a64c11a4c59b29c5d576ff"},
    "albina" :     {"label": "알비나",      "engine": "fish", "reference_id": "ad238e9bfda9486ebb459b7dcb8e6377"},
    # ── edge (무료·온라인) 한국어 음성 (순서 무관) ──
    "sunhi":  {"label": "선히 (여성·edge)", "engine": "edge", "voice": "ko-KR-SunHiNeural"},
    "hyunsu": {"label": "현수 (남성·edge)", "engine": "edge", "voice": "ko-KR-HyunsuMultilingualNeural"},
}

# 메시지에 링크(유튜브 등)가 있을 때, 보이스마다 다르게 읽을 멘트.
# 키는 VOICE_GROUPS와 동일. 각 값은 멘트 3개 리스트이며, 그 중 하나를 랜덤으로 읽음.
# 형식:  "key": ["멘트1", "멘트2", "멘트3"],
# 비어 있거나 키가 없는 보이스는 DEFAULT_LINK_LINE을 사용.
DEFAULT_LINK_LINE = "링크를 보냈어요."
LINK_LINES = {
    "gregor":     ["관리자양반. 이거 한번 봐봐.","이거 한번 봐볼래?","흥미로운게 있길래. 가져와봤어"],
    "rodya":      ["단테, 단테, 링크 확인해 봐.","단테, 이거 꽤 흥미로운데?","재미있는걸 가져왔다구~"],
    "sinclair":   ["이, 이거 한 번, 봐주실래요..?","혹시, 이런 거에, 관심.. 있으신가요?","여기... 링크요"],
    "yisang":     ["흥미로운 것을 발견하였네","이것을 보며 어떤 생각이 드는지 퍽 궁금하오","잠시 이것 좀 보지 않겠는가"],
    "ishmael":    ["이거나 한번 보시죠","이번에도 제가 보내드린 자료. 무시하진 않으실 거죠?","참고할 만한 자료에요"],
    "heathcliff": ["야. 이거나 봐라.","흥. 한번 확인해 봐","이봐, 한번 확인해보지?"],
    "quixote":    ["이 얼마나 흥미진진한 발견이란 말인가!!","정의로운 지식의 탐구를 위하여!!","해결사의 영상이라네!!!"],
    "hongru":     ["한번 확인해보지 않으실래요?","꽤 재미있는 자료랍니다","와아~ 재미있는 영상이에요"],
    "ryoshu":     ["링.크","확.인","안 열어보면, 벤다"],
    "meursault":  ["링크를 전송했다","확인할만한 자료다.","열람을 권장한다."],
    "otis":       ["관리자님, 이 자료를 한 번 읽어보시죠.","유용할 가능성이 높은 자료입니다.","열람을 권장드립니다. 관리자님."],
    "faust_fish": ["파우스트는 이 링크를 열람하길 추천합니다.","단테, 한 번 확인해 보시겠습니까.","흥미롭군요. 여러분께도 공유하겠습니다."],
    "vergilius":  ["흥미가 없어도 열람하도록 하십시오.","이 정도는 읽어두는게 좋을겁니다.","읽어보시지요."],
    "ricardo":    ["하! 꽤 괜찮은 자료인데.","링크. 보냈다.","확인 안 하면 장부에 적는다."],
    "ahab":       ["링크를 확인하러 간다!","링크를 보냈다!","모두! 링크를 확인해라!"],
    "gasichun":   ["이거 한번 보던가.","확인 안 해도 난 모른다?","궁금하면, 열어 봐."],
    "noehoeng":   ["아따... 야무진 걸로 가져왔시야..","재미진 거 가져왔는디.. 함 볼텨?","시방, 안 보면은 쪼까 섭섭할 것인디..."],
    "valentina":  ["링크나 보던가.","야. 한번 볼래?","하... 씨발, 좀 봐보라고."],
    "lucio":      ["팔레르모를 익힌 제 링크가 유리합니다.","링크를 확인해 보시죠","닭갈비 레시피는 아닙니다."],
    "ruien":      ["딸. 이거 한 번 봐봐.","지령이 보라고 하는 링크란다.","한번 확인해 보지 않겠니."],
    "sora":       ["지, 지령이 확인해 보라고 해요..","리, 링크를 보내도 될까요?","이, 이걸 보내면, 친해질 수 있을까요?"],
    "callisto":   ["아아... 정말, 예술적인 자료에요","흥미로운 작품이에요.","편도체가, 울릴 자료랍니다."],
    "albina":     ["파시아도 재밌다고 한 링크야.","내가 보낸 링크를 봐주지 않을래?"],
    "sunhi":      ["링크를 보냈어요"],
    "hyunsu":     ["링크를 보냈어요"],
}

EDGE_RATE = {"느리게": "-25%", "보통": "+0%", "빠르게": "+25%"}
FISH_SPEED = {"느리게": 0.8, "보통": 1.0, "빠르게": 1.2}     # 값이 클수록 빠름 (fish)

FISH_API_KEY = os.getenv("FISH_API_KEY")  # fish.audio/app/api-keys 에서 발급


def available_groups():
    """선택 가능한 (key, label). fish는 API 키가 있을 때만 포함."""
    out = []
    for key, spec in VOICE_GROUPS.items():
        if spec["engine"] == "fish" and not FISH_API_KEY:
            continue
        out.append((key, spec["label"]))
    return out


def panel_embed(user_id: int) -> discord.Embed:
    """특정 사용자의 현재 목소리/화자/속도를 보여주는 설정 패널 임베드."""
    g = tts_group.get(user_id, DEFAULT_GROUP)
    spec = VOICE_GROUPS.get(g, VOICE_GROUPS[DEFAULT_GROUP])
    speed = tts_speed.get(user_id, "보통")
    label = spec["label"]
    embed = discord.Embed(title="🔊 내 TTS 음성 설정", color=0x5865F2)
    embed.add_field(name="목소리", value=label, inline=True)
    embed.add_field(name="속도", value=speed, inline=True)
    embed.set_footer(text="내 메시지를 읽어줄 목소리예요 · 메뉴/버튼으로 변경")
    return embed


async def synth_fish(text: str, path: str, reference_id: str, speed: str):
    """fish.audio TTS API로 음성을 받아 mp3로 저장. 무료 모델(s2.1-pro-free) 사용."""
    if not FISH_API_KEY:
        raise RuntimeError("fish.audio: .env에 FISH_API_KEY가 없어요")

    headers = {
        "Authorization": f"Bearer {FISH_API_KEY}",
        "model": "s2.1-pro-free",          # 무료 모델 (모델은 헤더로 지정)
        "Content-Type": "application/json",
    }
    body = {
        "text": text,
        "reference_id": reference_id,
        "format": "mp3",
        "prosody": {"speed": FISH_SPEED[speed]},
    }
    async with httpx.AsyncClient(timeout=60) as http:
        resp = await http.post("https://api.fish.audio/v1/tts", headers=headers, json=body)
    if resp.status_code != 200:
        raise RuntimeError(f"fish.audio 오류 {resp.status_code}: {resp.text[:200]}")
    with open(path, "wb") as f:
        f.write(resp.content)


_URL_RE = re.compile(r"https?://\S+")
_EMOJI_RE = re.compile(r"<a?:\w+:\d+>")

# 한글 자모(ㄱ~ㅣ)로만 이뤄진 초성 슬랭을 뜻에 맞는 단어로 바꿔 읽음.
# 여기 없는 초성은 그대로 두며(읽히지 않을 수 있음), 자유롭게 추가하면 됩니다.
CHOSEONG_WORDS = {
    "ㅇㅇ": "이응이응",      "ㄴㄴ": "아니",    "ㄱㄱ": "고고",    "ㅇㅋ": "오케이",
    "ㅇㅈ": "인정",    "ㄹㅇ": "레알",    "ㅅㄱ": "수고",    "ㄱㅅ": "감사",
    "ㅈㅅ": "죄송",    "ㅊㅋ": "축하",    "ㅎㅇ": "하이",    "ㅂㅂ": "바바",
    "ㅇㄷ": "어디",    "ㅁㄹ": "몰루",    "ㄱㄷ": "기다려",  "ㅅㅂ": "시발",
    "ㅁㅊ": "미친",    "ㅇㅎ": "아하",    "ㄱㅊ": "괜찮",  "ㅈㄴ": "진짜",
    "ㅃㄹ": "빨리",    "ㅇㄴ": "어no",    "ㅆㅂ": "씨발",  "ㄱㄴ": "가능", "ㄲㄲ": "낄낄",
    "ㄲㅈ": "꺼져",    "ㄱㅇㄷ":"개이득", "ㄴㅈ": "노잼", "ㄷㄷ": "덜덜",
    "ㄷㅊ": "닥쳐",    "ㄹㄷ":"레디", "ㄹㅈㄷ":"레전드", "ㄹㅇㅍㅌ":"리얼팩트", "ㅍㅌ":"팩트",
    "ㅂㄷㅂㄷ":"부들부들", "ㅇㄱㄹㅇㅂㅂㅂㄱ":"이거레알반박불가",
    "ㅅㄲ":"새끼", "ㅂㅅ":"병신", "ㅅㅅ":"섹스","ㅇㄷ":"와드","ㅇㅉ":"어쩔",
    "ㅇㄱㅇ":"어게이", "ㄱㅇㅇ":"게이야", "ㄱㅇㄱㅇㅇ":"게이게이야", "ㅇㄱㅁㅉ":"앙 기모찌",
    "ㅈㄲ":"좃까", "ㅈㅈ":"쥐쥐", "ㅈㄲㅅ":"조까쇼", "ㅈㅂ":"제발", "ㅈㄹ":"지랄",
    "ㅂㅇ":"바이"
}

_JAMO_RE = re.compile(r"[ㄱ-ㅣ]+")   # 완성형(가~힣) 제외, 자모 덩어리만


def _expand_jamo(match: "re.Match") -> str:
    """자모 덩어리를 사전에 있으면 뜻 단어로, 없으면 그대로 둔다.
    (ㅋㅋ·ㅠㅠ 등은 TTS 엔진이 알아서 읽으므로 변환하지 않음)"""
    tok = match.group(0)
    return CHOSEONG_WORDS.get(tok, tok)


def expand_choseong(text: str) -> str:
    return _JAMO_RE.sub(_expand_jamo, text)


def clean_text(message: discord.Message) -> str:
    """멘션은 이름으로, 초성 슬랭은 뜻 단어로 바꾸고, 링크·커스텀 이모지는 제거.
    (링크가 있었는지는 read_aloud에서 따로 보고 보이스별 멘트를 붙임)"""
    text = message.content
    for user in message.mentions:
        text = text.replace(f"<@{user.id}>", user.display_name)
        text = text.replace(f"<@!{user.id}>", user.display_name)
    text = _EMOJI_RE.sub("", text)
    text = _URL_RE.sub("", text)
    text = expand_choseong(text)
    return text.strip()


async def synthesize(text: str, path: str, user_id: int):
    """그 사용자가 고른 엔진·목소리·화자·속도로 음성 파일을 만든다."""
    g = tts_group.get(user_id, DEFAULT_GROUP)
    spec = VOICE_GROUPS.get(g, VOICE_GROUPS[DEFAULT_GROUP])
    speed = tts_speed.get(user_id, "보통")
    engine = spec["engine"]

    if engine == "edge":
        communicate = edge_tts.Communicate(text, spec["voice"], rate=EDGE_RATE[speed])
        await communicate.save(path)
    elif engine == "fish":
        await synth_fish(text, path, spec["reference_id"], speed)


async def tts_player(guild: discord.Guild):
    """대기열에서 문장을 하나씩 꺼내 순서대로 음성으로 재생."""
    queue = tts_queue[guild.id]
    while True:
        user_id, text = await queue.get()  # 글쓴이별 목소리를 쓰려고 id도 함께 받음
        try:
            vc = guild.voice_client
            if vc is None or not vc.is_connected():
                print("[TTS] 음성 연결이 없어 건너뜀")
                continue

            path = os.path.join(
                tempfile.gettempdir(),
                f"tts_{guild.id}_{random.randint(0, 1_000_000)}.mp3",
            )
            await synthesize(text, path, user_id)

            done = asyncio.Event()

            def _after(err):
                if err:
                    print(f"[TTS] 재생 중 오류: {err!r}")
                bot.loop.call_soon_threadsafe(done.set)

            vc.play(
                discord.FFmpegPCMAudio(path, executable=FFMPEG),
                after=_after,
            )
            await done.wait()

            try:
                os.remove(path)
            except OSError:
                pass
        except Exception as err:
            print(f"[TTS] 재생 오류: {err}")
        finally:
            queue.task_done()


tts_lock = {}  # guild_id -> asyncio.Lock (여러 글이 동시에 와도 '입장'이 한 번만 되게)


def _guild_lock(guild_id: int) -> asyncio.Lock:
    if guild_id not in tts_lock:
        tts_lock[guild_id] = asyncio.Lock()
    return tts_lock[guild_id]


def _humans(channel: discord.VoiceChannel) -> int:
    """음성 채널에 있는 사람(봇 제외) 수."""
    return sum(1 for m in channel.members if not m.bot)


def pick_voice_channel(guild: discord.Guild, author: discord.Member):
    """읽어줄 음성 채널을 고른다.
    ① 글쓴이가 음성 채널에 있으면 그 채널,
    ② 아니면 사람이 가장 많은 음성 채널. 사람 있는 곳이 없으면 None."""
    if author.voice and author.voice.channel and _humans(author.voice.channel) > 0:
        return author.voice.channel
    best, best_count = None, 0
    for ch in guild.voice_channels:
        count = _humans(ch)
        if count > best_count:
            best, best_count = ch, count
    return best


def ensure_queue(guild: discord.Guild) -> asyncio.Queue:
    """이 서버의 재생 대기열과 재생 루프 task가 살아 있도록 보장한다."""
    if guild.id not in tts_queue:
        tts_queue[guild.id] = asyncio.Queue()
    task = tts_task.get(guild.id)
    if task is None or task.done():
        tts_task[guild.id] = bot.loop.create_task(tts_player(guild))
    return tts_queue[guild.id]


async def ensure_voice(guild: discord.Guild, author: discord.Member):
    """지정 채널에 글이 올라왔을 때 봇을 적절한 음성 채널에 넣어두고 음성 연결을 돌려준다.
    들어갈 만한(사람이 있는) 음성 채널이 없으면 None."""
    async with _guild_lock(guild.id):
        vc = guild.voice_client
        if vc and vc.is_connected():
            ensure_queue(guild)
            return vc  # 이미 들어가 있으면 그대로 사용

        target = pick_voice_channel(guild, author)
        if target is None:
            return None  # 사람이 있는 음성 채널이 없음 → 읽지 않음

        vc = await target.connect()
        ensure_queue(guild)
        return vc


async def tts_cleanup(guild: discord.Guild):
    """재생 루프를 멈추고 음성 채널에서 나간다. (지정 채널 설정은 유지)"""
    task = tts_task.pop(guild.id, None)
    if task:
        task.cancel()
    tts_queue.pop(guild.id, None)
    vc = guild.voice_client
    if vc:
        try:
            await vc.disconnect()
        except discord.HTTPException:
            pass


# !자동읽기  →  이 채널을 '자동으로 읽어줄 채널'로 지정 (다시 치면 해제)
@bot.command(name="자동읽기")
async def auto_read(ctx):
    if tts_text_channel.get(ctx.guild.id) == ctx.channel.id:
        # 이미 지정된 채널에서 다시 치면 → 해제하고 음성에서도 나감
        tts_text_channel.pop(ctx.guild.id, None)
        await tts_cleanup(ctx.guild)
        await ctx.send("🔇 이 채널 **자동 읽기를 껐어요.**")
        return

    tts_text_channel[ctx.guild.id] = ctx.channel.id
    await ctx.send(
        "🔊 이제 **이 채널**의 글을 자동으로 읽어드려요.\n"
        "· 음성 채널에 사람이 있으면 봇이 **자동으로 들어가** 읽고,\n"
        "· 음성 채널이 **비면 자동으로 나갑니다.**\n"
        "(끄려면 이 채널에서 `!자동읽기`를 다시 입력)"
    )


# 음성 채널에 사람이 아무도 없게 되면 봇이 자동으로 나간다
@bot.event
async def on_voice_state_update(member, before, after):
    guild = member.guild
    vc = guild.voice_client
    if vc is None or not vc.is_connected() or vc.channel is None:
        return
    # 봇이 있는 음성 채널에 사람(봇 제외)이 하나도 없으면 퇴장
    if _humans(vc.channel) == 0:
        await tts_cleanup(guild)


# 드롭다운(목소리·화자) + 버튼(속도)으로 설정하는 패널 (사람마다 자기 것만)
class VoicePanel(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=300)  # 5분 뒤 비활성
        self.user_id = user_id
        self._build()

    def _build(self):
        """현재 설정에 맞춰 구성요소를 다시 그린다 (목소리 바뀌면 화자 메뉴도 갱신)."""
        self.clear_items()
        g = tts_group.get(self.user_id, DEFAULT_GROUP)

        # ① 목소리(그룹) 선택
        self.group_select = discord.ui.Select(
            placeholder="🎙️ 목소리 선택", row=0,
            options=[discord.SelectOption(label=label, value=key, default=(key == g))
                     for key, label in available_groups()],
        )
        self.group_select.callback = self.on_group
        self.add_item(self.group_select)

        # ② 속도 버튼
        speed = tts_speed.get(self.user_id, "보통")
        for lab in ("느리게", "보통", "빠르게"):
            style = discord.ButtonStyle.primary if lab == speed else discord.ButtonStyle.secondary
            btn = discord.ui.Button(label=lab, style=style, row=2)
            btn.callback = self._mk_speed(lab)
            self.add_item(btn)

    def _mk_speed(self, label: str):
        async def cb(interaction: discord.Interaction):
            tts_speed[self.user_id] = label
            self._build()
            await interaction.response.edit_message(embed=panel_embed(self.user_id), view=self)
        return cb

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # 패널을 띄운 본인만 조작 가능
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "본인의 `!목소리` 패널에서 바꿔 주세요.", ephemeral=True
            )
            return False
        return True

    async def on_group(self, interaction: discord.Interaction):
        tts_group[self.user_id] = self.group_select.values[0]
        self._build()
        await interaction.response.edit_message(embed=panel_embed(self.user_id), view=self)

# !목소리  →  내 목소리·속도 설정 패널 띄우기 (사람마다 개별)
@bot.command(name="목소리")
async def voice_settings(ctx):
    await ctx.send(embed=panel_embed(ctx.author.id), view=VoicePanel(ctx.author.id))


# 지정된 채널에 올라온 글을 읽음 (필요하면 음성 채널에 자동 입장, '!' 명령어는 제외)
@bot.listen("on_message")
async def read_aloud(message: discord.Message):
    if message.author.bot or message.guild is None:
        return
    if tts_text_channel.get(message.guild.id) != message.channel.id:
        return
    if message.content.startswith("!"):
        return

    text = clean_text(message)

    # 링크(유튜브 등)가 있으면 글쓴이가 고른 보이스별 멘트를 랜덤으로 붙임
    if _URL_RE.search(message.content):
        g = tts_group.get(message.author.id, DEFAULT_GROUP)
        lines = LINK_LINES.get(g) or []
        line = random.choice(lines) if lines else DEFAULT_LINK_LINE
        text = f"{text} {line}".strip() if text else line

    if not text:
        return

    # 너무 긴 글은 읽지 않고 건너뜀
    if len(text) > TTS_MAX_CHARS:
        return

    # 사람이 있는 음성 채널이 있으면 자동 입장 (없으면 읽지 않음)
    vc = await ensure_voice(message.guild, message.author)
    if vc is None:
        return

    queue = tts_queue.get(message.guild.id)
    if queue is not None:
        # 글쓴이 id를 함께 넣어, 그 사람이 고른 목소리로 읽게 함
        await queue.put((message.author.id, text))


async def recent_context(channel, exclude_id: int, limit: int = 15) -> str:
    """채널의 최근 메시지를 '이름: 내용' 형태로 (오래된 것부터) 모은다."""
    lines = []
    async for msg in channel.history(limit=limit + 1):
        if msg.id == exclude_id:   # 방금 친 !질문 메시지는 제외
            continue
        content = msg.clean_content.strip()
        if not content:
            continue
        lines.append(f"{msg.author.display_name}: {content[:300]}")
        if len(lines) >= limit:
            break
    lines.reverse()
    return "\n".join(lines)


async def _loading_dots(message: discord.Message, base: str):
    """'검색 중' 메시지의 점(.) 개수를 . → .. → ... → .... 로 계속 순환시킨다.
    취소(CancelledError)될 때까지 같은 메시지를 편집한다."""
    for dots in itertools.cycle((".", "..", "...", "....")):
        await asyncio.sleep(0.8)  # 너무 빠르면 디스코드 편집 제한에 걸림
        try:
            await message.edit(content=f"{base}{dots}")
        except discord.HTTPException:
            pass  # 일시적 오류는 넘기고 다음 순환 계속


async def _stop_loading(task: asyncio.Task, message: discord.Message):
    """순환 애니메이션 task를 멈추고(완전히 끝날 때까지 기다림) 그 메시지를 지운다."""
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    try:
        await message.delete()
    except discord.HTTPException:
        pass


# !바보 <내용>  →  최근 대화를 참고해 AI가 대답 (AI 로직은 ai.py)
@bot.command(name="바보")
async def ask(ctx, *, question: str = ""):
    if not ai.is_ready():
        await ctx.send("`.env`에 `GEMINI_API_KEY`를 넣어 주세요. (aistudio.google.com에서 무료 발급)")
        return

    question = question.strip()
    if not question:
        await ctx.send("이렇게 써주세요: `!바보 내일 서울 날씨 알려줘`")
        return

    # '검색 중...' 메시지를 먼저 띄우고, 점 개수를 순환시키는 애니메이션을 돌린다.
    base = "🔎 게젤샤프트에서 검색 중"
    loading = await ctx.send(f"{base}.")
    anim = bot.loop.create_task(_loading_dots(loading, base))

    try:
        history = await recent_context(ctx.channel, ctx.message.id)
        answer = await ai.generate(bot.loop, question, history)
    except RuntimeError as err:          # ai.generate 가 만든 사용자용 메시지
        await _stop_loading(anim, loading)  # 순환 메시지 제거
        await ctx.send(str(err))
        return
    except Exception as err:             # 그 외(권한·히스토리 등) 어떤 오류든 채팅에 표시
        await _stop_loading(anim, loading)
        await ctx.send(f"⚠️ 처리 중 오류: {type(err).__name__}: {str(err)[:400]}")
        return

    # 답변이 완성됐으니 순환하던 '검색 중' 메시지를 지우고 진짜 답변을 올린다.
    await _stop_loading(anim, loading)

    answer = (answer or "").strip() or "(빈 응답 — 안전 필터에 걸렸거나 응답이 비어 있어요)"
    # 디스코드 메시지 2000자 제한 → 나눠서 전송
    for i in range(0, len(answer), 1900):
        await ctx.send(answer[i:i + 1900])


# !모델목록  →  내 키로 쓸 수 있는 Gemini 모델 이름 확인 (모델명 바뀔 때 유용)
@bot.command(name="모델목록")
async def model_list(ctx):
    if not ai.is_ready():
        await ctx.send("`.env`에 `GEMINI_API_KEY`를 먼저 넣어 주세요.")
        return
    try:
        names = await ai.list_models(bot.loop)
    except Exception as err:
        await ctx.send(f"목록 조회 오류: {type(err).__name__}: {str(err)[:300]}")
        return

    flash = [n for n in names if "flash" in n.lower()][:20]
    shown = flash or names[:20]
    await ctx.send("사용 가능한 모델(일부):\n```\n" + "\n".join(shown) + "\n```")


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise RuntimeError(".env에 DISCORD_TOKEN이 없어요")

bot.run(token)