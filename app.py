import os
import re
import tempfile
import requests
import streamlit as st
import edge_tts

from moviepy import (
    VideoFileClip,
    AudioFileClip,
    concatenate_videoclips,
    vfx,
)

st.set_page_config(page_title="ANZ Script to Video Studio", page_icon="🎬", layout="wide")

SIZES = {
    "YouTube Long (16:9)": (1280, 720),
    "YouTube Shorts / Reels (9:16)": (720, 1280),
    "Square (1:1)": (720, 720),
}

VOICES = {
    "Hindi male": "hi-IN-MadhurNeural",
    "English (US) male": "en-US-GuyNeural",
    "English (UK) male": "en-GB-RyanNeural",
}

STOP_WORDS = set("""
a an the and or but if of to in on at for with from by as is are was were be been being
this that these those it its i me my we our you your he she they them their his her
so then than too very can could should would will just not no yes do does did have has had
there here where when while during across around into over under about after before
ye yeh woh wo hai hain tha thi the ho hota hoti ka ki ke ko se me mein par pe aur ya bhi
to toh nahi kya kyun kyu jab tab jo koi kuch bahut hum tum aap main mera meri tera teri
raha rahi rahe karna karo kar kiya gaya gayi liye lie
""".split())

# Simple offline topic map. This does not use an AI API.
TOPIC_RULES = [
    (("death valley",), "Death Valley California desert landscape"),
    (("bermuda triangle",), "Bermuda Triangle stormy ocean aerial view"),
    (("california", "desert"), "California desert mountains aerial landscape"),
    (("desert",), "wide desert landscape sand dunes"),
    (("salt flat", "salt flats"), "vast white salt flats mountain landscape"),
    (("mountain", "mountains"), "dramatic mountain range aerial landscape"),
    (("ocean", "sea"), "wide ocean waves aerial view"),
    (("storm", "stormy"), "dramatic storm clouds over landscape"),
    (("forest", "woods"), "dense green forest aerial view"),
    (("waterfall",), "large waterfall flowing through nature"),
    (("volcano",), "volcano mountain smoke landscape"),
    (("space", "planet", "universe"), "outer space planets stars cinematic view"),
    (("city", "cities"), "modern city skyline aerial view"),
    (("abandoned", "empty town"), "abandoned town empty streets"),
    (("ice", "frozen", "glacier"), "icy glacier frozen landscape"),
    (("river",), "winding river aerial landscape"),
    (("canyon",), "deep canyon dramatic aerial landscape"),
    (("cave",), "mysterious cave interior rock formations"),
    (("island",), "remote island aerial ocean view"),
    (("night sky", "stars"), "night sky stars time lapse"),
    (("heat", "hot", "temperature", "summer"), "extreme summer heat desert sun"),
    (("tourist", "visitors", "travel"), "scenic landscape travel destination"),
    (("scientist", "research"), "scientific research laboratory equipment"),
    (("ship", "ships"), "large ship sailing across ocean"),
    (("plane", "aircraft"), "airplane flying above clouds"),
]

def get_pexels_key():
    try:
        key = st.secrets.get("PEXELS_KEY", "")
    except Exception:
        key = ""
    return key or os.environ.get("PEXELS_KEY", "")


def split_scenes(script):
    lines = [line.strip() for line in script.splitlines() if line.strip()]
    scenes = []
    for line in lines:
        parts = re.split(r"(?<=[.!?\u0964])\s+", line)
        scenes.extend(part.strip() for part in parts if part.strip())
    return scenes


def make_visual_keywords(sentence):
    """Create useful Pexels search words locally, without an AI/API call."""
    lower = sentence.lower()
    matches = []

    for phrases, visual_query in TOPIC_RULES:
        if any(phrase in lower for phrase in phrases):
            matches.append(visual_query)

    # Keep the most specific visual phrase first and avoid repeated words.
    if matches:
        words = []
        for phrase in matches:
            for word in phrase.split():
                if word not in words:
                    words.append(word)
        return " ".join(words[:9])

    # General fallback: retain the sentence's original word order.
    words = re.findall(r"[a-z]{3,}", lower)
    words = [word for word in words if word not in STOP_WORDS]
    unique = []
    for word in words:
        if word not in unique:
            unique.append(word)

    if not unique:
        return "nature landscape scenic view"

    return " ".join(unique[:6]) + " landscape"


def get_clip(query, index, portrait, api_key, work_dir):
    headers = {"Authorization": api_key}
    orientation = "portrait" if portrait else "landscape"

    # Search the complete generated phrase first; then use a broad fallback.
    search_terms = [query, " ".join(query.split()[:3]), "nature landscape"]
    videos = []

    for search_term in dict.fromkeys(search_terms):
        response = requests.get(
            "https://api.pexels.com/videos/search",
            headers=headers,
            params={
                "query": search_term,
                "per_page": 5,
                "orientation": orientation,
            },
            timeout=30,
        )
        response.raise_for_status()
        videos = response.json().get("videos", [])
        if videos:
            break

    if not videos:
        raise RuntimeError(
            f'Pexels par "{query}" ke liye video nahi mila. '
            "Is scene ke liye footage available nahi mili."
        )

    video_files = videos[0].get("video_files", [])
    if not video_files:
        raise RuntimeError("Pexels result mein downloadable video file nahi mili.")

    suitable = [f for f in video_files if f.get("width", 0) >= 700]
    chosen = min(suitable, key=lambda f: f.get("width", 99999)) if suitable else max(
        video_files, key=lambda f: f.get("width", 0)
    )

    video_url = chosen.get("link")
    if not video_url:
        raise RuntimeError("Pexels ne video download link nahi diya.")

    response = requests.get(video_url, timeout=120)
    response.raise_for_status()

    path = os.path.join(work_dir, f"clip_{index}.mp4")
    with open(path, "wb") as file:
        file.write(response.content)

    return path


def make_voice(text, index, voice_name, work_dir):
    path = os.path.join(work_dir, f"voice_{index}.mp3")
    edge_tts.Communicate(text, voice_name).save_sync(path)
    return path


def fit_clip(clip, size):
    width, height = size
    target_ratio = width / height
    clip_ratio = clip.w / clip.h

    if clip_ratio < target_ratio:
        clip = clip.resized(width=width)
    else:
        clip = clip.resized(height=height)

    return clip.cropped(
        x_center=clip.w / 2,
        y_center=clip.h / 2,
        width=width,
        height=height,
    )


def render_video(scenes, size, voice_name, api_key, progress_bar):
    work_dir = tempfile.mkdtemp(prefix="anz_script_video_")
    parts = []
    audio_files = []
    source_clips = []
    final_clip = None

    try:
        for index, scene in enumerate(scenes):
            audio_path = make_voice(scene["text"], index, voice_name, work_dir)
            audio = AudioFileClip(audio_path)
            audio_files.append(audio)

            video_path = get_clip(
                scene["kw"],
                index,
                size[1] > size[0],
                api_key,
                work_dir,
            )

            source = VideoFileClip(video_path).without_audio()
            source_clips.append(source)

            if source.duration < audio.duration:
                visual = source.with_effects([vfx.Loop(duration=audio.duration)])
            else:
                visual = source.subclipped(0, audio.duration)

            visual = fit_clip(visual, size)
            parts.append(visual.with_audio(audio))
            progress_bar.progress((index + 1) / len(scenes))

        final_clip = concatenate_videoclips(parts, method="compose")
        output_path = os.path.join(work_dir, "anz_script_video.mp4")

        final_clip.write_videofile(
            output_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            logger=None,
        )

        return output_path, work_dir

    finally:
        if final_clip:
            try:
                final_clip.close()
            except Exception:
                pass

        for clip in source_clips:
            try:
                clip.close()
            except Exception:
                pass

        for audio in audio_files:
            try:
                audio.close()
            except Exception:
                pass


st.title("🎬 ANZ Script to Video Studio")
st.caption("Script paste karo, scenes aur visual keywords automatically banao, phir MP4 export karo.")

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")

script = st.text_area(
    "Apna script yahan paste karo",
    height=240,
    placeholder="Har sentence ko alag line mein likho...",
)

if st.button("Scenes banao", type="secondary"):
    if not script.strip():
        st.warning("Pehle apna script paste karo.")
    else:
        scene_texts = split_scenes(script)
        if len(scene_texts) > 20:
            st.warning("Free server ke liye pehle 20 scenes tak test karo.")
            scene_texts = scene_texts[:20]

        st.session_state["scenes"] = [
            {"text": item, "kw": make_visual_keywords(item)}
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Ab har scene ke keywords khud banenge. Tumhe manually keywords edit karne ki zaroorat nahi."
    )

    for index, scene in enumerate(st.session_state["scenes"]):
        with st.container(border=True):
            st.markdown(f"**Scene {index + 1}**")
            st.write(scene["text"])
            st.caption("Automatic visual keywords")
            st.code(scene["kw"], language=None)

    if st.button("Video banao", type="primary"):
        api_key = get_pexels_key()

        if not api_key:
            st.error(
                "Pexels API key nahi mili. Streamlit Secrets mein PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)
            try:
                with st.spinner("Video ban raha hai. Thoda waqt lag sakta hai..."):
                    output, work_dir = render_video(
                        st.session_state["scenes"],
                        SIZES[video_format],
                        VOICES[voice_label],
                        api_key,
                        progress,
                    )

                st.success("Video ready hai!")
                st.video(output)
                with open(output, "rb") as video_file:
                    st.download_button(
                        "Download MP4",
                        data=video_file.read(),
                        file_name="anz_script_video.mp4",
                        mime="video/mp4",
                    )
            except Exception as error:
                st.error(f"Video generate nahi hua: {error}")
                st.info("Pehle 2–4 scenes se test karo. Error aaye toh screenshot bhejo.")
