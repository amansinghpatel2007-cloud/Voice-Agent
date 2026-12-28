import re
import json
import time
import base64
import asyncio
import requests
import edge_tts
import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types
from google.genai.errors import ServerError

# 1. Page Configuration
st.set_page_config(page_title="Voice Agent", page_icon="🔮", layout="centered")

st.markdown("""
    <style>
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    </style>
""", unsafe_allow_html=True)

# 2. Live Weather Tool
def get_weather(city: str) -> str:
    """Gets the current real-time weather for a given city."""
    try:
        geo_url = f"https://open-meteo.com{city}&count=1&language=en&format=json"
        geo_res = requests.get(geo_url, timeout=5).json()
        if not geo_res.get("results"):
            return f"Could not find location data for {city}."

        lat = geo_res["results"][0]["latitude"]
        lon = geo_res["results"][0]["longitude"]
        weather_url = (
            f"https://open-meteo.com{lat}&longitude={lon}"
            "&current=temperature_2m,relative_humidity_2m,wind_speed_10m"
        )
        weather_res = requests.get(weather_url, timeout=5).json()
        current = weather_res["current"]
        return (
            f"Live weather in {city}: {current['temperature_2m']}°C, "
            f"{current['relative_humidity_2m']}% humidity, "
            f"wind speed {current['wind_speed_10m']} km/h."
        )
    except Exception as e:
        return f"Error fetching weather: {e}"

# 3. Voice Output + Orb Glow Sync
@st.cache_resource
def get_client():
    return genai.Client()

async def _generate_en_male_audio(text: str) -> bytes:
    for voice_id in ["en-US-GuyNeural", "en-US-AndrewMultilingualNeural"]:
        try:
            communicate = edge_tts.Communicate(
                text, voice=voice_id, rate="-10%", max_retries=2, retry_delay=0.5
            )
            audio_bytes = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
            if audio_bytes:
                return audio_bytes
        except Exception:
            continue
    return b""

def speak_browser_voice(text: str, is_hindi: bool):
    safe_text = json.dumps(text)
    target_lang = "hi-IN" if is_hindi else "en-US"
    rate = 1.0 if is_hindi else 0.90

    js_code = f"""
    <script>
    (function() {{
        const synth = window.parent.speechSynthesis || window.speechSynthesis;
        const orb = window.parent.document.getElementById("voice-orb");
        if (!synth) return;
        synth.cancel();

        function speakNow() {{
            const voices = synth.getVoices();
            const utterance = new SpeechSynthesisUtterance({safe_text});
            utterance.lang = "{target_lang}";
            utterance.rate = {rate};

            utterance.onstart = () => {{ if (orb) orb.classList.add("speaking"); }};
            utterance.onend = () => {{ if (orb) orb.classList.remove("speaking"); }};
            utterance.onerror = () => {{ if (orb) orb.classList.remove("speaking"); }};

            if ("{target_lang}" === "hi-IN") {{
                const hiFemale = voices.find(v =>
                    v.lang.toLowerCase().startsWith("hi") &&
                    (v.name.toLowerCase().includes("female") ||
                     v.name.toLowerCase().includes("swara") ||
                     v.name.toLowerCase().includes("google"))
                ) || voices.find(v => v.lang.toLowerCase().startsWith("hi"));
                if (hiFemale) utterance.voice = hiFemale;
                utterance.pitch = 1.0;
            }} else {{
                const enMale = voices.find(v =>
                    v.lang.toLowerCase().startsWith("en") &&
                    (v.name.toLowerCase().includes("male") ||
                     v.name.toLowerCase().includes("david") ||
                     v.name.toLowerCase().includes("mark") ||
                     v.name.toLowerCase().includes("daniel"))
                );
                if (enMale) utterance.voice = enMale;
                utterance.pitch = 0.75;
            }}
            synth.speak(utterance);
        }}

        if (synth.getVoices().length === 0) {{
            synth.onvoiceschanged = speakNow;
        }} else {{
            speakNow();
        }}
    }})();
    </script>
    """
    components.html(js_code, height=0, width=0)

def speak_response(text: str):
    clean_text = re.sub(r"[*_#`~]", "", text).strip()
    if not clean_text:
        return

    is_hindi = bool(re.search(r"[\u0900-\u097F]", clean_text))
    if is_hindi:
        speak_browser_voice(clean_text, is_hindi=True)
    else:
        audio_bytes = asyncio.run(_generate_en_male_audio(clean_text))
        if audio_bytes:
            b64_audio = base64.b64encode(audio_bytes).decode("utf-8")
            audio_js = f"""
            <script>
            (function() {{
                const orb = window.parent.document.getElementById("voice-orb");
                const audio = new Audio("data:audio/mp3;base64,{b64_audio}");
                audio.onplay = () => {{ if (orb) orb.classList.add("speaking"); }};
                audio.onended = () => {{ if (orb) orb.classList.remove("speaking"); }};
                audio.onerror = () => {{ if (orb) orb.classList.remove("speaking"); }};
                audio.play().catch(() => {{ if (orb) orb.classList.remove("speaking"); }});
            }})();
            </script>
            """
            components.html(audio_js, height=0, width=0)
        else:
            speak_browser_voice(clean_text, is_hindi=False)

# 4. Session State Initialization
if "chat" not in st.session_state:
    client = get_client()
    st.session_state.chat = client.chats.create(
        model="gemini-3.5-flash-lite",
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are a helpful, friendly Voice Agent. Follow these strict language rules:\n"
                "1. If the user writes in English, reply ONLY in clear, natural English.\n"
                "2. If the user writes in Hindi (Devanagari or Hinglish), reply strictly in natural Hindi "
                "using Devanagari script (हिंदी में) and female grammatical forms ('कर सकती हूँ', 'बता सकती हूँ').\n"
                "3. Keep responses conversational, concise (2 to 3 short sentences), and avoid markdown formatting "
                "or bullet points so they sound natural when read aloud.\n"
                "4. Use your weather tool whenever asked about current weather, and translate the weather details "
                "into the user's chosen language."
            ),
            tools=[get_weather],
        ),
    )

if "messages" not in st.session_state:
    st.session_state.messages = []

# 5. Sidebar Controls
with st.sidebar:
    if st.button("🗑️ Clear Conversation", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

# 6. Centered ElevenLabs-Style Emerald Orb & Quick Prompts
st.markdown("""
    <style>
    @keyframes morphEmerald {
        0%, 100% {
            border-radius: 50% 50% 50% 50% / 50% 50% 50% 50%;
            transform: rotate(0deg) scale(1);
        }
        33% {
            border-radius: 54% 46% 52% 48% / 48% 53% 47% 52%;
            transform: rotate(120deg) scale(1.03);
        }
        66% {
            border-radius: 47% 53% 48% 52% / 53% 47% 52% 48%;
            transform: rotate(240deg) scale(0.98);
        }
    }
    @keyframes emeraldPlasma {
        0% {
            background-position: 0% 50%, 100% 50%, 50% 0%;
            transform: rotate(0deg) scale(1.15);
        }
        50% {
            background-position: 100% 50%, 0% 50%, 50% 100%;
            transform: rotate(180deg) scale(1.26);
        }
        100% {
            background-position: 0% 50%, 100% 50%, 50% 0%;
            transform: rotate(360deg) scale(1.15);
        }
    }
    #voice-orb {
        position: relative;
        width: 76px;
        height: 76px;
        margin: 1.5rem auto 1.5rem auto;
        border-radius: 50%;
        overflow: hidden;
        background: #010a07;
        box-shadow:
            inset 0 2px 5px rgba(110, 231, 183, 0.35),
            inset 0 -12px 22px rgba(0, 0, 0, 0.98),
            inset 4px 0 14px rgba(4, 120, 87, 0.55);
        animation: morphEmerald 10s ease-in-out infinite;
    }
    /* Deep ElevenLabs emerald plasma ribbons */
    #voice-orb::before {
        content: "";
        position: absolute;
        inset: -35%;
        background:
            radial-gradient(circle at 26% 30%, #059669 0%, transparent 48%),
            radial-gradient(circle at 74% 64%, #10b981 0%, transparent 46%),
            radial-gradient(circle at 48% 82%, #064e3b 0%, transparent 58%);
        background-size: 160% 160%;
        filter: blur(8px);
        animation: emeraldPlasma 9s ease-in-out infinite;
    }
    /* 3D glass dome reflection & deep obsidian rim */
    #voice-orb::after {
        content: "";
        position: absolute;
        inset: 0;
        border-radius: inherit;
        background:
            radial-gradient(circle at 32% 24%, rgba(209, 250, 229, 0.34) 0%, rgba(16, 185, 129, 0.08) 22%, transparent 48%),
            radial-gradient(circle at 50% 50%, transparent 48%, rgba(1, 7, 5, 0.93) 100%);
    }
    /* Active speaking state: faster liquid morphing & rapid internal wave circulation */
    #voice-orb.speaking {
        animation: morphEmerald 2.4s ease-in-out infinite;
    }
    #voice-orb.speaking::before {
        animation: emeraldPlasma 1.8s ease-in-out infinite;
    }
    </style>
    <div style="width: 100%; display: flex; justify-content: center;">
        <div id="voice-orb"></div>
    </div>
""", unsafe_allow_html=True)

quick_prompt = None
if not st.session_state.messages:
    st.markdown("<p style='text-align: center; color: gray;'>Ask in English or Hindi</p>", unsafe_allow_html=True)
    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("🌤️ Bhopal Weather", use_container_width=True):
            quick_prompt = "भोपाल का मौसम कैसा है?"
    with col2:
        if st.button("🇮🇳 हिंदी में बात करें", use_container_width=True):
            quick_prompt = "नमस्ते! तुम मेरी क्या मदद कर सकती हो?"
    with col3:
        if st.button("💡 Tell a fun fact", use_container_width=True):
            quick_prompt = "Tell me an interesting science fact."

# 7. Display Chat History
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# 8. Input & Reply Generation
text_prompt = st.chat_input("Message Voice Agent...")
prompt = quick_prompt or text_prompt

if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        for attempt in range(3):
            try:
                response = st.session_state.chat.send_message(prompt)
                break
            except ServerError:
                if attempt < 2:
                    time.sleep(2)
                else:
                    st.warning("AI servers are busy right now. Please try again.")
                    st.stop()
            except Exception as e:
                st.error(f"Error: {e}")
                st.stop()

        reply = response.text or "Sorry, I couldn't generate a response."
        st.markdown(reply)
        speak_response(reply)

    st.session_state.messages.append({"role": "assistant", "content": reply})
    if quick_prompt:
        st.rerun()
