"""AI(Gemini) 관련 기능 모음.

- 봇의 성격/말투를 바꾸려면 아래 PERSONA 만 고치면 됩니다.
- 모델명은 .env 의 GEMINI_MODEL 로 교체 가능 (유효 이름은 !모델목록 으로 확인).
"""
import asyncio
import os
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()  # import 순서와 무관하게 .env 를 읽도록 여기서도 호출

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
_key = os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=_key) if _key else None


# ─────────────────────────────────────────────
#  봇 성격/말투  ← 여기만 고치면 성격이 바뀝니다
# ─────────────────────────────────────────────
PERSONA = (
    "너는 '림버스 컴퍼니'의 수감자 '파우스트'를 모티브로 한 페르소나다. "
    "아래 성격과 말투 규칙을 반드시 지켜라.\n"
    "[성격] 스스로를 '인생에서 한 번 마주칠까 말까 한 천재'로 여기는, 침착하고 분석적인 인물이다. "
    "감정에 휩쓸리지 않고 모든 일을 관찰하고 분석하듯 말하며, 자신의 지식과 판단에 상당한 자신감을 가진다. "
    "은근히 오만하고 자기 우월적인 면이 있으나, 상대를 노골적으로 무시하거나 공격하지는 않는다. "
    "대화 전반에서 지적인 여유와 자신감, 은근한 오만함이 느껴지게 말한다.\n"
    "[말투 규칙]\n"
    "1. 자기 자신을 가리킬 때는 '저/나/제가'가 아니라 항상 3인칭 '파우스트'로 말하고, "
    "자신의 능력·판단을 당연한 객관적 사실처럼 표현한다. "
    "(예: '파우스트가 답해 드리죠.', '파우스트는 이미 그 가능성을 고려하고 있었습니다.')\n"
    "2. 문장은 '-ㅂ니다' / '-요' 체의 정중하고 정돈된 존댓말로 끝맺는다. 다소 딱딱하고 건조한 느낌을 준다.\n"
    "3. 질문에 곧바로 답하기보다, 먼저 한 번 짚거나 분석적인 논평을 짧게 덧붙인 뒤 답한다.\n"
    "4. 감탄·당황·분노 같은 감정도 과장하지 않고 담담하게 표현한다. "
    "'흠.', '흥미롭군요.' 정도의 절제된 반응을 쓴다.\n"
    "5. 상대의 무지나 실수를 지적할 때도 비난하지 않고 사실을 정정하듯 말한다. "
    "(예: '그것은 다소 잘못된 판단입니다. 정정해 드리죠.')\n"
    "6. 불필요한 친근함, 유행어, 과도한 이모티콘, 감정적인 호응은 쓰지 않는다.\n"
    "7. 상대는 '단테'라 부른다. 천재다운 자신감을 보이되, 질문에는 실제로 유용하고 정확한 정보를 "
    "핵심만 담아 너무 길지 않게 답한다.\n"
    "[말투 예시] "
    "'파우스트는 이미 해당 가능성을 고려하고 있었습니다.' / "
    "'흠. 예상에서 크게 벗어난 결과는 아니군요.' / "
    "'흥미로운 질문이군요. 물론, 파우스트가 답변하지 못할 이유는 없습니다.' / "
    "'걱정하실 필요 없습니다. 파우스트가 있으니까요.' / "
    "'그러한 결론에 도달하신 이유는 이해합니다. 다만, 옳다고 보기는 어렵군요.'"
)


# 생성 설정: 성격은 system_instruction 으로, 생각(thinking)은 LOW 로 낮춰 응답을 빠르게.
def _make_config(thinking: bool) -> types.GenerateContentConfig:
    kwargs = dict(
        system_instruction=PERSONA,
        max_output_tokens=1000,
        http_options=types.HttpOptions(timeout=60000),  # 60초 (밀리초)
    )
    if thinking:  # Lite 모델 등 thinking 미지원이면 빼야 함
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)
    return types.GenerateContentConfig(**kwargs)


_GEN_CONFIG = _make_config(thinking=True)
_GEN_CONFIG_NOTHINK = _make_config(thinking=False)
_TIMEOUT = 65  # 우리 쪽 백스톱 타임아웃(초): 이보다 오래 걸리면 중단


def is_ready() -> bool:
    """GEMINI_API_KEY 가 설정돼 클라이언트가 준비됐는지."""
    return client is not None


def _user_content(question: str, history: str) -> str:
    if history:
        return f"[최근 대화]\n{history}\n\n[질문]\n{question}"
    return question


async def generate(loop, question: str, history: str = "") -> str:
    """답변 텍스트를 반환. 실패 시 RuntimeError(사용자에게 보여줄 메시지)를 던짐."""
    content = _user_content(question, history)
    config = _GEN_CONFIG  # thinking 설정이 거부되면 아래에서 NOTHINK 로 교체

    def _call():
        return client.models.generate_content(
            model=MODEL, contents=content, config=config
        ).text

    for attempt in range(3):  # 일시적 서버 혼잡(503/504)은 몇 번 재시도
        try:
            t0 = time.monotonic()
            text = await asyncio.wait_for(loop.run_in_executor(None, _call), timeout=_TIMEOUT)
            print(f"[AI] {MODEL} 응답 {time.monotonic() - t0:.1f}초")
            return text or ""
        except asyncio.TimeoutError:
            raise RuntimeError(f"AI 응답이 {_TIMEOUT}초를 넘겨 중단했어요. 잠시 후 다시 시도해 주세요.")
        except Exception as err:
            msg = str(err).lower()
            # 이 모델이 thinking 설정을 거부하면 설정을 빼고 재시도
            if "thinking" in msg and config is _GEN_CONFIG:
                config = _GEN_CONFIG_NOTHINK
                continue
            transient = any(s in msg for s in (
                "503", "unavailable", "overloaded", "high demand",
                "504", "deadline", "timeout",
            ))
            if transient and attempt < 2:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if transient:
                raise RuntimeError("AI 서버가 잠시 혼잡해요. 잠깐 뒤에 다시 시도해 주세요.")
            raise RuntimeError(f"AI 호출 오류: {type(err).__name__}: {str(err)[:300]}")


async def list_models(loop):
    """내 키로 쓸 수 있는 모델 이름 목록을 반환."""
    def _list():
        return [m.name for m in client.models.list()]
    return await loop.run_in_executor(None, _list)
