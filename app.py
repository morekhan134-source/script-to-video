import os
import re
import asyncio
import tempfile
import subprocess
import requests
import streamlit as st
import edge_tts
import imageio_ffmpeg

from moviepy import (
    VideoFileClip,
    AudioFileClip,
    concatenate_videoclips,
    vfx,
)

st.set_page_config(
    page_title="ANZ Script to Video Studio",
    page_icon="🎬",
    layout="wide",
)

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

TOPIC_RULES = [
    (("atlantis", "underwater city", "lost civilization"), "ancient underwater city ruins ocean archaeology"),
    (("plato", "ancient greek", "greece", "athens"), "ancient Greece ruins stone columns archaeological site"),
    (("death valley",), "Death Valley California desert landscape"),
    (("bermuda triangle",), "Bermuda Triangle stormy ocean aerial view"),
    (("california", "desert"), "California desert mountains aerial landscape"),
    (("desert",), "wide desert landscape sand dunes"),
    (("salt flat", "salt flats"), "vast white salt flats mountain landscape"),
    (("mountain", "mountains"), "dramatic mountain range aerial landscape"),
    (("ocean", "sea", "water", "underwater"), "wide ocean waves underwater aerial view"),
    (("storm", "stormy"), "dramatic storm clouds over ocean"),
    (("forest", "woods"), "dense green forest aerial view"),
    (("waterfall",), "large waterfall flowing through nature"),
    (("volcano", "eruption"), "volcano eruption smoke island landscape"),
    (("space", "planet", "universe"), "outer space planets stars cinematic view"),
    (("city", "cities", "capital"), "ancient city aerial architecture"),
    (("abandoned", "empty town"), "abandoned town empty streets"),
    (("ice", "frozen", "glacier"), "icy glacier frozen landscape"),
    (("river",), "winding river aerial landscape"),
    (("canyon",), "deep canyon dramatic aerial landscape"),
    (("cave",), "mysterious cave interior rock formations"),
    (("island",), "remote island aerial ocean view"),
    (("night sky", "stars"), "night sky stars time lapse"),
    (("heat", "hot", "temperature", "summer"), "extreme summer heat desert sun"),
    (("tourist", "visitors", "travel"), "scenic landscape travel destination"),
    (("scientist", "research", "archaeologist"), "archaeologist underwater research diving equipment"),
    (("ship", "ships", "harbor", "harbors"), "ancient sailing ship harbor ocean"),
    (("plane", "aircraft"), "airplane flying above clouds"),
    (("earthquake", "flood", "floods"), "earthquake ocean tsunami waves natural disaster"),
    (("building", "buildings", "palace", "palaces"), "ancient stone palace architecture ruins"),
    (("wall", "walls", "bridge", "bridges"), "ancient stone walls bridge architecture"),
    (("mine", "mining", "coal"), "underground coal mine tunnel"),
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
    lower = sentence.lower()
    for phrases, visual_query in TOPIC_RULES:
        if any(phrase in lower for phrase in phrases):
            return visual_query

    words = re.findall(r"[a-z]{3,}", lower)
    words = [word for word in words if word not in STOP_WORDS]
    unique = []
    for word in words:
        if word not in unique:
            unique.append(word)

    return (" ".join(unique[:5]) + " landscape") if unique else "nature landscape scenic view"


def get_clip(query, index, portrait, api_key, work_dir):
    headers = {"Authorization": api_key}
    orientation = "portrait" if portrait else "landscape"
    search_terms = [
        query,
        " ".join(query.split()[:3]),
        "ocean landscape" if "ocean" in query else "nature landscape",
    ]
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
        raise RuntimeError(f'Pexels par "{query}" ke liye video nahi mila.')

    video_files = videos[0].get("video_files", [])
    if not video_files:
        raise RuntimeError("Pexels result mein downloadable video file nahi mili.")

    suitable = [item for item in video_files if item.get("width", 0) >= 700]
    chosen = (
        min(suitable, key=lambda item: item.get("width", 99999))
        if suitable
        else max(video_files, key=lambda item: item.get("width", 0))
    )

    video_url = chosen.get("link")
    if not video_url:
        raise RuntimeError("Pexels ne video download link nahi diya.")

    response = requests.get(video_url, timeout=120)
    response.raise_for_status()

    raw_path = os.path.join(work_dir, f"raw_clip_{index}.mp4")
    clean_path = os.path.join(work_dir, f"clip_{index}.mp4")

    with open(raw_path, "wb") as file:
        file.write(response.content)

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg,
        "-y",
        "-loglevel", "error",
        "-i", raw_path,
        "-an",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-threads", "2",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        clean_path,
    ]

    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    if (
        result.returncode != 0
        or not os.path.exists(clean_path)
        or os.path.getsize(clean_path) == 0
    ):
        details = result.stderr[-1200:] if result.stderr else "Unknown FFmpeg error"
        raise RuntimeError(f"Downloaded clip ko MP4 mein convert nahi kar paye: {details}")

    return clean_path


async def save_voice_async(text, path, voice_name):
    communicator = edge_tts.Communicate(text, voice_name)
    await communicator.save(path)


def make_voice(text, index, voice_name, work_dir):
    path = os.path.join(work_dir, f"voice_{index}.mp3")
    try:
        asyncio.run(save_voice_async(text, path, voice_name))
    except RuntimeError as error:
        # Fallback for environments where an event loop is already active.
        if "asyncio.run() cannot be called" not in str(error):
            raise
        import threading

        result = {"error": None}

        def worker():
            try:
                asyncio.run(save_voice_async(text, path, voice_name))
            except Exception as worker_error:
                result["error"] = worker_error

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

        if result["error"]:
            raise result["error"]

    if not os.path.exists(path) or os.path.getsize(path) == 0:
        raise RuntimeError("Male voice audio file create nahi hui.")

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
            audio_path = make_voice(
                scene["text"],
                index,
                voice_name,
                work_dir,
            )
            audio = AudioFileClip(audio_path)
            audio_files.append(audio)

            video_path = get_clip(
                scene["kw"],
                index,
                size[1] > size[0],
                api_key,
                work_dir,
            )
            source = VideoFileClip(video_path, audio=False)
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
        temp_audio = os.path.join(work_dir, "anz_temp_audio.m4a")

        final_clip.write_videofile(
            output_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile=temp_audio,
            remove_temp=True,
            preset="veryfast",
            threads=2,
            logger=None,
        )

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("MP4 file create nahi hui. Dobara try karo.")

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
st.caption(
    "Script paste karo, scenes aur visual keywords automatically banao, "
    "phir MP4 export karo."
)

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption(
        "Long scripts supported hain, lekin free server par bahut lambi "
        "rendering timeout ho sakti hai."
    )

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

        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]

        st.session_state["scenes"] = [
            {
                "text": item,
                "kw": make_visual_keywords(item),
            }
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Keywords automatically banenge; manually edit karne ki zaroorat nahi."
    )
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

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
                "Pexels API key nahi mili. Streamlit Secrets mein "
                "PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)

            try:
                with st.spinner(
                    "Video ban raha hai. Thoda waqt lag sakta hai..."
                ):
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
                st.info("Error aaye toh screenshot bhejo.")
          fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile=temp_audio,
            remove_temp=True,
            preset="veryfast",
            threads=2,
            logger=None,
        )

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("MP4 file create nahi hui. Dobara try karo.")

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
st.caption(
    "Script paste karo, scenes aur visual keywords automatically banao, "
    "phir MP4 export karo."
)

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption(
        "Long scripts supported hain, lekin free server par bahut lambi "
        "rendering timeout ho sakti hai."
    )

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

        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]

        st.session_state["scenes"] = [
            {
                "text": item,
                "kw": make_visual_keywords(item),
            }
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Keywords automatically banenge; manually edit karne ki zaroorat nahi."
    )
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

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
                "Pexels API key nahi mili. Streamlit Secrets mein "
                "PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)

            try:
                with st.spinner(
                    "Video ban raha hai. Thoda waqt lag sakta hai..."
                ):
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
                st.info("Error aaye toh screenshot bhejo.")
          fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile=temp_audio,
            remove_temp=True,
            preset="veryfast",
            threads=2,
            logger=None,
        )

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("MP4 file create nahi hui. Dobara try karo.")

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
st.caption(
    "Script paste karo, scenes aur visual keywords automatically banao, "
    "phir MP4 export karo."
)

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption(
        "Long scripts supported hain, lekin free server par bahut lambi "
        "rendering timeout ho sakti hai."
    )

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

        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]

        st.session_state["scenes"] = [
            {
                "text": item,
                "kw": make_visual_keywords(item),
            }
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Keywords automatically banenge; manually edit karne ki zaroorat nahi."
    )
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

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
                "Pexels API key nahi mili. Streamlit Secrets mein "
                "PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)

            try:
                with st.spinner(
                    "Video ban raha hai. Thoda waqt lag sakta hai..."
                ):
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
                st.info("Error aaye toh screenshot bhejo.")
          fps=24,
            codec="libx264",
            audio_codec="aac",
            temp_audiofile=temp_audio,
            remove_temp=True,
            preset="veryfast",
            threads=2,
            logger=None,
        )

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("MP4 file create nahi hui. Dobara try karo.")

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
st.caption(
    "Script paste karo, scenes aur visual keywords automatically banao, "
    "phir MP4 export karo."
)

with st.sidebar:
    st.header("Video settings")
    video_format = st.selectbox("Video format", list(SIZES.keys()))
    voice_label = st.selectbox("Voice", list(VOICES.keys()))
    st.caption("Male voice only. Captions aur background music nahi hain.")
    st.caption("Visuals Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption(
        "Long scripts supported hain, lekin free server par bahut lambi "
        "rendering timeout ho sakti hai."
    )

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

        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]

        st.session_state["scenes"] = [
            {
                "text": item,
                "kw": make_visual_keywords(item),
            }
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption(
        "Keywords automatically banenge; manually edit karne ki zaroorat nahi."
    )
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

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
                "Pexels API key nahi mili. Streamlit Secrets mein "
                "PEXELS_KEY add karo."
            )
        else:
            progress = st.progress(0)

            try:
                with st.spinner(
                    "Video ban raha hai. Thoda waqt lag sakta hai..."
                ):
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
                st.info("Error aaye toh screenshot bhejo.")
als Pexels stock footage se aayenge; AI-generated video nahi.")
    st.caption("Long scripts supported hain, lekin free server par bahut lambi rendering timeout ho sakti hai.")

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
        if len(scene_texts) > 120:
            st.warning("Free server ke liye 120 scenes tak limit rakhi gayi hai.")
            scene_texts = scene_texts[:120]
        st.session_state["scenes"] = [
            {"text": item, "kw": make_visual_keywords(item)}
            for item in scene_texts
        ]

if st.session_state.get("scenes"):
    st.subheader("Automatically prepared scenes")
    st.caption("Keywords automatically banenge; manually edit karne ki zaroorat nahi.")
    st.write(f"Total scenes: {len(st.session_state['scenes'])}")

    for index, scene in enumerate(st.session_state["scenes"]):
        with st.container(border=True):
            st.markdown(f"**Scene {index + 1}**")
            st.write(scene["text"])
            st.caption("Automatic visual keywords")
            st.code(scene["kw"], language=None)

    if st.button("Video banao", type="primary"):
        api_key = get_pexels_key()
        if not api_key:
            st.error("Pexels API key nahi mili. Streamlit Secrets mein PEXELS_KEY add karo.")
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
                st.info("Agar error aaye toh screenshot bhejo.")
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
